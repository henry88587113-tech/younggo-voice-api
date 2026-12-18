"""Vercel Python 엔트리포인트 — 한 함수가 경로에 따라 /api/tts · /api/tutor · /api/push 로 나뉜다.

pyproject.toml 의 `[tool.vercel] entrypoint = "api.app:handler"` 가 이 클래스를 가리킨다.
(이 프로젝트는 단일 Python 함수로 빌드되므로, 함수가 하나뿐인 구조에서는 새 엔드포인트를
 추가하려면 이렇게 경로 분기 지점이 필요하다.)

    GET  /api/tts?text=...   → 성우 음성 합성 (api/tts.py)
    POST /api/tutor          → Free/Paid 2트랙 LLM 라우터 (api/tutor.py)
    GET  /api/tutor          → 라우터 설정·제공자 상태 안내
    GET  /api/push           → Web Push 서버 안내 · ?action=vapid → VAPID 공개키 (api/push.py)
    POST /api/push           → 관리자 알림 일괄 발송 (X-Push-Secret)
"""

from urllib.parse import urlparse

from api.tts import handler as TTSHandler
from api.tutor import handler as TutorHandler

try:  # push 모듈이 로드에 실패해도 기존 /api/tts · /api/tutor 는 그대로 살아 있게
    from api.push import handler as PushHandler
    _PUSH_IMPORT_ERROR = None
except Exception as _exc:  # noqa: BLE001
    PushHandler = None
    _PUSH_IMPORT_ERROR = f"{type(_exc).__name__}: {_exc}"

_TUTOR_PATHS = ("/api/tutor", "/api/tutor.py")
_PUSH_PATHS = ("/api/push", "/api/push.py")


class handler(TTSHandler):
    """경로를 보고 엔드포인트 핸들러로 넘긴다. CORS 헤더는 tts/tutor 공통."""

    def _cors_headers(self) -> None:
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, Accept")
        self.send_header("Access-Control-Expose-Headers", "Content-Length, Content-Type")
        self.send_header("Access-Control-Max-Age", "86400")

    def _path(self) -> str:
        return urlparse(self.path).path.rstrip("/")

    def _is_tutor(self) -> bool:
        return self._path() in [p.rstrip("/") for p in _TUTOR_PATHS]

    def _is_push(self) -> bool:
        return self._path() in [p.rstrip("/") for p in _PUSH_PATHS]

    def do_OPTIONS(self) -> None:  # noqa: N802
        if self._is_push():
            if PushHandler is None:
                self.send_response(503)
                self._cors_headers()
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            return PushHandler.do_OPTIONS(self)
        self.send_response(200)
        self._cors_headers()
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_GET(self) -> None:  # noqa: N802
        if self._is_push():
            if PushHandler is None:
                return self._send_json(503, {"ok": False, "error": {"code": "push_unavailable",
                                                                     "message": _PUSH_IMPORT_ERROR}})
            return PushHandler.do_GET(self)
        if self._is_tutor():
            return TutorHandler.do_GET(self)
        return TTSHandler.do_GET(self)

    def do_POST(self) -> None:  # noqa: N802
        if self._is_push():
            if PushHandler is None:
                return self._send_json(503, {"ok": False, "error": {"code": "push_unavailable",
                                                                     "message": _PUSH_IMPORT_ERROR}})
            return PushHandler.do_POST(self)
        if self._is_tutor():
            return TutorHandler.do_POST(self)
        self._send_json(405, {
            "ok": False,
            "error": {"code": "method_not_allowed",
                      "message": "POST 는 /api/tutor 또는 /api/push 로 보내 주세요. /api/tts 는 GET 입니다."},
        })
