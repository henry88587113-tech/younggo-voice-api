"""api/push.py 단위·HTTP 테스트 — 실제 Push 서비스로 보내지 않고 발송 함수를 모의한다.

    python3 -m unittest discover -s tests -v
"""

import base64
import json
import os
import sys
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from api import app, push  # noqa: E402


def b64u(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def make_vapid():
    from py_vapid import Vapid
    from cryptography.hazmat.primitives import serialization

    vapid = Vapid()
    vapid.generate_keys()
    private_key = vapid.private_key.private_numbers().private_value.to_bytes(32, "big")
    public_key = vapid.public_key.public_bytes(
        serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint
    )
    return b64u(private_key), b64u(public_key)


def fake_subscription(tag: str = "a"):
    p256dh = b64u(b"\x04" + bytes(range(1, 65)))
    auth = b64u(b"0123456789abcdef")
    return {
        "endpoint": f"https://fcm.googleapis.com/fcm/send/{tag}",
        "keys": {"p256dh": p256dh, "auth": auth},
    }


class PushTestBase(unittest.TestCase):
    """환경변수(VAPID·시크릿)를 테스트용으로 세우고 로컬 HTTP 서버(app.handler)를 띄운다."""

    @classmethod
    def setUpClass(cls):
        cls.private_key, cls.public_key = make_vapid()
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), app.handler)
        cls.port = cls.server.server_address[1]
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def setUp(self):
        self.env = mock.patch.dict(os.environ, {
            "VAPID_PUBLIC_KEY": self.public_key,
            "VAPID_PRIVATE_KEY": self.private_key,
            "VAPID_SUBJECT": "mailto:test@example.com",
            "PUSH_ADMIN_SECRET": "test-admin-secret",
            "PUSH_ALLOWED_ORIGINS": "",
        }, clear=False)
        self.env.start()
        self.addCleanup(self.env.stop)
        for key in list(os.environ):
            if key.startswith("PUSH_SECRET_"):
                self.addCleanup(os.environ.__setitem__, key, os.environ.pop(key))

    # ---------- HTTP 도우미 ----------
    def request(self, method, path, body=None, headers=None):
        url = f"http://127.0.0.1:{self.port}{path}"
        data = None
        if body is not None:
            data = body if isinstance(body, bytes) else json.dumps(body).encode("utf-8")
        req = urllib.request.Request(url, data=data, method=method, headers=headers or {})
        if data is not None and "Content-Type" not in req.headers:
            req.add_header("Content-Type", "application/json")
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                raw = resp.read()
                parsed = json.loads(raw.decode("utf-8")) if raw else None
                return resp.status, parsed, dict(resp.headers)
        except urllib.error.HTTPError as exc:
            raw = exc.read()
            parsed = json.loads(raw.decode("utf-8")) if raw else None
            return exc.code, parsed, dict(exc.headers)

    def send(self, payload, secret="test-admin-secret", headers=None):
        h = {"Content-Type": "application/json"}
        if secret is not None:
            h["X-Push-Secret"] = secret
        if headers:
            h.update(headers)
        return self.request("POST", "/api/push", payload, h)


