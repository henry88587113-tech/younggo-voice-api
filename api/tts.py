"""younggo-voice-api — Edge-TTS 기반 무료 음성 합성 마이크로서비스 (Vercel Serverless Function).

사용 예)
    GET /api/tts?text=안녕하세요&voice=ko-KR-SunHiNeural&rate=+0%
    GET /api/tts                      → 서비스 정보(JSON)

응답: audio/mpeg (MP3 바이너리)
"""

import asyncio
import json
import logging
import re
from http.server import BaseHTTPRequestHandler
from urllib.parse import parse_qs, urlparse

import edge_tts

MAX_TEXT_LENGTH = 500
SERVICE_NAME = "younggo-voice-api"
SERVICE_VERSION = "1.0.0"

# 기본 보이스 (언어별)
DEFAULT_VOICES = {
    "ko": "ko-KR-SunHiNeural",          # 선희 · 여성
    "en": "en-US-AvaMultilingualNeural",  # Ava · 여성 (다국어)
}

# 사용 안내용 보이스 목록 (실제로는 Edge-TTS 의 모든 보이스를 voice 파라미터로 지정 가능)
VOICE_CATALOG = {
    "ko": [
        {"voice": "ko-KR-SunHiNeural", "name": "선희", "gender": "여성", "note": "말문클릭 '하늘' 추천"},
        {"voice": "ko-KR-InJoonNeural", "name": "인준", "gender": "남성", "note": "말문클릭 '인준' 추천"},
        {"voice": "ko-KR-HyunsuMultilingualNeural", "name": "현수", "gender": "남성", "note": "한국어+영어 혼용"},
        {"voice": "ko-KR-JiMinNeural", "name": "지민", "gender": "여성", "note": "또렷한 낭독체"},
        {"voice": "ko-KR-SeoHyeonNeural", "name": "서현", "gender": "여성", "note": "부드러운 대화체"},
        {"voice": "ko-KR-BongJinNeural", "name": "봉진", "gender": "남성", "note": "차분한 낭독체"},
    ],
    "en": [
        {"voice": "en-US-AvaMultilingualNeural", "name": "Ava", "gender": "여성", "note": "다국어 · 기본"},
        {"voice": "en-US-GuyNeural", "name": "Guy", "gender": "남성", "note": "또렷한 대화체"},
        {"voice": "en-US-JennyNeural", "name": "Jenny", "gender": "여성", "note": "친근한 대화체"},
        {"voice": "en-US-EmmaMultilingualNeural", "name": "Emma", "gender": "여성", "note": "다국어"},
        {"voice": "en-US-AndrewMultilingualNeural", "name": "Andrew", "gender": "남성", "note": "다국어"},
        {"voice": "en-GB-SoniaNeural", "name": "Sonia", "gender": "여성", "note": "영국식 발음"},
    ],
}

_HANGUL = re.compile(r"[\uac00-\ud7a3]")
_VOICE_RE = re.compile(r"^[a-zA-Z]{2,3}-[A-Za-z]{2,4}-[A-Za-z0-9]+Neural$")
_RATE_RE = re.compile(r"^[+-]\d{1,3}%$")
_PITCH_RE = re.compile(r"^[+-]\d{1,3}Hz$")

logger = logging.getLogger(SERVICE_NAME)


def detect_lang(text: str) -> str:
    """한글이 하나라도 있으면 ko, 아니면 en."""
    return "ko" if _HANGUL.search(text) else "en"


def _repair_mojibake(text: str) -> str:
    """UTF-8 바이트를 latin-1 로 잘못 해석한 경우(예: 'ì•ˆë…•')를 되돌립니다."""
    if text.isascii() or _HANGUL.search(text):
        return text
    try:
        fixed = text.encode("latin-1").decode("utf-8")
    except (UnicodeEncodeError, UnicodeDecodeError):
        return text
    return fixed if _HANGUL.search(fixed) else text


def clean_text(raw: str) -> str:
    text = _repair_mojibake((raw or "").replace("\r\n", "\n").strip())
    # 제어문자 제거 (줄바꿈은 유지)
    text = "".join(ch for ch in text if ch == "\n" or ch >= " ")
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


