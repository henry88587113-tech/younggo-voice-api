"""younggo-voice-api — /api/push : 0원 Web Push(VAPID) 발송 엔드포인트 (Vercel Serverless Function).

4대 사이트(배틀링고 이식판 · 영고 · 말문클릭 · 플레이온)의 PWA가 완전히 꺼져 있어도
폰 상단에 알림을 띄우는 표준 Web Push(RFC 8030 / RFC 8291 / RFC 8292) 발송 서버입니다.

    GET  /api/push                    → 서비스 정보 (설정 여부 포함 · 비밀값 없음)
    GET  /api/push?action=vapid       → { ok, publicKey }  (브라우저 pushManager.subscribe 용)
    POST /api/push                    → 관리자 알림 일괄 발송
         헤더: X-Push-Secret: <PUSH_ADMIN_SECRET>   (또는 Authorization: Bearer <secret>)
         본문: { title, body, url, icon, badge, tag, data, actions, ttl,
                 subscriptions: [{ endpoint, keys: { p256dh, auth } }, ...] }
         응답: { ok, total, sent, failed, expired, expiredEndpoints[], results[] }

만료(404/410) 구독은 expiredEndpoints 로 돌려주므로 프론트/DB가 자동으로 지울 수 있습니다.

환경변수 (Vercel 서버 전용 — 소스·응답·로그에 값이 노출되지 않음)
    VAPID_PUBLIC_KEY      base64url 공개키 (브라우저 applicationServerKey)
    VAPID_PRIVATE_KEY     base64url 비밀키(32바이트 raw) 또는 PEM
    VAPID_SUBJECT         mailto:...  (기본 mailto:henry88587113@gmail.com)
    PUSH_ADMIN_SECRET     관리자 공유 시크릿 (X-Push-Secret 헤더 값)
    PUSH_SECRET_<SITE>    (선택) 사이트별 시크릿 — 있으면 함께 허용
    PUSH_ALLOWED_ORIGINS  (선택) CORS 추가 허용 오리진 (쉼표 구분, * 허용)
"""

import concurrent.futures
import hmac
import ipaddress
import json
import logging
import os
import time
from http.server import BaseHTTPRequestHandler
from urllib.parse import parse_qs, urlparse

try:  # web-push 표준의 공식 Python 포트 (pywebpush 2.5.0)
    from pywebpush import WebPushException as _WebPushException
    from pywebpush import webpush as _webpush
    _LIB_ERROR = None
except Exception as _exc:  # noqa: BLE001 — 라이브러리가 없어도 /api/tts·/api/tutor 는 살아 있게
    _webpush = None
    _WebPushException = Exception
    _LIB_ERROR = f"{type(_exc).__name__}: {_exc}"

SERVICE_NAME = "younggo-voice-api"
SERVICE_VERSION = "1.0.0"
PUSH_VERSION = "1.0.0"
DEFAULT_VAPID_SUBJECT = "mailto:henry88587113@gmail.com"

MAX_BODY_BYTES = 512_000
MAX_SUBSCRIPTIONS = 100
MAX_WORKERS = 20
SEND_TIMEOUT_S = 4.5         # 구독 1건에 기다리는 최대 시간
TOTAL_BUDGET_S = 8.0         # 한 요청 전체 예산 (Vercel Hobby 함수 한도 안쪽)
DEFAULT_TTL = 86_400         # 24시간
MAX_TTL = 2_419_200          # 28일 (RFC 8030 권장 상한)
MAX_TITLE = 200
MAX_BODY_TEXT = 1000
MAX_URL = 1000
MAX_ICON = 1000
MAX_TAG = 100
MAX_PAYLOAD_BYTES = 3800     # Web Push 본문 상한(4096B) - 암호화 오버헤드 여유

# 4대 사이트가 올라가 있는 오리진 (PUSH_ALLOWED_ORIGINS 로 추가 가능)
DEFAULT_ALLOWED_ORIGINS = (
    "https://henry88587113-tech.github.io",   # 영고 · 말문클릭 · 플레이온 · 배틀링고 이식판
    "https://battlelingo.com",
    "https://www.battlelingo.com",
)
LOCAL_ORIGIN_PREFIXES = ("http://localhost:", "http://127.0.0.1:")

