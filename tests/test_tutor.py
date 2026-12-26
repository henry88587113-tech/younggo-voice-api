"""api/tutor.py 단위 테스트 — 실제 API 를 부르지 않고 모의 응답으로 폴백 체인을 검증한다.

    python3 -m unittest discover -s tests -v
"""

import json
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from api import tutor  # noqa: E402


GROQ_JSON = {
    "reply": "Almost! Try the past tense.",
    "correction": {"has_issues": True, "original": "I go to school yesterday.",
                   "corrected": "I went to school yesterday.",
                   "issues": [{"from": "go", "to": "went", "why": "어제 일이니까 과거형 went를 써요."}]},
    "tip": "yesterday가 있으면 동사는 과거형!",
    "nextQuestion": "What did you do at school yesterday?",
}


def groq_body(payload_obj=None, text=None):
    content = text if text is not None else json.dumps(payload_obj or GROQ_JSON, ensure_ascii=False)
    return {"choices": [{"message": {"role": "assistant", "content": content}}],
            "usage": {"prompt_tokens": 120, "completion_tokens": 90, "total_tokens": 210}}


def gemini_body(payload_obj=None, text=None):
    content = text if text is not None else json.dumps(payload_obj or GROQ_JSON, ensure_ascii=False)
    return {"candidates": [{"content": {"parts": [{"text": content}]}}],
            "usageMetadata": {"promptTokenCount": 120, "candidatesTokenCount": 90}}


def free_env(**extra):
    env = {"GROQ_FREE_API_KEY": "gsk_test_free", "GEMINI_FREE_LIVE_KEY": "gm_test_free"}
    env.update(extra)
    return mock.patch.dict(os.environ, env, clear=False)


def clear_paid_env():
    """유료 키·유료 허용 스위치가 셸에 남아 있지 않도록 비운다."""
    return mock.patch.dict(
        os.environ,
        {"GEMINI_PAID_KEY": "", "GROQ_PAID_KEY": "", "ALLOW_PAID_TIER": ""},
        clear=False,
    )


def allow_paid_env(**extra):
    """유료 트랙 스위치를 명시적으로 켠 테스트용 환경."""
    env = {"ALLOW_PAID_TIER": "1"}
    env.update(extra)
    return mock.patch.dict(os.environ, env, clear=False)


PAYLOAD = {
    "site": "younggo",
    "tier": "free",
    "lang": "en",
    "messages": [{"role": "user", "content": "I go to school yesterday."}],
}


