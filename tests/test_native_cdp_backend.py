import json
import unittest
from collections import deque
from threading import RLock
from unittest.mock import patch

from fastapi import HTTPException

import native_cdp_backend as native


class FakeCDPSocket:
    def __init__(self):
        self.incoming = deque()
        self.sent = []
        self.closed = False
        self.timeout = None

    def settimeout(self, value):
        self.timeout = value

    def send(self, raw):
        message = json.loads(raw)
        self.sent.append(message)
        method = message["method"]
        if method == "Target.createTarget":
            result = {"targetId": "target-1"}
        elif method == "Target.attachToTarget":
            result = {"sessionId": "session-1"}
        elif method == "Runtime.evaluate":
            expression = message["params"]["expression"]
            if expression == "document.readyState":
                value = "complete"
            else:
                value = {
                    "title": "Example",
                    "text": "Example page",
                    "url": "https://example.com/",
                    "links": [{"text": "About", "url": "https://example.com/about"}],
                    "fields": [],
                }
            result = {"result": {"type": "object", "value": value}}
        else:
            result = {}
        self.incoming.append(json.dumps({"id": message["id"], "result": result}))

    def recv(self):
        if not self.incoming:
            raise TimeoutError("no CDP message")
        return self.incoming.popleft()

    def close(self):
        self.closed = True


class NativeCDPBackendTests(unittest.TestCase):
    def tearDown(self):
        native.shutdown_interactive_browser()

    def test_native_status_requires_optional_websocket_client_and_local_endpoint(self):
        with patch.dict(
            "os.environ",
            {"SLN_BROWSER_CDP_ENDPOINT": "http://127.0.0.1:9222", "SLN_BROWSER_CDP_ENGINE": "native"},
            clear=True,
        ), patch.object(native, "websocket", None):
            status = native.native_cdp_status()
        self.assertFalse(status["available"])
        self.assertIn("websocket-client", status["reason"])

    def test_browser_websocket_endpoint_must_be_loopback_and_same_port(self):
        with self.assertRaises(HTTPException):
            native._validate_browser_websocket(
                "ws://example.com:9222/devtools/browser/secret",
                "http://127.0.0.1:9222",
            )
        with self.assertRaises(HTTPException):
            native._validate_browser_websocket(
                "ws://127.0.0.1:9223/devtools/browser/secret",
                "http://127.0.0.1:9222",
            )
        self.assertEqual(
            native._validate_browser_websocket(
                "ws://127.0.0.1:9222/devtools/browser/id",
                "http://127.0.0.1:9222",
            ),
            "ws://127.0.0.1:9222/devtools/browser/id",
        )

    def test_create_session_uses_cdp_target_and_returns_source_snapshot(self):
        socket = FakeCDPSocket()
        connection = native.CDPConnection(socket)
        with patch.object(native, "native_cdp_status", return_value={"available": True, "capabilities": ["javascript"]}), patch.object(
            native, "validate_public_url", return_value="https://example.com/"
        ), patch.object(native, "_connect", return_value=connection):
            result = native.create_interactive_session("https://example.com")
        self.assertEqual(result["title"], "Example")
        self.assertEqual(result["engine"], "playwright_cdp")
        self.assertEqual(result["links"][0]["url"], "https://example.com/about")
        methods = [item["method"] for item in socket.sent]
        self.assertIn("Target.createTarget", methods)
        self.assertIn("Target.attachToTarget", methods)
        self.assertIn("Fetch.enable", methods)
        self.assertIn("Page.navigate", methods)
        self.assertTrue(native.close_interactive_session(result["session_id"]))
        self.assertTrue(socket.closed)

    def test_cdp_request_paused_blocks_private_url_and_continues_public_url(self):
        class EventSocket:
            def __init__(self, request_url):
                self.queue = deque()
                self.sent = []
                self.request_url = request_url

            def settimeout(self, value):
                pass

            def send(self, raw):
                message = json.loads(raw)
                self.sent.append(message)
                if message["method"] == "Page.navigate":
                    self.queue.append(json.dumps({
                        "method": "Fetch.requestPaused",
                        "sessionId": "page-session",
                        "params": {
                            "requestId": "request-1",
                            "request": {"url": self.request_url},
                        },
                    }))
                self.queue.append(json.dumps({"id": message["id"], "result": {}}))

            def recv(self):
                return self.queue.popleft()

            def close(self):
                pass

        blocked_socket = EventSocket("http://127.0.0.1/private")
        blocked = native.CDPConnection(blocked_socket)
        with patch.object(native, "validate_public_url", side_effect=HTTPException(400, "private")):
            blocked.send("Page.navigate", {"url": "https://example.com"}, session_id="page-session")
        self.assertIn("Fetch.failRequest", [item["method"] for item in blocked_socket.sent])

        public_socket = EventSocket("https://example.org/resource")
        allowed = native.CDPConnection(public_socket)
        with patch.object(native, "validate_public_url", return_value="https://example.org/resource"):
            allowed.send("Page.navigate", {"url": "https://example.com"}, session_id="page-session")
        self.assertIn("Fetch.continueRequest", [item["method"] for item in public_socket.sent])

    def test_sensitive_fields_are_blocked_even_when_confirmed(self):
        class FakeSession:
            id = "session-123"
            lock = RLock()
            last_used = 0

        with patch.object(native, "_get_session", return_value=FakeSession()), patch.object(
            native, "_metadata", return_value={"tag": "input", "type": "password"}
        ):
            with self.assertRaises(HTTPException) as caught:
                native.fill_interactive("session-123", "input", "secret", confirmed=True)
        self.assertEqual(caught.exception.status_code, 403)

    def test_mutating_click_requires_explicit_confirmation(self):
        class FakeSession:
            id = "session-123"
            lock = RLock()
            last_used = 0

        metadata = {"tag": "button", "type": "submit", "in_form": True, "visible": True, "disabled": False}
        with patch.object(native, "_get_session", return_value=FakeSession()), patch.object(
            native, "_metadata", return_value=metadata
        ):
            with self.assertRaises(HTTPException) as caught:
                native.click_interactive("session-123", selector="button")
        self.assertEqual(caught.exception.status_code, 409)


if __name__ == "__main__":
    unittest.main()