logger = logging.getLogger(SERVICE_NAME)


# ───────────────────────────── 공통 도우미 ─────────────────────────────
def _error(code: str, message: str) -> dict:
    return {"ok": False, "error": {"code": code, "message": message}}


def _send_json(h, status: int, payload: dict) -> None:
    body = json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")
    h.send_response(status)
    _apply_cors(h)
    h.send_header("Content-Type", "application/json; charset=utf-8")
    h.send_header("Cache-Control", "no-store")
    h.send_header("Content-Length", str(len(body)))
    h.end_headers()
    try:
        h.wfile.write(body)
    except (BrokenPipeError, ConnectionResetError):
        pass


# ───────────────────────────── CORS ─────────────────────────────
def is_allowed_origin(origin: str) -> bool:
    if not origin or not isinstance(origin, str):
        return False
    origin = origin.strip().rstrip("/")
    extra = os.environ.get("PUSH_ALLOWED_ORIGINS", "").strip()
    if extra:
        items = [x.strip().rstrip("/") for x in extra.split(",") if x.strip()]
        if "*" in items:
            return True
        if origin in items:
            return True
    if origin in DEFAULT_ALLOWED_ORIGINS:
        return True
    if origin.startswith(LOCAL_ORIGIN_PREFIXES):
        return True
    try:
        host = (urlparse(origin).hostname or "").lower()
    except ValueError:
        return False
    return host == "battlelingo.com" or host.endswith(".battlelingo.com")


def _apply_cors(h) -> None:
    origin = (h.headers.get("Origin") or "").strip()
    if origin and is_allowed_origin(origin):
        h.send_header("Access-Control-Allow-Origin", origin)
        h.send_header("Vary", "Origin")
    h.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
    h.send_header("Access-Control-Allow-Headers", "Content-Type, Accept, X-Push-Secret, Authorization")
    h.send_header("Access-Control-Max-Age", "86400")


# ───────────────────────────── 설정 읽기 ─────────────────────────────
def _vapid_settings():
    """VAPID 설정. 없으면 None. (privateKey 는 응답에 절대 담지 않는다)"""
    public_key = os.environ.get("VAPID_PUBLIC_KEY", "").strip()
    private_key = os.environ.get("VAPID_PRIVATE_KEY", "").strip()
    subject = os.environ.get("VAPID_SUBJECT", "").strip() or DEFAULT_VAPID_SUBJECT
    if not public_key or not private_key:
        return None
    return {"publicKey": public_key, "privateKey": private_key, "subject": subject}


def _accepted_secrets() -> list:
    secrets_list = []
    master = os.environ.get("PUSH_ADMIN_SECRET", "").strip()
    if master:
        secrets_list.append(master)
    for key, value in os.environ.items():
        if key.startswith("PUSH_SECRET_") and key != "PUSH_SECRET_":
            value = (value or "").strip()
            if value and value not in secrets_list:
                secrets_list.append(value)
    return secrets_list


def _check_auth(h) -> str:
    secrets_list = _accepted_secrets()
    if not secrets_list:
        return "unconfigured"
    provided = (h.headers.get("X-Push-Secret") or "").strip()
    if not provided:
        auth = (h.headers.get("Authorization") or "").strip()
        if auth.lower().startswith("bearer "):
            provided = auth[7:].strip()
    if not provided:
        return "missing"
    if any(hmac.compare_digest(provided, s) for s in secrets_list):
        return "ok"
    return "denied"


def _load_vapid(private_key: str):
    """base64url raw(32바이트) 또는 PEM/ DER 문자열에서 Vapid 서명자를 만든다."""
    from py_vapid import Vapid  # 지연 import (라이브러리 없이도 모듈은 로드)

    key = (private_key or "").strip()
    if "BEGIN" in key:
        key = "".join(line.strip() for line in key.splitlines() if not line.strip().startswith("-----"))
    return Vapid.from_string(private_key=key)