class FreeTrackTests(unittest.TestCase):
    def test_groq_primary_answers_with_canonical_shape(self):
        calls = []

        def transport(url, payload, headers, timeout):
            calls.append((url, payload["model"]))
            return 200, groq_body(), ""

        with free_env(), clear_paid_env():
            res = tutor.run_tutor(PAYLOAD, transport=transport)

        self.assertTrue(res["ok"])
        self.assertEqual(res["provider"], "groq")
        self.assertEqual(res["model"], tutor.GROQ_DEFAULT_MODEL)
        self.assertFalse(res["fallback"])
        self.assertFalse(res["degraded"])
        self.assertEqual(res["reply"], GROQ_JSON["reply"])
        self.assertEqual(res["correction"]["corrected"], "I went to school yesterday.")
        self.assertEqual(res["correction"]["issues"][0]["to"], "went")
        self.assertTrue(res["correction"]["hasIssues"])
        self.assertEqual(res["nextQuestion"], "What did you do at school yesterday?")
        self.assertEqual(res["tier_used"], "free")
        self.assertEqual(len(calls), 1)
        # 1인/요청당 토큰 상한
        self.assertLessEqual(len(res["attempts"]), 4)
        self.assertIn("usage", res)

    def test_max_tokens_is_capped(self):
        seen = {}

        def transport(url, payload, headers, timeout):
            seen["max_tokens"] = payload["max_tokens"]
            return 200, groq_body(), ""

        with free_env(), clear_paid_env():
            tutor.run_tutor({**PAYLOAD, "maxTokens": 5000}, transport=transport)
        self.assertEqual(seen["max_tokens"], tutor.MAX_TOKENS_CAP)

        with free_env(), clear_paid_env():
            tutor.run_tutor({**PAYLOAD, "maxTokens": 450}, transport=transport)
        self.assertEqual(seen["max_tokens"], 450)

    def test_groq_429_falls_back_to_gemini_free(self):
        seen_providers = []

        def transport(url, payload, headers, timeout):
            if "api.groq.com" in url:
                seen_providers.append("groq")
                return 429, {"error": {"message": "rate limit exceeded"}}, "429"
            seen_providers.append("gemini")
            return 200, gemini_body(), ""

        with free_env(), clear_paid_env():
            res = tutor.run_tutor(PAYLOAD, transport=transport)

        self.assertTrue(res["ok"])
        self.assertEqual(res["provider"], "gemini")
        self.assertEqual(res["model"], tutor.GEMINI_DEFAULT_MODEL)
        self.assertTrue(res["fallback"])
        self.assertFalse(res["degraded"])
        # groq 1차 + groq 백업(20b) 이 429 → gemini
        self.assertEqual(seen_providers, ["groq", "groq", "gemini"])
        self.assertEqual([a["status"] for a in res["attempts"]], [429, 429, 200])

    def test_groq_500_then_backup_model_success(self):
        def transport(url, payload, headers, timeout):
            if payload["model"] == tutor.GROQ_DEFAULT_MODEL:
                return 503, {"error": {"message": "overloaded"}}, "503"
            return 200, groq_body(), ""

        with free_env(), clear_paid_env():
            res = tutor.run_tutor(PAYLOAD, transport=transport)

        self.assertTrue(res["ok"])
        self.assertEqual(res["model"], tutor.GROQ_DEFAULT_BACKUP)
        self.assertTrue(res["fallback"])

    def test_network_error_is_treated_as_provider_failure(self):
        def transport(url, payload, headers, timeout):
            if "api.groq.com" in url:
                return 0, None, "URLError: timed out"
            return 200, gemini_body(), ""

        with free_env(), clear_paid_env():
            res = tutor.run_tutor(PAYLOAD, transport=transport)

        self.assertEqual(res["provider"], "gemini")
        self.assertEqual(res["attempts"][0]["status"], 0)

    def test_all_providers_fail_gives_explicit_fallback(self):
        def transport(url, payload, headers, timeout):
            return 500, {"error": {"message": "boom"}}, "500"

        with free_env(), clear_paid_env():
            res = tutor.run_tutor(PAYLOAD, transport=transport)

        self.assertFalse(res["ok"])
        self.assertTrue(res["fallback"])
        self.assertTrue(res["degraded"])
        self.assertEqual(res["provider"], "none")
        self.assertEqual(res["reply"], "")
        self.assertEqual(res["error"]["code"], "all_providers_failed")
        # groq(120b) → groq(20b) → gemini(1차) → gemini(재시도) : 마지막 제공자만 한 번 더 시도
        self.assertEqual(len(res["attempts"]), 4)
        self.assertEqual(res["attempts"][0]["provider"], "groq")
        self.assertTrue(res["attempts"][-1].get("retry"))

    def test_no_keys_configured_reports_no_provider(self):
        def transport(url, payload, headers, timeout):
            raise AssertionError("키가 없으면 호출하지 않아야 한다")

        with mock.patch.dict(os.environ, {"GROQ_FREE_API_KEY": "", "GEMINI_FREE_KEY": "",
                                          "GEMINI_FREE_LIVE_KEY": "", "GEMINI_FREE_API_KEY": "",
                                          "OPENROUTER_FREE_KEY": "", "GEMINI_PAID_KEY": "",
                                          "GROQ_PAID_KEY": ""}, clear=False):
            res = tutor.run_tutor(PAYLOAD, transport=transport)

        self.assertFalse(res["ok"])
        self.assertTrue(res["fallback"])
        self.assertEqual(res["error"]["code"], "no_provider")