async def synthesize(text: str, voice: str, rate: str, pitch: str | None = None) -> bytes:
    kwargs = {"rate": rate}
    if pitch:
        kwargs["pitch"] = pitch
    communicate = edge_tts.Communicate(text, voice, **kwargs)
    chunks: list[bytes] = []
    async for item in communicate.stream():
        if item.get("type") == "audio" and item.get("data"):
            chunks.append(item["data"])
    return b"".join(chunks)


class handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    # ---------- 응답 도우미 ----------
    def _cors_headers(self) -> None:
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, Accept")
        self.send_header("Access-Control-Expose-Headers", "Content-Length, Content-Type")

    def _send_json(self, status: int, payload: dict) -> None:
        body = json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")
        self.send_response(status)
        self._cors_headers()
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _send_audio(self, audio: bytes) -> None:
        self.send_response(200)
        self._cors_headers()
        self.send_header("Content-Type", "audio/mpeg")
        self.send_header("Content-Length", str(len(audio)))
        self.send_header("Cache-Control", "public, max-age=86400, s-maxage=86400")
        self.end_headers()
        self.wfile.write(audio)

    # ---------- 라우팅 ----------
    def do_OPTIONS(self) -> None:  # noqa: N802
        self.send_response(200)
        self._cors_headers()
        self.send_header("Access-Control-Max-Age", "86400")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_GET(self) -> None:  # noqa: N802
        try:
            params = parse_qs(urlparse(self.path).query)
            text = clean_text((params.get("text") or [""])[0])

            # text 없이 호출하면 서비스 정보 안내
            if not text:
                self._send_json(200, self._info())
                return

            if len(text) > MAX_TEXT_LENGTH:
                self._send_json(
                    400,
                    {
                        "error": "text_too_long",
                        "message": f"text 는 최대 {MAX_TEXT_LENGTH}자까지 가능합니다. (요청: {len(text)}자)",
                        "max_length": MAX_TEXT_LENGTH,
                    },
                )
                return

            lang_param = (params.get("lang") or [""])[0].lower().strip()
            lang = lang_param if lang_param in ("ko", "en") else detect_lang(text)

            voice = (params.get("voice") or [""])[0].strip() or DEFAULT_VOICES[lang]
            if not _VOICE_RE.match(voice):
                self._send_json(
                    400,
                    {
                        "error": "invalid_voice",
                        "message": "'ko-KR-SunHiNeural' 형식의 Edge-TTS 보이스 이름이어야 합니다.",
                        "voice": voice,
                    },
                )
                return

            rate = (params.get("rate") or [""])[0].strip() or "+0%"
            if not _RATE_RE.match(rate):
                self._send_json(400, {"error": "invalid_rate", "message": "'+0%', '-10%' 형식이어야 합니다.", "rate": rate})
                return

            pitch = (params.get("pitch") or [""])[0].strip() or None
            if pitch and not _PITCH_RE.match(pitch):
                self._send_json(400, {"error": "invalid_pitch", "message": "'+0Hz', '-20Hz' 형식이어야 합니다.", "pitch": pitch})
                return

            audio = asyncio.run(synthesize(text, voice, rate, pitch))
            if not audio:
                self._send_json(502, {"error": "empty_audio", "message": "음성 엔진이 빈 응답을 보냈습니다. 잠시 후 다시 시도해 주세요."})
                return

            self._send_audio(audio)
        except Exception as exc:  # noqa: BLE001
            logger.exception("tts failed")
            self._send_json(502, {"error": "tts_failed", "message": f"음성 합성 실패: {type(exc).__name__}: {exc}"})

    # ---------- 정보 ----------
    def _info(self) -> dict:
        return {
            "ok": True,
            "service": SERVICE_NAME,
            "version": SERVICE_VERSION,
            "engine": "edge-tts",
            "endpoint": "/api/tts",
            "usage": "GET /api/tts?text=안녕하세요&voice=ko-KR-SunHiNeural&rate=+0%",
            "params": {
                "text": f"필수 · 최대 {MAX_TEXT_LENGTH}자 (URL 인코딩)",
                "voice": "선택 · 기본값 " + " / ".join(f"{k}: {v}" for k, v in DEFAULT_VOICES.items()),
                "lang": "선택 · ko | en (생략 시 한글 포함 여부로 자동 판별)",
                "rate": "선택 · +0% (기본), -20% ~ +50%",
                "pitch": "선택 · +0Hz (기본)",
            },
            "response": "audio/mpeg",
            "default_voices": DEFAULT_VOICES,
            "voices": VOICE_CATALOG,
        }