# ───────────────────────────── 요청 검증 ─────────────────────────────
def _text(value, max_len: int, *, required: bool = False, field: str = "field"):
    if value is None:
        value = ""
    if isinstance(value, bool) or not isinstance(value, (str, int, float)):
        return None, f"{field}_invalid"
    text = str(value).strip()
    if required and not text:
        return None, f"{field}_required"
    if len(text) > max_len:
        return None, f"{field}_too_long"
    return text, None


def _is_safe_link(value: str) -> bool:
    """서비스워커가 여는 URL: 상대경로(/...) 또는 http(s) 절대주소만 허용."""
    if not value:
        return False
    if value.startswith("/") and not value.startswith("//"):
        return True
    if value.startswith("http://") or value.startswith("https://"):
        try:
            parsed = urlparse(value)
        except ValueError:
            return False
        return bool(parsed.hostname)
    return False


def build_message(payload: dict):
    """알림 본문(서비스워커가 받을 JSON 객체)을 만든다. (message, error_code) 반환."""
    message = {}

    title, err = _text(payload.get("title"), MAX_TITLE, required=True, field="title")
    if err:
        return None, err
    message["title"] = title

    body, err = _text(payload.get("body"), MAX_BODY_TEXT, field="body")
    if err:
        return None, err
    if body:
        message["body"] = body

    link = payload.get("url")
    if link in (None, ""):
        link = payload.get("link")
    if link not in (None, ""):
        url, err = _text(link, MAX_URL, field="url")
        if err:
            return None, err
        if not _is_safe_link(url):
            return None, "url_invalid"
        message["url"] = url

    for field in ("icon", "badge"):
        value = payload.get(field)
        if value not in (None, ""):
            clean, err = _text(value, MAX_ICON, field=field)
            if err:
                return None, err
            if not _is_safe_link(clean):
                return None, f"{field}_invalid"
            message[field] = clean

    tag, err = _text(payload.get("tag"), MAX_TAG, field="tag")
    if err:
        return None, err
    if tag:
        message["tag"] = tag

    for field in ("requireInteraction", "renotify", "silent"):
        if isinstance(payload.get(field), bool):
            message[field] = payload[field]

    timestamp = payload.get("timestamp")
    if isinstance(timestamp, int) and not isinstance(timestamp, bool) and timestamp > 0:
        message["timestamp"] = timestamp

    data = payload.get("data")
    if data is not None:
        if not isinstance(data, dict):
            return None, "data_invalid"
        message["data"] = data

    actions = payload.get("actions")
    if actions is not None:
        if not isinstance(actions, list) or len(actions) > 2:
            return None, "actions_invalid"
        clean_actions = []
        for item in actions:
            if not isinstance(item, dict):
                return None, "actions_invalid"
            action, err = _text(item.get("action"), 40, required=True, field="actions")
            if err:
                return None, err
            label, err = _text(item.get("title"), 60, required=True, field="actions")
            if err:
                return None, err
            entry = {"action": action, "title": label}
            icon, err = _text(item.get("icon"), MAX_ICON, field="actions")
            if err:
                return None, err
            if icon:
                entry["icon"] = icon
            clean_actions.append(entry)
        if clean_actions:
            message["actions"] = clean_actions

    return message, None


def message_to_json(message: dict):
    try:
        serialized = json.dumps(message, ensure_ascii=False, separators=(",", ":"))
    except (TypeError, ValueError):
        return None, "data_not_serializable"
    if len(serialized.encode("utf-8")) > MAX_PAYLOAD_BYTES:
        return None, "payload_too_large"
    return serialized, None


def _is_private_host(host: str) -> bool:
    host = host.lower()
    if host == "localhost" or host.endswith(".localhost") or host.endswith(".local") or host.endswith(".internal"):
        return True
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return False
    return not ip.is_global


def sanitize_subscription(item):
    """브라우저 PushSubscription.toJSON() 형태를 검증·정규화. 잘못된 항목은 None."""
    if not isinstance(item, dict):
        return None
    endpoint = item.get("endpoint")
    if not isinstance(endpoint, str):
        return None
    endpoint = endpoint.strip()
    if not endpoint or len(endpoint) > 2048 or not endpoint.startswith("https://"):
        return None
    try:
        parsed = urlparse(endpoint)
    except ValueError:
        return None
    host = (parsed.hostname or "").lower()
    if not host or _is_private_host(host):
        return None
    keys = item.get("keys")
    if not isinstance(keys, dict):
        return None
    p256dh = keys.get("p256dh")
    auth = keys.get("auth")
    if not isinstance(p256dh, str) or not isinstance(auth, str):
        return None
    p256dh = p256dh.strip()
    auth = auth.strip()
    if not p256dh or not auth or len(p256dh) > 200 or len(auth) > 100:
        return None
    return {"endpoint": endpoint, "keys": {"p256dh": p256dh, "auth": auth}}