class VapidEndpointTests(PushTestBase):
    def test_vapid_returns_public_key(self):
        status, data, _ = self.request("GET", "/api/push?action=vapid")
        self.assertEqual(status, 200)
        self.assertTrue(data["ok"])
        self.assertEqual(data["publicKey"], self.public_key)
        self.assertEqual(data["subject"], "mailto:test@example.com")

    def test_vapid_never_returns_private_key(self):
        status, data, _ = self.request("GET", "/api/push?action=vapid")
        self.assertEqual(status, 200)
        self.assertNotIn(self.private_key, json.dumps(data))
        self.assertNotIn("privateKey", data)

    def test_vapid_503_when_keys_missing(self):
        with mock.patch.dict(os.environ, {"VAPID_PUBLIC_KEY": "", "VAPID_PRIVATE_KEY": ""}):
            status, data, _ = self.request("GET", "/api/push?action=vapid")
        self.assertEqual(status, 503)
        self.assertEqual(data["error"]["code"], "vapid_not_configured")

    def test_info_endpoint(self):
        status, data, _ = self.request("GET", "/api/push")
        self.assertEqual(status, 200)
        self.assertTrue(data["ok"])
        self.assertEqual(data["api"], "web-push")
        self.assertEqual(data["ready"], {"vapid": True, "auth": True, "library": True})
        self.assertNotIn(self.private_key, json.dumps(data))

    def test_unknown_action_400(self):
        status, data, _ = self.request("GET", "/api/push?action=nope")
        self.assertEqual(status, 400)
        self.assertEqual(data["error"]["code"], "unknown_action")

    def test_existing_endpoints_still_routed(self):
        # 디스패처 회귀 확인 — /api/tts 정보와 /api/tutor 정보는 그대로 200
        status, data, _ = self.request("GET", "/api/tts")
        self.assertEqual(status, 200)
        self.assertEqual(data["endpoint"], "/api/tts")
        status, data, _ = self.request("GET", "/api/tutor")
        self.assertEqual(status, 200)
        self.assertEqual(data["endpoint"], "/api/tutor")


class AuthTests(PushTestBase):
    def test_missing_secret_401(self):
        status, data, _ = self.send({"title": "t", "subscriptions": [fake_subscription()]}, secret=None)
        self.assertEqual(status, 401)
        self.assertEqual(data["error"]["code"], "unauthorized")

    def test_wrong_secret_401(self):
        status, data, _ = self.send({"title": "t", "subscriptions": [fake_subscription()]}, secret="wrong")
        self.assertEqual(status, 401)
        self.assertEqual(data["error"]["code"], "unauthorized")

    def test_auth_not_configured_503(self):
        with mock.patch.dict(os.environ, {"PUSH_ADMIN_SECRET": ""}):
            status, data, _ = self.send({"title": "t", "subscriptions": [fake_subscription()]}, secret="x")
        self.assertEqual(status, 503)
        self.assertEqual(data["error"]["code"], "auth_not_configured")

    def test_bearer_token_also_accepted(self):
        with mock.patch.object(push, "_deliver_one", return_value={"ok": True, "status": 201, "expired": False}):
            status, data, _ = self.send(
                {"title": "t", "subscriptions": [fake_subscription()]},
                secret=None, headers={"Authorization": "Bearer test-admin-secret"},
            )
        self.assertEqual(status, 200)
        self.assertEqual(data["sent"], 1)

    def test_site_specific_secret_accepted(self):
        with mock.patch.dict(os.environ, {"PUSH_SECRET_YOUNGGO": "younggo-secret"}), \
                mock.patch.object(push, "_deliver_one", return_value={"ok": True, "status": 201, "expired": False}):
            status, data, _ = self.send({"title": "t", "subscriptions": [fake_subscription()]}, secret="younggo-secret")
        self.assertEqual(status, 200)
        self.assertEqual(data["sent"], 1)


