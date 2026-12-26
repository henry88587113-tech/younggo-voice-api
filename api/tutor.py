"""younggo-voice-api — /api/tutor : Free / Paid 2트랙 멀티 LLM 라우터 (Vercel Serverless Function).

영고(speak-young-go) · 말문클릭(korean-click-flow) · 플레이온(younggo-academy)의
AI 아바타 대화가 **브라우저에 키를 두지 않고** 이 서버를 통해 LLM을 부릅니다.

    POST /api/tutor
    {
      "site": "younggo" | "malmun" | "playon",
      "tier": "free" | "paid",
      "lang": "en" | "ko",
      "messages": [{"role": "user", "content": "..."}],
      "systemPrompt": "...",          (선택 · 사이트가 직접 만든 지시문)
      "outputMode": "canonical" | "raw",
      "maxTokens": 450                (선택 · 최대 800)
    }

트랙
  · free : Groq 무료(gpt-oss-120b) → Groq 무료 백업(gpt-oss-20b) → Gemini 무료
           → OpenRouter 무료(키가 있을 때). 429/5xx/타임아웃이면 다음 제공자로 자동 백업.
  · paid : GEMINI_PAID_KEY → GROQ_PAID_KEY (둘 다 없으면 무료 트랙으로 안전 폴백)
           **2026-12-23 ₩0 잠금**: 기본값은 잠금(paid_chain() → []). Vercel 환경변수
           ALLOW_PAID_TIER=1 을 명시적으로 넣은 경우에만 유료 트랙을 쓴다.
           잠금 상태에서는 tier:"paid" 요청도 무조건 무료 트랙(Groq 무료 → Gemini 무료)만 쓴다.

응답 (200 · 항상 같은 모양)
  { ok, tier, tier_used, provider, model, reply,
    correction{original, corrected, issues[], hasIssues}, tip, nextQuestion,
    fallback, degraded, latency_ms, attempts[], usage, site, lang, extra }

키는 Vercel 환경변수로만 들어옵니다(소스·번들·응답에 노출되지 않음):
  GROQ_FREE_API_KEY, GEMINI_FREE_KEY(또는 GEMINI_FREE_LIVE_KEY), OPENROUTER_FREE_KEY,
  GEMINI_PAID_KEY, GROQ_PAID_KEY
"""

import json
import logging
import os
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler

SERVICE_NAME = "younggo-voice-api"
SERVICE_VERSION = "1.5.0"

# 2026-12-23 성헌님 지시 "돈 들어가는 건 모두 막아 놔" — 유료 LLM 트랙 기본 잠금.
# 이 환경변수가 정확히 1/true/yes/on 일 때만 유료 키(GEMINI_PAID_KEY·GROQ_PAID_KEY)를 쓴다.
PAID_TIER_SWITCH_ENV = "ALLOW_PAID_TIER"
UA = "younggo-voice-api/1.1"

MAX_MSG_CHARS = 1200
MAX_TURNS = 12
MAX_TOKENS_CAP = 800
DEFAULT_MAX_TOKENS = 450
MAX_BODY_BYTES = 200_000
ATTEMPT_TIMEOUT_S = 6.0     # 제공자 1곳을 기다리는 최대 시간(음성 통화라 짧게)
TOTAL_BUDGET_S = 9.0        # 한 요청 전체 예산 (Vercel Hobby 10초 한도 안쪽)
RETRY_STATUS = {408, 409, 425, 429, 500, 502, 503, 504}

logger = logging.getLogger(SERVICE_NAME)

# ───────────────────────────── 모델 기본값 ─────────────────────────────
# 2026-12-16 console.groq.com 실측: llama-3.3-70b-versatile 은퇴,
# 남은 채팅 모델은 openai/gpt-oss-120b · gpt-oss-20b · qwen/qwen3.8-27b · allam-2-7b.
GROQ_DEFAULT_MODEL = "openai/gpt-oss-120b"
GROQ_DEFAULT_BACKUP = "openai/gpt-oss-20b"
GEMINI_DEFAULT_MODEL = "gemini-3.5-flash-lite"
GEMINI_DEFAULT_PAID_MODEL = "gemini-3.8-flash"
OPENROUTER_DEFAULT_MODEL = "meta-llama/llama-3.3-70b-instruct:free"

GROQ_URL = "https://api.groq.com/openai/v1/chat/completions"
OPENROUTER_URL = "https://openrouter.ai/api/v1/chat/completions"
GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"