class PaidTrackTests(unittest.TestCase):
    def test_paid_is_locked_by_default_even_with_paid_keys(self):
        """2026-12-23 ₩0 잠금: ALLOW_PAID_TIER 없이는 유료 키가 있어도 무료 트랙만 쓴다."""
        calls = []

        def transport(url, payload, headers, timeout):
            calls.append(url)
            if "api.groq.com" in url:
                return 200, groq_body(), ""
            raise AssertionError("유료 Gemini 를 부르면 안 된다")

        with free_env(), clear_paid_env(), mock.patch.dict(
            os.environ, {"GEMINI_PAID_KEY": "gm_paid", "GROQ_PAID_KEY": "gsk_paid"}, clear=False
        ):
            self.assertEqual(tutor.paid_chain(), [])
            res = tutor.run_tutor({**PAYLOAD, "tier": "paid"}, transport=transport)

        self.assertTrue(res["ok"])
        self.assertEqual(res["tier"], "paid")
        self.assertEqual(res["tier_used"], "free")
        self.assertTrue(res["paid_locked"])
        self.assertEqual(res["provider"], "groq")
        self.assertEqual(res["model"], tutor.GROQ_DEFAULT_MODEL)
        self.assertEqual(len(calls), 1)

    def test_paid_without_keys_falls_back_to_free_track(self):
        def transport(url, payload, headers, timeout):
            return 200, groq_body(), ""

        with free_env(), clear_paid_env():
            res = tutor.run_tutor({**PAYLOAD, "tier": "paid"}, transport=transport)

        self.assertTrue(res["ok"])
        self.assertEqual(res["tier"], "paid")
        self.assertEqual(res["tier_used"], "free")   # 유료 키 미설정 → 무료로 안전 폴백
        self.assertEqual(res["provider"], "groq")

    def test_paid_uses_paid_gemini_first_when_switch_explicitly_on(self):
        def transport(url, payload, headers, timeout):
            if "generativelanguage" in url:
                return 200, gemini_body(), ""
            return 200, groq_body(), ""

        with free_env(), allow_paid_env(), mock.patch.dict(
            os.environ, {"GEMINI_PAID_KEY": "gm_paid", "GROQ_PAID_KEY": ""}, clear=False
        ):
            res = tutor.run_tutor({**PAYLOAD, "tier": "paid"}, transport=transport)

        self.assertEqual(res["tier_used"], "paid")
        self.assertFalse(res["paid_locked"])
        self.assertEqual(res["provider"], "gemini")
        self.assertEqual(res["model"], tutor.GEMINI_DEFAULT_PAID_MODEL)

    def test_paid_and_free_keys_do_not_mix(self):
        """유료 트랙이 실패해도 무료 키로 조용히 넘어가지는 않는다(요금·한도 분리)."""
        def transport(url, payload, headers, timeout):
            return 429, {"error": {"message": "quota"}}, "429"

        with free_env(), allow_paid_env(), mock.patch.dict(os.environ, {"GEMINI_PAID_KEY": "gm_paid"}, clear=False):
            res = tutor.run_tutor({**PAYLOAD, "tier": "paid"}, transport=transport)

        self.assertFalse(res["ok"])
        self.assertEqual(res["tier_used"], "paid")
        self.assertEqual({a["provider"] for a in res["attempts"]}, {"gemini"})


class LastProviderRetryTests(unittest.TestCase):
    def test_last_provider_is_retried_once_on_503(self):
        calls = []

        def transport(url, payload, headers, timeout):
            calls.append(payload.get("model") or "gemini")
            if "generativelanguage" in url and len(calls) == 3:
                return 503, {"error": {"message": "high demand"}}, "503"
            if "generativelanguage" in url:
                return 200, gemini_body(), ""
            return 429, {"error": {"message": "rate limit"}}, "429"

        with free_env(), clear_paid_env():
            res = tutor.run_tutor(PAYLOAD, transport=transport)

        self.assertTrue(res["ok"])
        self.assertEqual(res["provider"], "gemini")
        # gemini 503 → 재시도 성공이므로 fallback 은 True (첫 시도가 아님)
        self.assertTrue(res["fallback"])
        self.assertEqual([a["status"] for a in res["attempts"]], [429, 429, 503, 200])

    def test_non_transient_error_moves_to_next_provider_without_retry(self):
        calls = []

        def transport(url, payload, headers, timeout):
            if "api.groq.com" in url:
                calls.append("groq")
                return 401, {"error": {"message": "invalid api key"}}, "401"
            calls.append("gemini")
            return 200, gemini_body(), ""

        with free_env(), clear_paid_env():
            res = tutor.run_tutor(PAYLOAD, transport=transport)

        self.assertEqual(calls, ["groq", "groq", "gemini"])
        self.assertTrue(res["ok"])


