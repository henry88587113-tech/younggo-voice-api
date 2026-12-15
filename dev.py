"""로컬 미리보기 서버 (Vercel 없이 확인용)

    python dev.py            → http://localhost:8000
    python dev.py 9000       → 포트 지정

/api/tts · /api/tutor 는 실제 Vercel 함수(api/tts.py · api/tutor.py)를 그대로 사용하고,
나머지 경로는 public/ 폴더의 파일을 서빙합니다.
"""

import sys
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse

from api.tts import handler as TTSHandler
from api.tutor import handler as TutorHandler


class DevHandler(TTSHandler, SimpleHTTPRequestHandler):
    def do_GET(self):  # noqa: N802
        path = urlparse(self.path).path
        if path in ("/api/tts", "/api/tts.py"):
            return TTSHandler.do_GET(self)
        if path in ("/api/tutor", "/api/tutor.py"):
            return TutorHandler.do_GET(self)
        return SimpleHTTPRequestHandler.do_GET(self)

    def do_POST(self):  # noqa: N802
        path = urlparse(self.path).path
        if path in ("/api/tutor", "/api/tutor.py"):
            return TutorHandler.do_POST(self)
        return SimpleHTTPRequestHandler.do_POST(self)

    def do_OPTIONS(self):  # noqa: N802
        return TTSHandler.do_OPTIONS(self)


def main() -> None:
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8000
    server = ThreadingHTTPServer(("0.0.0.0", port), partial(DevHandler, directory="public"))
    print(f"younggo-voice-api dev server → http://localhost:{port}  (종료: Ctrl+C)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