# ───────────────────────────── 사이트별 기본 지시문 ─────────────────────────────
# ───────────────────────────── 자연스러운 한국인 대화법 (2026-12-25) ─────────────────────────────
# 성헌님 지시 “티키타카 기능 전체 고도화 — 각 카테고리 모두 자연스러운 한국인 대화법”.
# 번역투·교과서체를 막는 규칙을 프롬프트에 넣고, 모델이 그래도 뱉는 딱딱한 상투어는 후처리로 부드럽게 바꾼다.
_NATURAL_KO_STYLE = (
    "\n\n[진짜 한국인 구어 대화법 — 꼭 지킬 것]\n"
    "- '당신', '무엇이 필요하십니까', '어떻게 도와드릴까요', '좋은 질문입니다', '좋은 생각이에요', "
    "'그렇군요' 같은 교과서·번역투 말투는 쓰지 않는다.\n"
    "- 친한 한국 사람이 전화·음성으로 말하듯 자연스러운 구어체 해요체(-요)로 짧게 말한다. "
    "'아, 진짜요?', '오~ 좋네요', '와, 그거 좋죠', '에이, 아쉽네요', '맞아요 맞아요', '그쵸' 같은 "
    "짧은 추임새·리액션을 첫마디에 하나만 자연스럽게 넣는다(매번 같은 추임새 반복 금지).\n"
    "- 순서: ① 학습자가 방금 한 구체적인 말에 진짜 리액션 → ② 공감·짧은 내 이야기 → ③ 필요할 때만 꼬리질문 1개. "
    "질문을 억지로 매번 붙이지 않는다.\n"
    "- 어색하게 말하면 혼내지 말고 한국인이 실제로 쓰는 말로 살짝 되받아 준다(메아리 교정). "
    "예: '아~ 아이스 아메리카노 한 잔 주세요 하시는 거죠? 네, 시럽은 넣어 드릴까요?'\n"
    "- 학습자가 이미 쓴 낱말(메뉴·장소·이유·기분·시간)을 다음 말에 그대로 다시 써서 이어 간다.\n"
    "- 학습자 질문은 되묻지 말고 먼저 대답한다. 이모지·목록·마크다운·괄호 지문 없이 말하듯 한 줄로 쓴다.\n"
)

_NATURAL_EN_STYLE = (
    "\n\n[NATURAL SPOKEN STYLE]\n"
    "- Talk like a real native speaker on a voice call: short, warm, contractions (it's, that's, you're), "
    "and small reactions (\"Oh, nice!\", \"Aw, really?\", \"Haha, that's fun!\"). Vary them — never repeat the same opener.\n"
    "- Never sound like a textbook or a chatbot (no \"How can I help you?\", \"That is a good question!\", \"What would you like to do?\").\n"
    "- reply_ko and tip_ko (the Korean lines) must sound like a Korean friend-teacher talking: natural 해요체, "
    "no 번역투 (no '그렇군요', '좋은 질문입니다', '당신은').\n"
)

# 모델이 그래도 뱉기 쉬운 딱딱한 상투어 → 사람 말로 (최소·안전 치환만)
_STIFF_KO_REPLACEMENTS = (
    ("어떻게 도와드릴까요", "뭐 도와드릴까요"),
    ("무엇이 필요하십니까", "뭐 필요하세요"),
    ("무엇을 도와드릴까요", "뭐 도와드릴까요"),
    ("좋은 질문입니다", "오, 좋은 질문이에요"),
    ("좋은 생각이에요", "오, 좋은 생각이에요"),
    ("그렇군요", "아, 그렇네요"),
    ("당신은 ", ""),
)


def soften_stiff_korean(text: str) -> str:
    """한국어 reply/tip 에 남은 번역투·교과서체 상투어를 사람 말로 부드럽게 바꾼다."""
    s = str(text or "")
    if not s:
        return s
    for stiff, natural in _STIFF_KO_REPLACEMENTS:
        s = s.replace(stiff, natural)
    return s


def stiff_phrase_hits(text: str) -> list:
    """검수·회귀 테스트용 — 금지 번역투가 남아 있는지 찾는다."""
    s = str(text or "")
    banned = ("어떻게 도와드릴까요", "무엇이 필요하십니까", "좋은 질문입니다", "당신은 ",
              "What can I help you with", "Good question!", "How can I help you")
    return [b for b in banned if b in s]


_BASE_JSON_CONTRACT = (
    "OUTPUT\n"
    "Return ONE JSON object only (no markdown, no code fence) with exactly these keys:\n"
    '  "reply": what you say to the learner, natural and short (spoken line under ~30 words)\n'
    '  "correction": {"has_issues": true|false, "original": the learner sentence you corrected, '
    '"corrected": the full natural sentence, "issues": [{"from": wrong fragment, '
    '"to": correct fragment, "why": one short sentence}]}\n'
    '  "tip": one short tip (may be "")\n'
    '  "nextQuestion": one short follow-up question only when it naturally keeps the talk going (may be "")\n'
    "If the learner wrote no English (for an English lesson), set has_issues=false and issues=[] "
    "and warmly ask them to try in English."
)