class SendTests(PushTestBase):
    def test_send_counts_and_expired_endpoints(self):
        subs = [fake_subscription("ok"), fake_subscription("gone"), fake_subscription("bad"), fake_subscription("err")]

        def fake_deliver(sub, message_json, vapid, subject, ttl, timeout):
            endpoint = sub["endpoint"]
            if endpoint.endswith("/ok"):
                return {"ok": True, "status": 201, "expired": False}
            if endpoint.endswith("/gone"):
                return {"ok": False, "status": 410, "expired": True, "error": "HTTP 410"}
            if endpoint.endswith("/bad"):
                return {"ok": False, "status": 404, "expired": True, "error": "HTTP 404"}
            return {"ok": False, "status": 500, "expired": False, "error": "HTTP 500"}

        with mock.patch.object(push, "_deliver_one", side_effect=fake_deliver) as mocked:
            status, data, _ = self.send({"title": "안녕!", "body": "본문", "url": "/study",
                                         "icon": "https://henry88587113-tech.github.io/icon.png",
                                         "subscriptions": subs})

        self.assertEqual(status, 200)
        self.assertTrue(data["ok"])
        self.assertEqual(data["total"], 4)
        self.assertEqual(data["sent"], 1)
        self.assertEqual(data["failed"], 3)
        self.assertEqual(data["expired"], 2)
        self.assertEqual(data["expiredEndpoints"], [subs[1]["endpoint"], subs[2]["endpoint"]])
        self.assertEqual([r["index"] for r in data["results"]], [0, 1, 2, 3])
        self.assertTrue(data["results"][0]["ok"])
        self.assertTrue(data["results"][1]["expired"])
        self.assertFalse(data["results"][3].get("expired", False))
        self.assertEqual(mocked.call_count, 4)

        # 서비스워커로 나가는 본문 확인
        sent_json = mocked.call_args_list[0][0][1]
        sent_message = json.loads(sent_json)
        self.assertEqual(sent_message["title"], "안녕!")
        self.assertEqual(sent_message["body"], "본문")
        self.assertEqual(sent_message["url"], "/study")
        self.assertEqual(sent_message["icon"], "https://henry88587113-tech.github.io/icon.png")

        # 응답에 구독 키·엔드포인트 원문이 results 로 새지 않는다
        self.assertNotIn(subs[0]["keys"]["p256dh"], json.dumps(data))

    def test_single_subscription_object_supported(self):
        with mock.patch.object(push, "_deliver_one", return_value={"ok": True, "status": 201, "expired": False}):
            status, data, _ = self.send({"title": "t", "subscription": fake_subscription()})
        self.assertEqual(status, 200)
        self.assertEqual(data["sent"], 1)

    def test_invalid_subscription_counted_failed(self):
        good = fake_subscription("good")
        bad = {"endpoint": "http://insecure.example/x", "keys": {"p256dh": "a", "auth": "b"}}
        with mock.patch.object(push, "_deliver_one", return_value={"ok": True, "status": 201, "expired": False}) as mocked:
            status, data, _ = self.send({"title": "t", "subscriptions": [good, bad]})
        self.assertEqual(status, 200)
        self.assertEqual(data["sent"], 1)
        self.assertEqual(data["failed"], 1)
        self.assertEqual(data["results"][1]["error"], "invalid_subscription")
        self.assertEqual(mocked.call_count, 1)

    def test_all_invalid_subscriptions_400(self):
        status, data, _ = self.send({"title": "t", "subscriptions": [{"endpoint": "ftp://x", "keys": {}}]})
        self.assertEqual(status, 400)
        self.assertEqual(data["error"]["code"], "no_valid_subscriptions")

    def test_private_endpoint_blocked(self):
        for endpoint in ("https://localhost/x", "https://127.0.0.1/x", "https://192.168.0.5/x", "http://fcm.googleapis.com/x"):
            sub = {"endpoint": endpoint, "keys": {"p256dh": "x", "auth": "y"}}
            self.assertIsNone(push.sanitize_subscription(sub), endpoint)

    def test_missing_title_400(self):
        status, data, _ = self.send({"subscriptions": [fake_subscription()]})
        self.assertEqual(status, 400)
        self.assertEqual(data["error"]["code"], "title_required")

    def test_title_too_long_400(self):
        status, data, _ = self.send({"title": "x" * (push.MAX_TITLE + 1), "subscriptions": [fake_subscription()]})
        self.assertEqual(status, 400)
        self.assertEqual(data["error"]["code"], "title_too_long")

    def test_bad_url_scheme_400(self):
        status, data, _ = self.send({"title": "t", "url": "javascript:alert(1)",
                                     "subscriptions": [fake_subscription()]})
        self.assertEqual(status, 400)
        self.assertEqual(data["error"]["code"], "url_invalid")

    def test_subscriptions_required_400(self):
        status, data, _ = self.send({"title": "t", "subscriptions": []})
        self.assertEqual(status, 400)
        self.assertEqual(data["error"]["code"], "subscriptions_required")

    def test_too_many_subscriptions_400(self):
        subs = [fake_subscription(str(i)) for i in range(push.MAX_SUBSCRIPTIONS + 1)]
        status, data, _ = self.send({"title": "t", "subscriptions": subs})
        self.assertEqual(status, 400)
        self.assertEqual(data["error"]["code"], "too_many_subscriptions")

    def test_bad_json_400(self):
        status, data, _ = self.request("POST", "/api/push", b"not-json", {"X-Push-Secret": "test-admin-secret"})
        self.assertEqual(status, 400)
        self.assertEqual(data["error"]["code"], "bad_json")

    def test_empty_body_400(self):
        status, data, _ = self.request("POST", "/api/push", None, {"X-Push-Secret": "test-admin-secret"})
        self.assertEqual(status, 400)
        self.assertEqual(data["error"]["code"], "empty_body")

    def test_payload_too_large_400(self):
        status, data, _ = self.send({"title": "t", "body": "x" * 5000,
                                     "subscriptions": [fake_subscription()]})
        self.assertEqual(status, 400)
        # body 1000자 제한에 먼저 걸린다
        self.assertEqual(data["error"]["code"], "body_too_long")

    def test_payload_too_large_by_data(self):
        status, data, _ = self.send({"title": "t", "data": {"blob": "y" * 3900},
                                     "subscriptions": [fake_subscription()]})
        self.assertEqual(status, 400)
        self.assertEqual(data["error"]["code"], "payload_too_large")

    def test_unknown_post_action_400(self):
        status, data, _ = self.request("POST", "/api/push?action=vapid", {"title": "t"},
                                       {"X-Push-Secret": "test-admin-secret"})
        self.assertEqual(status, 400)
        self.assertEqual(data["error"]["code"], "unknown_action")

    def test_vapid_not_configured_503(self):
        with mock.patch.dict(os.environ, {"VAPID_PRIVATE_KEY": ""}):
            status, data, _ = self.send({"title": "t", "subscriptions": [fake_subscription()]})
        self.assertEqual(status, 503)
        self.assertEqual(data["error"]["code"], "vapid_not_configured")