# ───────────────────────────── 실제 발송 ─────────────────────────────
def _deliver_one(sub: dict, message_json: str, vapid, subject: str, ttl: int, timeout: float) -> dict:
    """구독 1건에 표준 Web Push(VAPID) 발송. 결과 dict 반환."""
    if _webpush is None:
        return {"ok": False, "status": None, "expired": False, "error": "push_lib_unavailable"}
    try:
        response = _webpush(
            subscription_info=sub,
            data=message_json,
            vapid_private_key=vapid,
            vapid_claims={"sub": subject},
            ttl=ttl,
            timeout=timeout,
            content_encoding="aes128gcm",
        )
        status = getattr(response, "status_code", 201)
        return {"ok": True, "status": status, "expired": False}
    except _WebPushException as exc:  # 상태코드 > 202
        status = getattr(exc, "status_code", None)
        expired = status in (404, 410)
        result = {"ok": False, "status": status, "expired": expired}
        result["error"] = f"HTTP {status}" if status else "push_error"
        return result
    except Exception as exc:  # noqa: BLE001 — 네트워크 오류·타임아웃 등
        name = type(exc).__name__
        if "Timeout" in name:
            return {"ok": False, "status": None, "expired": False, "error": "timeout"}
        return {"ok": False, "status": None, "expired": False, "error": name}


def _send_batch(subs: list, message_json: str, vapid, subject: str, ttl: int) -> list:
    """구독 목록에 병렬 발송. 입력 순서와 같은 results 리스트를 돌려준다."""
    results = [None] * len(subs)
    deadline = time.monotonic() + TOTAL_BUDGET_S
    workers = max(1, min(MAX_WORKERS, len(subs)))
    pool = concurrent.futures.ThreadPoolExecutor(max_workers=workers, thread_name_prefix="push")
    futures = {}
    try:
        for index, sub in enumerate(subs):
            if sub is None:
                results[index] = {"ok": False, "status": 400, "expired": False, "error": "invalid_subscription"}
                continue
            timeout = max(1.0, min(SEND_TIMEOUT_S, deadline - time.monotonic()))
            fut = pool.submit(_deliver_one, sub, message_json, vapid, subject, ttl, timeout)
            futures[fut] = index
        if futures:
            done, not_done = concurrent.futures.wait(
                futures.keys(), timeout=max(0.0, deadline - time.monotonic())
            )
            for fut in done:
                index = futures[fut]
                try:
                    results[index] = fut.result()
                except Exception as exc:  # noqa: BLE001
                    results[index] = {"ok": False, "status": None, "expired": False,
                                      "error": type(exc).__name__}
            for fut in not_done:
                index = futures[fut]
                results[index] = {"ok": False, "status": None, "expired": False, "error": "timeout"}
                fut.cancel()
    finally:
        pool.shutdown(wait=False, cancel_futures=True)
    for index, result in enumerate(results):
        if result is None:
            results[index] = {"ok": False, "status": None, "expired": False, "error": "timeout"}
    return results