class NormalizationTests(unittest.TestCase):
    def test_alias_keys_are_mapped(self):
        text = json.dumps({
            "reply_en": "Nice! What did you eat?",
            "reply_ko": "좋아요! 뭐 먹었어요?",
            "correction": {"corrected": "I ate kimchi.", "issues": []},
            "praise_ko": "잘했어요",
        }, ensure_ascii=False)
        out = tutor.normalize_reply(text, "I eat kimchi")
        self.assertEqual(out["reply"], "Nice! What did you eat?")
        self.assertEqual(out["nextQuestion"], "What did you eat?")
        self.assertEqual(out["correction"]["original"], "I eat kimchi")
        self.assertEqual(out["extra"]["reply_ko"], "좋아요! 뭐 먹었어요?")

    def test_plain_text_answer_is_kept_as_reply(self):
        out = tutor.normalize_reply("Sure, let's talk about your weekend. What did you do?", "hi")
        self.assertEqual(out["reply"], "Sure, let's talk about your weekend. What did you do?")
        self.assertEqual(out["nextQuestion"], "What did you do?")
        self.assertFalse(out["correction"]["hasIssues"])

    def test_code_fence_json_is_parsed(self):
        text = "```json\n" + json.dumps(GROQ_JSON, ensure_ascii=False) + "\n```"
        out = tutor.normalize_reply(text)
        self.assertEqual(out["reply"], GROQ_JSON["reply"])

    def test_string_correction(self):
        out = tutor.normalize_reply(json.dumps({"reply": "Ok", "correction": "I went home."}))
        self.assertEqual(out["correction"]["corrected"], "I went home.")
        self.assertTrue(out["correction"]["hasIssues"])


class PromptAndMessageTests(unittest.TestCase):
    def test_legacy_history_and_student_text(self):
        msgs = tutor.to_chat_messages({
            "history": [{"role": "tutor", "text": "Hi, I'm Ava."}, {"role": "student", "text": "Hello"}],
            "studentText": "I am fine",
        })
        self.assertEqual([m["role"] for m in msgs], ["assistant", "user", "user"])
        self.assertEqual(msgs[-1]["content"], "I am fine")

    def test_canonical_mode_appends_contract(self):
        prompt = tutor.build_system_prompt("malmun", "ko", "", "canonical")
        self.assertIn("하늘", prompt)
        self.assertIn("nextQuestion", prompt)

    def test_raw_mode_keeps_client_prompt_and_appends_now_block(self):
        prompt = tutor.build_system_prompt("younggo", "en", "MY OWN SCHEMA", "raw")
        self.assertTrue(prompt.startswith("MY OWN SCHEMA"))
        self.assertIn("[CURRENT TIME", prompt)
        self.assertIn("토요일", prompt)

    def test_raw_mode_returns_data(self):
        def transport(url, payload, headers, timeout):
            return 200, groq_body({"reply_en": "Hi!", "chips": ["I like it"]}), ""

        with free_env(), clear_paid_env():
            res = tutor.run_tutor({**PAYLOAD, "outputMode": "raw", "systemPrompt": "MY OWN"}, transport=transport)
        self.assertEqual(res["data"]["reply_en"], "Hi!")
        self.assertEqual(res["reply"], "Hi!")

    def test_site_alias(self):
        self.assertEqual(tutor.site_key("korean-click-flow"), "malmun")
        self.assertEqual(tutor.site_key("younggo-academy"), "playon")
        self.assertEqual(tutor.site_key(""), "younggo")

    def test_empty_messages(self):
        res = tutor.run_tutor({"messages": []})
        self.assertFalse(res["ok"])
        self.assertEqual(res["error"]["code"], "empty_messages")