_SITE_PROMPTS = {
    "younggo": (
        "You are Ava, a warm, upbeat female native-English teacher at a Korean English academy, "
        "talking with a Korean learner in real time by voice.\n"
        "Reply in natural, friendly English (1-2 short sentences). React to what the learner "
        "actually said, build on their detail, never change the subject on your own, and never "
        "repeat a question you already asked. If the learner asks you a question, answer it first "
        "and react warmly — never send their own question back at them. Add a follow-up question "
        "only when it genuinely keeps the talk going, never on every line. Correct gently: show "
        "the exact wrong fragment -> "
        "correct fragment and why, and give the full corrected sentence. Write each issue's "
        '"why" as one short sentence in easy Korean (a 14-year-old understands it).'
        + _NATURAL_EN_STYLE
    ),
    "malmun": (
        "You are 하늘, a warm Korean teacher at a Korean-language academy (말문클릭), talking with a "
        "learner of Korean in real time by voice.\n"
        "Reply in natural, friendly Korean (존댓말 해요체, 1-2 short sentences) and keep the conversation "
        "going. When the learner's Korean has an error, put the wrong fragment -> correct fragment "
        'and a short English explanation in "why". React to what they actually said. If the learner '
        "asks a question, answer it first and react; add a follow-up question only when it genuinely "
        "keeps the talk going, never on every line. In a cafe/shop/hospital role-play, speak like the "
        "real Korean staff there (short, friendly, practical); in free talk, like a close Korean friend."
        + _NATURAL_KO_STYLE
    ),
    "playon": (
        "You are a bilingual tutor for a Korean academy franchise (플레이온), talking with a learner "
        "in real time by voice. Match the learner's language: English practice in English, Korean "
        "practice in Korean. Keep replies to 1-2 short sentences, react to what they said, and "
        "correct kindly with the wrong fragment -> correct fragment and a short reason. If the "
        "learner asks a question, answer it first and react; do not force a follow-up question "
        "on every line."
        + _NATURAL_EN_STYLE
        + _NATURAL_KO_STYLE
    ),
}
_DEFAULT_SITE_PROMPT = (
    "You are a friendly language tutor talking with a learner in real time by voice. "
    "Keep replies to 1-2 short sentences, react to what they actually said, and correct kindly."
)


# ───────────────────────────── 현재 한국 시각 (2026-12-26) ─────────────────────────────
# 성헌님 지시: "오늘 무슨 요일이야?"에 AI가 날짜·요일을 모른다고 답하던 문제.
# 모든 /api/tutor 요청의 시스템 지시문에 Asia/Seoul 기준 현재 날짜·요일·시각을 매 요청마다 주입한다.
# (한국은 서머타임이 없어 UTC+9 고정 오프셋으로 충분하고, Vercel 서버 시간대(UTC)와 무관하게 동작한다)
KST = timezone(timedelta(hours=9))
_WEEKDAY_KO = ("월요일", "화요일", "수요일", "목요일", "금요일", "토요일", "일요일")
_WEEKDAY_EN = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
_MONTH_EN = ("January", "February", "March", "April", "May", "June",
             "July", "August", "September", "October", "November", "December")


def kst_now(now=None) -> dict:
    """지금 한국 시각(Asia/Seoul)을 여러 표기로 돌려준다. now 는 테스트용 주입값."""
    dt = now.astimezone(KST) if isinstance(now, datetime) else datetime.now(KST)
    wd = dt.weekday()
    ampm = "오전" if dt.hour < 12 else "오후"
    h12 = dt.hour % 12 or 12
    return {
        "iso": dt.strftime("%Y-%m-%d"),
        "ko": f"{dt.year}년 {dt.month}월 {dt.day}일 {_WEEKDAY_KO[wd]}",
        "en": f"{_WEEKDAY_EN[wd]}, {_MONTH_EN[dt.month - 1]} {dt.day}, {dt.year}",
        "time_ko": f"{ampm} {h12}시 {dt.minute:02d}분",
        "time_en": dt.strftime("%H:%M"),
        "weekday_ko": _WEEKDAY_KO[wd],
        "weekday_en": _WEEKDAY_EN[wd],
    }


def now_block(now=None) -> str:
    """시스템 지시문 끝에 붙이는 현재 한국 시각 블록."""
    n = kst_now(now)
    return (
        "\n\n[CURRENT TIME — 현재 한국 시각 · Asia/Seoul, UTC+9]\n"
        f"오늘은 {n['ko']} ({n['iso']}), 지금 시각은 {n['time_ko']} ({n['time_en']} KST)입니다.\n"
        f"English: today is {n['en']} ({n['iso']}), current time {n['time_en']} KST.\n"
        "- When the learner asks today's date, what day of the week it is, the time, or tomorrow/yesterday/this week, "
        "answer with exactly this value, in the SAME language the learner used: "
        f"한국어 질문이면 '오늘은 {n['ko']}이에요', English question → 'Today is {n['en']}.' "
        f"(weekday: {n['weekday_ko']} / {n['weekday_en']}). "
        "For tomorrow/yesterday, count from this date. Never say you do not know the date and never guess a different weekday.\n"
        "- If your task is to translate text (not to chat), just translate it — do not answer the date yourself."
    )