# ───────────────────────────── HTTP 처리 ─────────────────────────────
def _info() -> dict:
    vapid_ok = _vapid_settings() is not None
    auth_ok = bool(_accepted_secrets())
    return {
        "ok": True,
        "service": SERVICE_NAME,
        "api": "web-push",
        "version": PUSH_VERSION,
        "protocol": "Web Push (VAPID · RFC 8030 / RFC 8291 / RFC 8292 · aes128gcm)",
        "engine": "pywebpush (web-push 표준 Python 포트)",
        "ready": {"vapid": vapid_ok, "auth": auth_ok, "library": _webpush is not None},
        "endpoints": {
            "vapid": "GET /api/push?action=vapid  → { ok, publicKey, subject }",
            "send": "POST /api/push  (헤더 X-Push-Secret)  { title, body, url, icon, subscriptions: [...] }",
        },
        "send_body": {
            "title": "필수 · 알림 제목 (200자)",
            "body": "선택 · 알림 본문 (1000자)",
            "url": "선택 · 알림 클릭 시 열 주소 (https://... 또는 /상대경로)",
            "icon": "선택 · 아이콘 이미지 주소",
            "badge": "선택 · 배지 이미지 주소",
            "tag": "선택 · 같은 tag 알림은 덮어쓰기",
            "data": "선택 · 서비스워커로 함께 보낼 JSON 객체",
            "actions": "선택 · 버튼 최대 2개 [{action, title, icon}]",
            "ttl": f"선택 · 초 (기본 {DEFAULT_TTL} · 최대 {MAX_TTL})",
            "subscriptions": f"필수 · PushSubscription.toJSON() 배열 (최대 {MAX_SUBSCRIPTIONS}건)",
        },
        "response": "{ ok, total, sent, failed, expired, expiredEndpoints[], results[] }",
        "limits": {
            "max_subscriptions": MAX_SUBSCRIPTIONS,
            "max_body_bytes": MAX_BODY_BYTES,
            "budget_seconds": TOTAL_BUDGET_S,
        },
        "cors_origins": list(DEFAULT_ALLOWED_ORIGINS),
    }


def handle_get(h) -> None:
    params = parse_qs(urlparse(h.path).query)
    action = (params.get("action") or [""])[0].strip().lower()
    if action in ("", "info", "status"):
        _send_json(h, 200, _info())
        return
    if action == "vapid":
        conf = _vapid_settings()
        if conf is None:
            _send_json(h, 503, _error("vapid_not_configured",
                                      "VAPID 키가 아직 설정되지 않았습니다. (Vercel 환경변수 VAPID_PUBLIC_KEY / VAPID_PRIVATE_KEY)"))
            return
        _send_json(h, 200, {
            "ok": True,
            "publicKey": conf["publicKey"],
            "subject": conf["subject"],
        })
        return
    _send_json(h, 400, _error("unknown_action", "action 은 vapid 또는 생략(정보)만 지원합니다."))


def handle_options(h) -> None:
    h.send_response(200)
    _apply_cors(h)
    h.send_header("Content-Length", "0")
    h.end_headers()