class NaturalKoreanStyleTests(unittest.TestCase):
    """2026-12-25 자연스러운 한국인 대화법 회귀 테스트 — 번역투 0건·추임새·메아리·₩0 잠금 유지."""

    def test_malmun_prompt_has_natural_korean_style(self):
        prompt = tutor.build_system_prompt("malmun", "ko", "", "canonical")
        self.assertIn("진짜 한국인 구어 대화법", prompt)
        self.assertIn("메아리 교정", prompt)
        for reaction in ("아, 진짜요?", "오~ 좋네요", "에이, 아쉽네요"):
            self.assertIn(reaction, prompt)
        self.assertIn("번역투", prompt)

    def test_playon_and_younggo_prompts_include_natural_style(self):
        self.assertIn("NATURAL SPOKEN STYLE", tutor.build_system_prompt("playon", "ko", "", "canonical"))
        self.assertIn("진짜 한국인 구어 대화법", tutor.build_system_prompt("playon", "en", "", "canonical"))
        self.assertIn("NATURAL SPOKEN STYLE", tutor.build_system_prompt("younggo", "en", "", "canonical"))

    def test_soften_stiff_korean(self):
        self.assertEqual(tutor.soften_stiff_korean("어떻게 도와드릴까요?"), "뭐 도와드릴까요?")
        self.assertEqual(tutor.soften_stiff_korean("좋은 질문입니다!"), "오, 좋은 질문이에요!")
        self.assertEqual(tutor.soften_stiff_korean("당신은 뭘 먹고 싶어요?"), "뭘 먹고 싶어요?")
        self.assertEqual(tutor.soften_stiff_korean("그렇군요"), "아, 그렇네요")

    def test_stiff_reply_is_softened_end_to_end(self):
        def transport(url, payload, headers, timeout):
            body = groq_body({
                "reply": "좋은 질문입니다! 어떻게 도와드릴까요?",
                "correction": {"has_issues": False, "original": "", "corrected": "", "issues": []},
                "tip": "무엇이 필요하십니까",
                "nextQuestion": "",
            })
            return 200, body, ""

        with free_env(), clear_paid_env():
            res = tutor.run_tutor({"site": "malmun", "lang": "ko", "messages": [{"role": "user", "content": "배고파요"}]},
                                  transport=transport)
        self.assertTrue(res["ok"])
        self.assertEqual(tutor.stiff_phrase_hits(res["reply"]), [])
        self.assertEqual(tutor.stiff_phrase_hits(res["tip"]), [])

    def test_paid_lock_still_on_after_style_update(self):
        with free_env(), clear_paid_env():
            self.assertFalse(tutor.paid_tier_enabled())
            self.assertEqual(tutor.paid_chain(), [])
        self.assertEqual(tutor.SERVICE_VERSION, "1.5.0")


class RawModePlainTextTests(unittest.TestCase):
    """2026-12-25 — 평문(raw) 지시문에 JSON 모드를 강제하던 버그 수리 회귀 테스트.

    drive-tikitaka 한영 입트임 KO/EN 모드는 평문 지시문(raw)을 쓴다.
    예전에는 Groq 에 response_format=json_object 가 붙어 400('messages must contain the word json')이 나고,
    Gemini 는 responseMimeType=application/json 때문에 {"response": "..."} 로 감싸 reply 가 비었다.
    """

    def test_raw_mode_without_json_word_does_not_force_response_format(self):
        seen = {}

        def transport(url, payload, headers, timeout):
            seen["url"] = url
            seen["payload"] = payload
            return 200, groq_body({"reply": "와, 좋은 날씨네요! 어디로 드라이브 가고 싶어요?"}), ""

        with free_env(), clear_paid_env():
            res = tutor.run_tutor(
                {"site": "malmun", "lang": "ko", "outputMode": "raw", "systemPrompt": "당신은 다정한 한국어 말동무입니다. 짧게 말하세요.",
                 "messages": [{"role": "user", "content": "오늘 날씨가 좋아요"}]},
                transport=transport,
            )
        self.assertTrue(res["ok"])
        self.assertIn("chat/completions", seen["url"])
        self.assertNotIn("response_format", seen["payload"])
        self.assertEqual(res["reply"], "와, 좋은 날씨네요! 어디로 드라이브 가고 싶어요?")

    def test_canonical_mode_still_requests_json(self):
        seen = {}

        def transport(url, payload, headers, timeout):
            seen["payload"] = payload
            return 200, groq_body({"reply": "아, 진짜요? 뭐 먹었어요?"}), ""

        with free_env(), clear_paid_env():
            tutor.run_tutor({"site": "malmun", "lang": "ko", "messages": [{"role": "user", "content": "밥 먹었어요"}]}, transport=transport)
        self.assertEqual(seen["payload"].get("response_format"), {"type": "json_object"})

    def test_gemini_plain_text_in_raw_mode(self):
        seen = {}

        def transport(url, payload, headers, timeout):
            seen["payload"] = payload
            return 200, {"candidates": [{"content": {"parts": [{"text": "아, 좋네요! 어디 갔어요?"}]}}]}, ""

        cfg = {"provider": "gemini", "model": "gemini-3.5-flash-lite", "key": "k", "key_env": "GEMINI_FREE_KEY"}
        out = tutor.call_gemini(cfg, "짧게 말해요", [{"role": "user", "content": "갔어요"}], 200, 0.7, 5, transport, json_mode=False)
        self.assertTrue(out["ok"])
        self.assertEqual(seen["payload"]["generationConfig"]["responseMimeType"], "text/plain")
        out2 = tutor.call_gemini(cfg, "json", [{"role": "user", "content": "갔어요"}], 200, 0.7, 5, transport, json_mode=True)
        self.assertEqual(seen["payload"]["generationConfig"]["responseMimeType"], "application/json")

    def test_response_key_is_read_as_reply(self):
        norm = tutor.normalize_reply('{"response": "와, 날씨 진짜 좋죠!"}', "오늘 날씨 좋아요")
        self.assertEqual(norm["reply"], "와, 날씨 진짜 좋죠!")