class DeliverTests(unittest.TestCase):
    def test_deliver_success(self):
        class Resp:
            status_code = 201

        vapid = mock.Mock()
        with mock.patch.object(push, "_webpush", return_value=Resp()) as wp:
            result = push._deliver_one(fake_subscription(), '{"title":"t"}', vapid, "mailto:a@b.c", 60, 3.0)
        self.assertTrue(result["ok"])
        self.assertEqual(result["status"], 201)
        self.assertFalse(result["expired"])
        kwargs = wp.call_args.kwargs
        self.assertEqual(kwargs["ttl"], 60)
        self.assertEqual(kwargs["timeout"], 3.0)
        self.assertEqual(kwargs["vapid_claims"], {"sub": "mailto:a@b.c"})
        self.assertEqual(kwargs["content_encoding"], "aes128gcm")

    def _exception_with_status(self, status):
        class FakeResponse:
            status_code = status
            text = "error"

        return push._WebPushException(f"Push failed: {status}", response=FakeResponse())

    def test_deliver_410_is_expired(self):
        with mock.patch.object(push, "_webpush", side_effect=self._exception_with_status(410)):
            result = push._deliver_one(fake_subscription(), "{}", mock.Mock(), "mailto:a@b.c", 60, 3.0)
        self.assertFalse(result["ok"])
        self.assertTrue(result["expired"])
        self.assertEqual(result["status"], 410)

    def test_deliver_404_is_expired(self):
        with mock.patch.object(push, "_webpush", side_effect=self._exception_with_status(404)):
            result = push._deliver_one(fake_subscription(), "{}", mock.Mock(), "mailto:a@b.c", 60, 3.0)
        self.assertTrue(result["expired"])

    def test_deliver_500_not_expired(self):
        with mock.patch.object(push, "_webpush", side_effect=self._exception_with_status(500)):
            result = push._deliver_one(fake_subscription(), "{}", mock.Mock(), "mailto:a@b.c", 60, 3.0)
        self.assertFalse(result["ok"])
        self.assertFalse(result["expired"])
        self.assertEqual(result["error"], "HTTP 500")

    def test_deliver_timeout(self):
        class ReadTimeout(Exception):
            pass

        with mock.patch.object(push, "_webpush", side_effect=ReadTimeout("timed out")):
            result = push._deliver_one(fake_subscription(), "{}", mock.Mock(), "mailto:a@b.c", 60, 3.0)
        self.assertEqual(result["error"], "timeout")
        self.assertFalse(result["expired"])

    def test_load_vapid_signs_real_jwt(self):
        private_key, public_key = make_vapid()
        vapid = push._load_vapid(private_key)
        headers = vapid.sign({"sub": "mailto:a@b.c", "aud": "https://fcm.googleapis.com",
                              "exp": 9999999999})
        auth = headers["Authorization"]
        self.assertTrue(auth.startswith("vapid t="), auth[:20])
        self.assertIn("k=" + public_key, auth)