def handle_post(h) -> None:
    started = time.monotonic()
    params = parse_qs(urlparse(h.path).query)
    action = (params.get("action") or [""])[0].strip().lower()
    if action not in ("", "send"):
        _send_json(h, 400, _error("unknown_action", "POST /api/push 는 action 없이 또는 action=send 로 보내 주세요."))
        return

    auth_state = _check_auth(h)
    if auth_state == "unconfigured":
        _send_json(h, 503, _error("auth_not_configured", "서버에 PUSH_ADMIN_SECRET 이 설정되지 않았습니다."))
        return
    if auth_state != "ok":
        _send_json(h, 401, _error("unauthorized", "관리자 시크릿(X-Push-Secret)이 필요합니다."))
        return

    try:
        length = int(h.headers.get("Content-Length") or 0)
    except ValueError:
        length = 0
    if length <= 0:
        _send_json(h, 400, _error("empty_body", "JSON 본문이 필요합니다."))
        return
    if length > MAX_BODY_BYTES:
        _send_json(h, 413, _error("body_too_large", f"본문은 {MAX_BODY_BYTES}바이트 이하만 받습니다."))
        return

    try:
        payload = json.loads(h.rfile.read(length).decode("utf-8", "replace"))
        if not isinstance(payload, dict):
            raise ValueError("object required")
    except (json.JSONDecodeError, ValueError):
        _send_json(h, 400, _error("bad_json", "JSON 객체를 보내 주세요."))
        return

    conf = _vapid_settings()
    if conf is None:
        _send_json(h, 503, _error("vapid_not_configured",
                                  "VAPID 키가 아직 설정되지 않았습니다. (Vercel 환경변수 VAPID_PUBLIC_KEY / VAPID_PRIVATE_KEY)"))
        return
    if _webpush is None:
        _send_json(h, 503, _error("push_lib_unavailable",
                                  f"발송 라이브러리를 쓸 수 없습니다. ({_LIB_ERROR})"))
        return

    message, error_code = build_message(payload)
    if error_code:
        _send_json(h, 400, _error(error_code, f"알림 본문이 올바르지 않습니다: {error_code}"))
        return
    message_json, error_code = message_to_json(message)
    if error_code:
        _send_json(h, 400, _error(error_code, f"알림 본문이 올바르지 않습니다: {error_code}"))
        return

    subs_raw = payload.get("subscriptions")
    if subs_raw is None and isinstance(payload.get("subscription"), dict):
        subs_raw = [payload["subscription"]]
    if not isinstance(subs_raw, list) or not subs_raw:
        _send_json(h, 400, _error("subscriptions_required",
                                  "subscriptions 배열이 필요합니다. (브라우저 PushSubscription.toJSON() 목록)"))
        return
    if len(subs_raw) > MAX_SUBSCRIPTIONS:
        _send_json(h, 400, _error("too_many_subscriptions",
                                  f"한 번에 최대 {MAX_SUBSCRIPTIONS}건까지 보낼 수 있습니다. (요청: {len(subs_raw)}건)"))
        return

    subs = [sanitize_subscription(item) for item in subs_raw]
    if not any(subs):
        _send_json(h, 400, _error("no_valid_subscriptions",
                                  "유효한 구독이 없습니다. endpoint(https)와 keys.p256dh · keys.auth 를 확인해 주세요."))
        return

    try:
        vapid = _load_vapid(conf["privateKey"])
    except Exception as exc:  # noqa: BLE001
        logger.exception("push: invalid VAPID private key")
        _send_json(h, 503, _error("vapid_invalid", f"VAPID 비밀키 형식이 올바르지 않습니다. ({type(exc).__name__})"))
        return

    ttl = DEFAULT_TTL
    ttl_raw = payload.get("ttl")
    if isinstance(ttl_raw, (int, float)) and not isinstance(ttl_raw, bool):
        ttl = max(0, min(int(ttl_raw), MAX_TTL))

    results = _send_batch(subs, message_json, vapid, conf["subject"], ttl)

    sent = sum(1 for r in results if r.get("ok"))
    expired_endpoints = [
        subs[i]["endpoint"]
        for i, r in enumerate(results)
        if r.get("expired") and subs[i] is not None
    ]
    failed = len(results) - sent
    out_results = []
    for index, result in enumerate(results):
        entry = {"index": index, "ok": bool(result.get("ok")), "status": result.get("status")}
        if result.get("expired"):
            entry["expired"] = True
        if not result.get("ok") and result.get("error"):
            entry["error"] = result["error"]
        out_results.append(entry)

    logger.info("push sent=%s failed=%s expired=%s total=%s", sent, failed, len(expired_endpoints), len(results))
    _send_json(h, 200, {
        "ok": True,
        "total": len(results),
        "sent": sent,
        "failed": failed,
        "expired": len(expired_endpoints),
        "expiredEndpoints": expired_endpoints,
        "results": out_results,
        "latency_ms": int((time.monotonic() - started) * 1000),
    })


class handler(BaseHTTPRequestHandler):
    """Vercel 엔트리포인트(api.app:handler)가 경로로 넘겨주는 Push 핸들러."""

    protocol_version = "HTTP/1.1"

    def do_OPTIONS(self) -> None:  # noqa: N802
        return handle_options(self)

    def do_GET(self) -> None:  # noqa: N802
        try:
            return handle_get(self)
        except Exception:  # noqa: BLE001
            logger.exception("push GET failed")
            try:
                return _send_json(self, 500, _error("internal_error", "푸시 서버 오류가 났습니다."))
            except Exception:  # noqa: BLE001
                pass

    def do_POST(self) -> None:  # noqa: N802
        try:
            return handle_post(self)
        except Exception:  # noqa: BLE001
            logger.exception("push POST failed")
            try:
                return _send_json(self, 500, _error("internal_error", "푸시 서버 오류가 났습니다."))
            except Exception:  # noqa: BLE001
                pass