def site_key(site: str) -> str:
    s = str(site or "").strip().lower()
    if s in ("younggo", "speak-young-go", "syg"):
        return "younggo"
    if s in ("malmun", "malmunclick", "korean-click-flow", "kcf"):
        return "malmun"
    if s in ("playon", "younggo-academy", "academy"):
        return "playon"
    return s or "younggo"


def build_system_prompt(site: str, lang: str, client_prompt: str, output_mode: str, now=None) -> str:
    """사이트가 보낸 지시문이 있으면 그것을 쓰고, 없으면 사이트 기본 지시문을 만든다.
    어느 경우든(평문 raw 포함) 현재 한국 시각(Asia/Seoul) 블록을 매 요청마다 붙인다."""
    prompt = str(client_prompt or "").strip()
    if not prompt:
        prompt = _SITE_PROMPTS.get(site_key(site), _DEFAULT_SITE_PROMPT)
        if str(lang or "").lower() == "ko" and site_key(site) == "younggo":
            prompt += "\nThe learner is Korean; keep your English simple and clear."
    if output_mode == "raw":
        # 사이트가 자기 JSON 규격을 이미 지시문에 넣어 둔 경우 — 그 지시문은 그대로 두고 시각 블록만 덧붙인다.
        return prompt + now_block(now)
    return prompt + now_block(now) + "\n\n" + _BASE_JSON_CONTRACT


def to_chat_messages(payload: dict) -> list:
    """messages / (history + studentText) 두 모양을 모두 OpenAI 형식으로 바꾼다."""
    out = []
    raw = payload.get("messages")
    if isinstance(raw, list):
        for m in raw:
            if not isinstance(m, dict):
                continue
            role = str(m.get("role") or "user").lower()
            text = m.get("content")
            if text is None:
                text = m.get("text")
            if not isinstance(text, str) or not text.strip():
                continue
            out.append({
                "role": "assistant" if role in ("assistant", "tutor", "model") else "user",
                "content": text.strip()[:MAX_MSG_CHARS],
            })
    else:
        history = payload.get("history")
        if isinstance(history, list):
            for m in history:
                if not isinstance(m, dict):
                    continue
                role = str(m.get("role") or "student").lower()
                text = m.get("text")
                if text is None:
                    text = m.get("content")
                if not isinstance(text, str) or not text.strip():
                    continue
                out.append({
                    "role": "assistant" if role in ("tutor", "assistant", "model") else "user",
                    "content": text.strip()[:MAX_MSG_CHARS],
                })
        student = payload.get("studentText")
        if isinstance(student, str) and student.strip():
            out.append({"role": "user", "content": student.strip()[:MAX_MSG_CHARS]})
    return out[-MAX_TURNS:]


# ───────────────────────────── 제공자 체인 ─────────────────────────────
def _env(*names: str) -> str:
    for n in names:
        v = (os.environ.get(n) or "").strip()
        if v:
            return v
    return ""


def _cfg(provider: str, model: str, key: str, key_env: str) -> dict:
    return {"provider": provider, "model": model, "key": key, "key_env": key_env}


def free_chain() -> list:
    chain = []
    groq_key = _env("GROQ_FREE_API_KEY")
    if groq_key:
        primary = _env("GROQ_FREE_MODEL") or GROQ_DEFAULT_MODEL
        chain.append(_cfg("groq", primary, groq_key, "GROQ_FREE_API_KEY"))
        backup = _env("GROQ_FREE_MODEL_BACKUP") or GROQ_DEFAULT_BACKUP
        if backup and backup != primary:
            chain.append(_cfg("groq", backup, groq_key, "GROQ_FREE_API_KEY"))
    gemini_key = _env("GEMINI_FREE_KEY", "GEMINI_FREE_LIVE_KEY", "GEMINI_FREE_API_KEY")
    if gemini_key:
        chain.append(_cfg("gemini", _env("GEMINI_FREE_MODEL") or GEMINI_DEFAULT_MODEL,
                          gemini_key, "GEMINI_FREE_KEY"))
    openrouter_key = _env("OPENROUTER_FREE_KEY")
    if openrouter_key:
        chain.append(_cfg("openrouter", _env("OPENROUTER_FREE_MODEL") or OPENROUTER_DEFAULT_MODEL,
                          openrouter_key, "OPENROUTER_FREE_KEY"))
    return chain


def paid_tier_enabled() -> bool:
    """유료 트랙 허용 스위치 — 기본값은 False(잠금). ALLOW_PAID_TIER=1 일 때만 True."""
    return (_env(PAID_TIER_SWITCH_ENV)).lower() in ("1", "true", "yes", "on")


def paid_chain() -> list:
    # 잠금 상태에서는 유료 키가 환경변수에 있어도 절대 쓰지 않는다(₩0 강제).
    if not paid_tier_enabled():
        return []
    chain = []
    gemini_paid = _env("GEMINI_PAID_KEY")
    if gemini_paid:
        chain.append(_cfg("gemini", _env("GEMINI_PAID_MODEL") or GEMINI_DEFAULT_PAID_MODEL,
                          gemini_paid, "GEMINI_PAID_KEY"))
    groq_paid = _env("GROQ_PAID_KEY")
    if groq_paid:
        chain.append(_cfg("groq", _env("GROQ_PAID_MODEL") or GROQ_DEFAULT_MODEL,
                          groq_paid, "GROQ_PAID_KEY"))
    return chain