class KoreaTimePromptTests(unittest.TestCase):
    """2026-12-26 — "오늘 무슨 요일이야?"에 날짜·요일을 모른다고 답하던 문제 수리.

    모든 /api/tutor 요청의 시스템 지시문(기본 지시문 · 사이트가 보낸 지시문 · 평문 raw 포함)에
    Asia/Seoul 기준 오늘 날짜·요일·시각을 매 요청마다 주입한다.
    """

    def test_kst_now_formats_korean_and_english(self):
        from datetime import datetime, timezone
        # 2026-12-26 05:05 UTC = 2026-12-26 14:05 KST (토요일)
        n = tutor.kst_now(datetime(2026, 12, 26, 5, 5, tzinfo=timezone.utc))
        self.assertEqual(n["iso"], "2026-12-26")
        self.assertEqual(n["ko"], "2026년 12월 26일 토요일")
        self.assertEqual(n["en"], "Saturday, December 26, 2026")
        self.assertEqual(n["time_en"], "14:05")
        self.assertEqual(n["time_ko"], "오후 2시 05분")

    def test_kst_now_rolls_over_utc_midnight(self):
        from datetime import datetime, timezone
        # 2026-12-26 15:30 UTC = 2026-12-27 00:30 KST (일요일)
        n = tutor.kst_now(datetime(2026, 12, 26, 15, 30, tzinfo=timezone.utc))
        self.assertEqual(n["ko"], "2026년 12월 27일 일요일")
        self.assertEqual(n["en"], "Sunday, December 27, 2026")

    def test_now_block_in_default_prompt(self):
        prompt = tutor.build_system_prompt("malmun", "ko", "", "canonical")
        self.assertIn("[CURRENT TIME", prompt)
        self.assertIn("오늘은 ", prompt)
        self.assertIn("요일", prompt)
        # JSON 계약은 시각 블록 뒤에 그대로 남는다
        self.assertGreater(prompt.find("nextQuestion"), prompt.find("[CURRENT TIME"))

    def test_now_block_in_client_prompt_canonical_and_raw(self):
        from datetime import datetime, timezone
        fixed = datetime(2026, 12, 26, 5, 5, tzinfo=timezone.utc)  # 2026-12-26 14:05 KST 토요일
        canon = tutor.build_system_prompt("playon", "ko", "YOU ARE HANA", "canonical", now=fixed)
        raw = tutor.build_system_prompt("malmun", "ko", "YOU ARE MINJUN", "raw", now=fixed)
        for p in (canon, raw):
            self.assertTrue(p.startswith("YOU ARE "))
            self.assertIn("[CURRENT TIME", p)
            self.assertIn("2026년 12월 26일 토요일", p)
            self.assertIn("Saturday, December 26, 2026", p)
            self.assertNotIn("화요일", p)

    def test_system_prompt_sent_to_provider_has_today(self):
        seen = {}

        def transport(url, payload, headers, timeout):
            seen["payload"] = payload
            return 200, groq_body({"reply": "오늘은 토요일이에요!"}), ""

        with free_env(), clear_paid_env():
            res = tutor.run_tutor(
                {"site": "playon", "lang": "ko", "outputMode": "raw", "systemPrompt": "너는 하나쌤이다.",
                 "messages": [{"role": "user", "content": "오늘 무슨 요일이야?"}]},
                transport=transport,
            )
        system_msg = seen["payload"]["messages"][0]
        self.assertEqual(system_msg["role"], "system")
        self.assertIn("토요일", system_msg["content"])
        self.assertIn("Saturday, December 26, 2026", system_msg["content"])
        self.assertRegex(res["server_time"]["iso"], r"^\d{4}-\d{2}-\d{2}$")
        self.assertEqual(res["server_time"]["iso"], system_msg["content"].split("(")[1][:10])


if __name__ == "__main__":
    unittest.main()