class HelperTests(unittest.TestCase):
    def test_allowed_origins(self):
        self.assertTrue(push.is_allowed_origin("https://henry88587113-tech.github.io"))
        self.assertTrue(push.is_allowed_origin("https://battlelingo.com"))
        self.assertTrue(push.is_allowed_origin("https://www.battlelingo.com"))
        self.assertTrue(push.is_allowed_origin("http://localhost:8000"))
        self.assertFalse(push.is_allowed_origin("https://evil.example.com"))
        self.assertFalse(push.is_allowed_origin(""))

    def test_allowed_origins_env_override(self):
        with mock.patch.dict(os.environ, {"PUSH_ALLOWED_ORIGINS": "https://a.example, https://b.example"}):
            self.assertTrue(push.is_allowed_origin("https://a.example"))
            self.assertTrue(push.is_allowed_origin("https://b.example"))
            self.assertFalse(push.is_allowed_origin("https://c.example"))
        with mock.patch.dict(os.environ, {"PUSH_ALLOWED_ORIGINS": "*"}):
            self.assertTrue(push.is_allowed_origin("https://c.example"))

    def test_build_message_actions_and_alias(self):
        message, err = push.build_message({
            "title": " 새 알림 ",
            "link": "https://battlelingo.com/1219",
            "actions": [{"action": "open", "title": "열기"}],
            "renotify": True,
            "timestamp": 1700000000000,
        })
        self.assertIsNone(err)
        self.assertEqual(message["title"], "새 알림")
        self.assertEqual(message["url"], "https://battlelingo.com/1219")
        self.assertEqual(message["actions"], [{"action": "open", "title": "열기"}])
        self.assertTrue(message["renotify"])

    def test_build_message_rejects_bad_data_type(self):
        _, err = push.build_message({"title": "t", "data": ["not", "dict"]})
        self.assertEqual(err, "data_invalid")


class CorsTests(PushTestBase):
    def test_preflight_allowed_origin(self):
        status, _, headers = self.request("OPTIONS", "/api/push", headers={
            "Origin": "https://henry88587113-tech.github.io",
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "content-type,x-push-secret",
        })
        self.assertEqual(status, 200)
        self.assertEqual(headers.get("Access-Control-Allow-Origin"), "https://henry88587113-tech.github.io")
        self.assertIn("X-Push-Secret", headers.get("Access-Control-Allow-Headers", ""))
        self.assertIn("POST", headers.get("Access-Control-Allow-Methods", ""))

    def test_preflight_disallowed_origin_gets_no_acao(self):
        status, _, headers = self.request("OPTIONS", "/api/push", headers={
            "Origin": "https://evil.example.com",
            "Access-Control-Request-Method": "POST",
        })
        self.assertEqual(status, 200)
        self.assertNotIn("Access-Control-Allow-Origin", headers)

    def test_get_vapid_echoes_allowed_origin(self):
        status, _, headers = self.request("GET", "/api/push?action=vapid", headers={
            "Origin": "https://battlelingo.com",
        })
        self.assertEqual(status, 200)
        self.assertEqual(headers.get("Access-Control-Allow-Origin"), "https://battlelingo.com")
        self.assertEqual(headers.get("Vary"), "Origin")


if __name__ == "__main__":
    unittest.main()