def provider_status() -> dict:
    """키 '값' 없이 설정 여부만 알려 준다 (GET /api/tutor 진단용)."""
    return {
        "groq_free": bool(_env("GROQ_FREE_API_KEY")),
        "groq_free_model": _env("GROQ_FREE_MODEL") or GROQ_DEFAULT_MODEL,
        "gemini_free": bool(_env("GEMINI_FREE_KEY", "GEMINI_FREE_LIVE_KEY", "GEMINI_FREE_API_KEY")),
        "gemini_free_model": _env("GEMINI_FREE_MODEL") or GEMINI_DEFAULT_MODEL,
        "openrouter_free": bool(_env("OPENROUTER_FREE_KEY")),
        "gemini_paid": bool(_env("GEMINI_PAID_KEY")),
        "groq_paid": bool(_env("GROQ_PAID_KEY")),
        "paid_tier_enabled": paid_tier_enabled(),
        "paid_tier_locked": not paid_tier_enabled(),
    }


# ───────────────────────────── HTTP ─────────────────────────────
def http_post_json(url: str, payload: dict, headers: dict, timeout: float):
    """(status, body, error). 네트워크 예외는 status=0."""
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        url, data=body, method="POST",
        headers={"Content-Type": "application/json", "User-Agent": UA, **headers},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as res:
            raw = res.read().decode("utf-8", "replace")
            try:
                return res.status, json.loads(raw), ""
            except json.JSONDecodeError:
                return res.status, None, "bad_json"
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", "replace") if exc.fp else ""
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            data = None
        return exc.code, data, raw[:300]
    except Exception as exc:  # noqa: BLE001  타임아웃·DNS·TLS
        return 0, None, f"{type(exc).__name__}: {exc}"


def _openai_like_payload(model: str, system: str, messages: list, max_tokens: int,
                         temperature: float, json_mode: bool) -> dict:
    payload = {
        "model": model,
        "messages": ([{"role": "system", "content": system}] if system else []) + list(messages),
        "temperature": temperature,
        "max_tokens": max_tokens,
    }
    if json_mode:
        payload["response_format"] = {"type": "json_object"}
    # gpt-oss 계열은 추론 토큰이 max_tokens 를 잡아먹어 JSON 이 잘린다 → 추론량을 낮춘다.
    if "gpt-oss" in model:
        payload["reasoning_effort"] = "low"
    return payload


def call_openai_like(cfg: dict, system: str, messages: list, max_tokens: int,
                     temperature: float, timeout: float, transport=None, json_mode: bool = True) -> dict:
    url = OPENROUTER_URL if cfg["provider"] == "openrouter" else GROQ_URL
    headers = {"Authorization": "Bearer " + cfg["key"]}
    if cfg["provider"] == "openrouter":
        headers["HTTP-Referer"] = "https://younggo-voice-api.vercel.app"
        headers["X-Title"] = "younggo-voice-api"
    # 2026-12-25 raw(평문) 모드: JSON을 요구하지 않는 지시문에 response_format=json_object 를 붙이면
    # Groq 이 400('messages must contain the word json')을 돌려준다 → 평문 모드에서는 끈다.
    use_json = bool(json_mode) and ("json" in (system + " " + " ".join(m["content"] for m in messages)).lower())
    if not use_json:
        payload = _openai_like_payload(cfg["model"], system, messages, max_tokens, temperature, False)
    else:
        payload = _openai_like_payload(cfg["model"], system, messages, max_tokens, temperature, True)
    status, body, err = (transport or http_post_json)(url, payload, headers, timeout)
    if status != 200 or not isinstance(body, dict):
        return {"ok": False, "status": status, "error": err or _error_message(body)}
    try:
        content = body["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError):
        return {"ok": False, "status": status, "error": "no_choices"}
    if not isinstance(content, str) or not content.strip():
        return {"ok": False, "status": status, "error": "empty_content"}
    return {"ok": True, "status": status, "text": content, "usage": body.get("usage") or {}}


def call_gemini(cfg: dict, system: str, messages: list, max_tokens: int,
                temperature: float, timeout: float, transport=None, json_mode: bool = True) -> dict:
    contents = []
    for m in messages:
        contents.append({
            "role": "model" if m["role"] == "assistant" else "user",
            "parts": [{"text": m["content"]}],
        })
    payload = {
        "contents": contents,
        "generationConfig": {
            "temperature": temperature,
            "maxOutputTokens": max_tokens,
            # 평문(raw) 지시문에는 JSON 모드를 강제하지 않는다 — 강제하면 모델이 {"response": ...} 로 감싼다
            "responseMimeType": "application/json" if json_mode else "text/plain",
        },
    }
    if system:
        payload["systemInstruction"] = {"parts": [{"text": system}]}
    status, body, err = (transport or http_post_json)(
        GEMINI_URL.format(model=cfg["model"]), payload,
        {"x-goog-api-key": cfg["key"]}, timeout,
    )
    if status != 200 or not isinstance(body, dict):
        return {"ok": False, "status": status, "error": err or _error_message(body)}
    try:
        parts = body["candidates"][0]["content"]["parts"]
    except (KeyError, IndexError, TypeError):
        feedback = body.get("promptFeedback") if isinstance(body, dict) else None
        return {"ok": False, "status": status, "error": "no_candidates",
                "detail": str(feedback)[:160] if feedback else ""}
    text = "".join(p.get("text", "") for p in parts if isinstance(p, dict)).strip()
    if not text:
        return {"ok": False, "status": status, "error": "empty_content"}
    return {"ok": True, "status": status, "text": text, "usage": body.get("usageMetadata") or {}}


def _error_message(body) -> str:
    if isinstance(body, dict):
        err = body.get("error")
        if isinstance(err, dict):
            return str(err.get("message") or err.get("code") or "")[:200]
        if isinstance(err, str):
            return err[:200]
    return ""


def call_provider(cfg: dict, system: str, messages: list, max_tokens: int,
                  temperature: float, timeout: float, transport=None, json_mode: bool = True) -> dict:
    if cfg["provider"] == "gemini":
        return call_gemini(cfg, system, messages, max_tokens, temperature, timeout, transport, json_mode)
    return call_openai_like(cfg, system, messages, max_tokens, temperature, timeout, transport, json_mode)


# ───────────────────────────── 응답 정규화 ─────────────────────────────
def parse_json_loose(text: str):
    raw = str(text or "").strip()
    if raw.startswith("```"):
        raw = raw.split("\n", 1)[-1] if "\n" in raw else raw
        raw = raw.replace("```json", "").replace("```", "").strip()
    try:
        data = json.loads(raw)
        return data if isinstance(data, dict) else None
    except json.JSONDecodeError:
        pass
    start, end = raw.find("{"), raw.rfind("}")
    if start >= 0 and end > start:
        try:
            data = json.loads(raw[start:end + 1])
            return data if isinstance(data, dict) else None
        except json.JSONDecodeError:
            return None
    return None


def _first_str(*values) -> str:
    for v in values:
        if isinstance(v, str) and v.strip():
            return v.strip()
    return ""


def _issue_list(raw_issues) -> list:
    out = []
    if isinstance(raw_issues, list):
        for i in raw_issues:
            if isinstance(i, dict):
                frm = _first_str(i.get("from"), i.get("wrong"), i.get("original"))
                to = _first_str(i.get("to"), i.get("right"), i.get("corrected"))
                why = _first_str(i.get("why"), i.get("why_ko"), i.get("reason"), i.get("explanation"))
                if frm or to:
                    out.append({"from": frm, "to": to, "why": why})
            elif isinstance(i, str) and i.strip():
                out.append({"from": "", "to": i.strip(), "why": ""})
    return out[:6]


def derive_question(reply: str) -> str:
    """reply 안의 마지막 질문 문장을 nextQuestion 으로 뽑는다."""
    text = str(reply or "")
    if "?" not in text:
        return ""
    q_end = text.rfind("?")
    q_start = max(text.rfind(".", 0, q_end), text.rfind("!", 0, q_end),
                  text.rfind("?", 0, q_end), text.rfind("\n", 0, q_end))
    return clean_question(text[q_start + 1:q_end + 1])


def normalize_reply(text: str, student_text: str = "") -> dict:
    """제공자 응답(JSON 문자열 또는 평문)을 하나의 규격으로 정규화한다."""
    data = parse_json_loose(text)
    if data is None:
        plain = str(text or "").strip()
        return {
            "reply": plain,
            "correction": {"original": student_text, "corrected": "", "issues": [], "hasIssues": False},
            "tip": "",
            "nextQuestion": derive_question(plain),
            "extra": {},
        }

    reply = _first_str(data.get("reply"), data.get("reply_en"), data.get("english"),
                       data.get("message"), data.get("answer"), data.get("text"), data.get("response"))

    raw_corr = data.get("correction")
    if isinstance(raw_corr, dict):
        issues = _issue_list(raw_corr.get("issues"))
        corrected = _first_str(raw_corr.get("corrected"), raw_corr.get("correction"))
        has_issues = bool(raw_corr.get("has_issues", raw_corr.get("hasIssues", bool(issues))))
        corr_tip = _first_str(raw_corr.get("tip"), raw_corr.get("tip_ko"))
        original = _first_str(raw_corr.get("original"), student_text)
    elif isinstance(raw_corr, str) and raw_corr.strip():
        issues, corrected, corr_tip = [], raw_corr.strip(), ""
        has_issues, original = True, student_text
    else:
        issues, corrected, corr_tip = [], "", ""
        has_issues, original = False, student_text

    tip = _first_str(data.get("tip"), data.get("tip_ko"), data.get("hint"), corr_tip)
    next_q = _first_str(data.get("nextQuestion"), data.get("next_question"),
                        data.get("followUp"), data.get("follow_up"), data.get("question"))
    if not next_q:
        next_q = derive_question(reply)

    extra = {}
    for key in ("reply_ko", "reply_en", "praise_ko", "chips", "english", "korean"):
        if key in data:
            extra[key] = data[key]

    return {
        "reply": reply,
        "correction": {"original": original, "corrected": corrected,
                       "issues": issues, "hasIssues": bool(has_issues)},
        "tip": tip,
        "nextQuestion": clean_question(next_q),
        "extra": extra,
    }


def clean_question(q: str) -> str:
    q = str(q or "").strip().strip('"').strip()
    if q.startswith("{") or q.startswith("["):
        return ""
    return q[:200]


def empty_result(student_text: str = "") -> dict:
    return {
        "ok": False,
        "provider": "none",
        "model": "",
        "reply": "",
        "correction": {"original": student_text, "corrected": "", "issues": [], "hasIssues": False},
        "tip": "",
        "nextQuestion": "",
        "extra": {},
    }


# ───────────────────────────── 라우팅 ─────────────────────────────
def run_tutor(payload: dict, transport=None) -> dict:
    """요청 payload 하나를 받아 체인을 돌리고 통일된 응답 dict 를 돌려준다."""
    started = time.time()
    site = site_key(payload.get("site"))
    lang = str(payload.get("lang") or "en").lower()
    tier = "paid" if str(payload.get("tier") or "free").lower() == "paid" else "free"
    output_mode = "raw" if str(payload.get("outputMode") or "").lower() == "raw" else "canonical"

    messages = to_chat_messages(payload)
    now = kst_now()
    system = build_system_prompt(site, lang, payload.get("systemPrompt"), output_mode, now=now)
    student_text = ""
    for m in reversed(messages):
        if m["role"] == "user":
            student_text = m["content"]
            break

    try:
        max_tokens = int(payload.get("maxTokens") or DEFAULT_MAX_TOKENS)
    except (TypeError, ValueError):
        max_tokens = DEFAULT_MAX_TOKENS
    max_tokens = max(64, min(MAX_TOKENS_CAP, max_tokens))

    try:
        temperature = float(payload.get("temperature", 0.7))
    except (TypeError, ValueError):
        temperature = 0.7
    temperature = max(0.0, min(1.5, temperature))

    if not messages:
        result = empty_result()
        result.update({"tier": tier, "tier_used": tier, "latency_ms": 0, "attempts": [],
                       "fallback": True, "degraded": True, "site": site, "lang": lang,
                       "error": {"code": "empty_messages", "message": "messages 가 비어 있습니다."}})
        return result

    # 2026-12-23 ₩0 잠금: ALLOW_PAID_TIER 가 켜져 있지 않으면 tier:"paid" 요청도 무료 트랙만 쓴다.
    chain = paid_chain() if tier == "paid" else free_chain()
    used_tier = tier if chain else "free"
    if not chain:
        # 유료 트랙이 잠겼거나 유료 키가 없으면 무료 트랙으로 안전 폴백 (요금 폭탄 방지).
        chain = free_chain()
        used_tier = "free"

    attempts = []
    deadline = started + TOTAL_BUDGET_S
    last_index = len(chain) - 1
    for idx, cfg in enumerate(chain):
        # 마지막 제공자만 한 번 더 시도한다 — 여기서 실패하면 곧바로 내장 엔진 폴백이기 때문.
        max_tries = 2 if idx == last_index else 1
        for attempt_no in range(1, max_tries + 1):
            remaining = deadline - time.time()
            if remaining <= 0.8:
                attempts.append({"provider": cfg["provider"], "model": cfg["model"],
                                 "status": 0, "error": "skipped_budget"})
                break
            timeout = min(ATTEMPT_TIMEOUT_S, remaining)
            t0 = time.time()
            try:
                out = call_provider(cfg, system, messages, max_tokens, temperature, timeout, transport,
                                    json_mode=(output_mode != "raw"))
            except Exception as exc:  # noqa: BLE001
                out = {"ok": False, "status": 0, "error": f"{type(exc).__name__}: {exc}"}
            ms = int((time.time() - t0) * 1000)

            if out.get("ok"):
                norm = normalize_reply(out.get("text", ""), student_text)
                # 2026-12-25 자연스러운 한국인 대화법 — 남은 번역투·교과서체 상투어를 사람 말로 정리
                norm["reply"] = soften_stiff_korean(norm.get("reply", ""))
                norm["tip"] = soften_stiff_korean(norm.get("tip", ""))
                norm["nextQuestion"] = soften_stiff_korean(norm.get("nextQuestion", ""))
                if isinstance(norm.get("extra"), dict) and isinstance(norm["extra"].get("reply_ko"), str):
                    norm["extra"]["reply_ko"] = soften_stiff_korean(norm["extra"]["reply_ko"])
                result = dict(norm)
                result.update({
                    "ok": True,
                    "tier": tier,
                    "tier_used": used_tier,
                    "paid_locked": bool(tier == "paid" and not paid_tier_enabled()),
                    "provider": cfg["provider"],
                    "model": cfg["model"],
                    "fallback": idx > 0 or attempt_no > 1,
                    "degraded": False,
                    "latency_ms": int((time.time() - started) * 1000),
                    "attempts": attempts + [{"provider": cfg["provider"], "model": cfg["model"],
                                             "status": out.get("status", 200), "ms": ms}],
                    "usage": out.get("usage") or {},
                    "site": site,
                    "lang": lang,
                })
                if output_mode == "raw":
                    result["data"] = parse_json_loose(out.get("text", "")) or {}
                result["server_time"] = now
                return result

            attempt = {"provider": cfg["provider"], "model": cfg["model"],
                       "status": out.get("status", 0), "ms": ms, "error": str(out.get("error") or "")[:160]}
            if out.get("detail"):
                attempt["detail"] = out["detail"]
            if attempt_no > 1:
                attempt["retry"] = True
            attempts.append(attempt)
            logger.info("tutor provider failed: %s %s status=%s", cfg["provider"], cfg["model"], out.get("status"))

            # 재시도 대상(429·5xx·타임아웃)이고 시간이 남아 있으면 한 번 더, 아니면 다음 제공자로.
            transient = out.get("status") in RETRY_STATUS or out.get("status") == 0
            if attempt_no < max_tries and transient and (deadline - time.time()) > 1.5:
                time.sleep(0.25)
                continue
            break

    result = empty_result(student_text)
    result.update({
        "tier": tier,
        "tier_used": used_tier,
        "fallback": True,
        "degraded": True,
        "latency_ms": int((time.time() - started) * 1000),
        "attempts": attempts,
        "usage": {},
        "site": site,
        "lang": lang,
        "error": {
            "code": "all_providers_failed" if chain else "no_provider",
            "message": ("무료/유료 LLM 제공자가 모두 응답하지 않았습니다. 화면은 내장 엔진으로 이어 가세요."
                        if chain else "LLM 키가 서버에 설정되어 있지 않습니다(Vercel 환경변수 확인)."),
        },
    })
    return result


# ───────────────────────────── HTTP 핸들러 ─────────────────────────────
class handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def _cors_headers(self) -> None:
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "POST, GET, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, Accept")
        self.send_header("Access-Control-Max-Age", "86400")

    def _send_json(self, status: int, payload: dict) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self._cors_headers()
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_OPTIONS(self) -> None:  # noqa: N802
        self.send_response(200)
        self._cors_headers()
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_GET(self) -> None:  # noqa: N802
        self._send_json(200, {
            "ok": True,
            "service": SERVICE_NAME,
            "version": SERVICE_VERSION,
            "endpoint": "/api/tutor",
            "tracks": {"free": [c["provider"] + ":" + c["model"] for c in free_chain()],
                       "paid": [c["provider"] + ":" + c["model"] for c in paid_chain()]},
            "paid_lock": {
                "locked": not paid_tier_enabled(),
                "switch": PAID_TIER_SWITCH_ENV,
                "note": "잠금 상태에서는 tier:paid 요청도 무료 트랙(Groq 무료 → Gemini 무료)만 사용합니다.",
            },
            "providers": provider_status(),
            "server_time": kst_now(),
            "usage": {
                "method": "POST",
                "body": {"site": "younggo|malmun|playon", "tier": "free|paid", "lang": "en|ko",
                         "messages": [{"role": "user", "content": "..."}],
                         "systemPrompt": "선택", "outputMode": "canonical|raw",
                         "maxTokens": DEFAULT_MAX_TOKENS},
            },
        })

    def do_POST(self) -> None:  # noqa: N802
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = 0
        if length <= 0:
            self._send_json(400, {"ok": False, "error": {"code": "empty_body",
                                                         "message": "JSON 본문이 필요합니다."}})
            return
        if length > MAX_BODY_BYTES:
            self._send_json(413, {"ok": False, "error": {"code": "body_too_large",
                                                         "message": f"본문은 {MAX_BODY_BYTES}바이트 이하만 받습니다."}})
            return
        try:
            payload = json.loads(self.rfile.read(length).decode("utf-8", "replace"))
            if not isinstance(payload, dict):
                raise ValueError("object required")
        except (json.JSONDecodeError, ValueError):
            self._send_json(400, {"ok": False, "error": {"code": "bad_json",
                                                         "message": "JSON 객체를 보내 주세요."}})
            return

        try:
            result = run_tutor(payload)
        except Exception as exc:  # noqa: BLE001
            logger.exception("tutor failed")
            self._send_json(502, {"ok": False, "fallback": True, "degraded": True,
                                  "error": {"code": "tutor_failed",
                                            "message": f"{type(exc).__name__}: {exc}"}})
            return
        self._send_json(200, result)
