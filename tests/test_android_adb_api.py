import unittest
from types import SimpleNamespace
from unittest.mock import patch

from fastapi import HTTPException
from pydantic import ValidationError

import server


def loopback_request():
    return SimpleNamespace(client=SimpleNamespace(host="127.0.0.1"), headers={})


def remote_request():
    return SimpleNamespace(client=SimpleNamespace(host="192.168.1.20"), headers={})


class AndroidAdbApiTests(unittest.TestCase):
    def test_pair_request_validates_ports_and_pairing_code_length(self):
        payload = server.AndroidAdbPairRequest(
            host="192.168.1.20",
            pairing_port=37123,
            pairing_code="123456",
            connect_port=37124,
        )
        self.assertEqual(payload.host, "192.168.1.20")
        with self.assertRaises(ValidationError):
            server.AndroidAdbPairRequest(
                host="192.168.1.20",
                pairing_port=0,
                pairing_code="123456",
                connect_port=37124,
            )
        invalid_code = server.AndroidAdbPairRequest(
            host="192.168.1.20",
            pairing_port=37123,
            pairing_code="12345",
            connect_port=37124,
        )
        with self.assertRaises(HTTPException) as caught:
            server.browser_android_adb_connect(invalid_code, loopback_request())
        self.assertEqual(caught.exception.status_code, 422)
        self.assertNotIn("12345", str(caught.exception.detail))

    def test_browser_controls_accept_matching_origin_and_reject_cross_origin(self):
        same_origin = SimpleNamespace(
            client=SimpleNamespace(host="127.0.0.1"),
            headers={
                "origin": "http://127.0.0.1:8000",
                "host": "127.0.0.1:8000",
                "sec-fetch-site": "same-origin",
            },
        )
        server.require_loopback_browser_client(same_origin)

        cross_origin = SimpleNamespace(
            client=SimpleNamespace(host="127.0.0.1"),
            headers={
                "origin": "https://attacker.example",
                "host": "127.0.0.1:8000",
                "sec-fetch-site": "cross-site",
            },
        )
        with self.assertRaises(HTTPException) as caught:
            server.require_loopback_browser_client(cross_origin)
        self.assertEqual(caught.exception.status_code, 403)

    def test_browser_controls_reject_same_site_but_not_same_origin_requests(self):
        request = SimpleNamespace(
            client=SimpleNamespace(host="127.0.0.1"),
            headers={
                "origin": "http://localhost:8000",
                "host": "127.0.0.1:8000",
                "sec-fetch-site": "same-site",
            },
        )
        with self.assertRaises(HTTPException) as caught:
            server.require_loopback_browser_client(request)
        self.assertEqual(caught.exception.status_code, 403)

    def test_adb_status_route_is_localhost_only(self):
        with patch("server.android_adb_status", return_value={"adb_available": False}) as status:
            self.assertFalse(server.browser_android_adb_status(loopback_request())["adb_available"])
            status.assert_called_once()
        with self.assertRaises(HTTPException) as caught:
            server.browser_android_adb_status(remote_request())
        self.assertEqual(caught.exception.status_code, 403)

    def test_connect_route_pairs_and_returns_interactive_capability(self):
        payload = server.AndroidAdbPairRequest(
            host="192.168.1.20",
            pairing_port=37123,
            pairing_code="123456",
            connect_port=37124,
        )
        with patch("server.pair_and_connect_android_chrome", return_value={"connected": True}) as pair, patch(
            "server.interactive_browser_status", return_value={"available": True}
        ):
            result = server.browser_android_adb_connect(payload, loopback_request())
        self.assertTrue(result["connected"])
        self.assertTrue(result["interactive_engine"]["available"])
        pair.assert_called_once_with("192.168.1.20", 37123, "123456", 37124)

    def test_connect_route_rejects_remote_clients(self):
        payload = server.AndroidAdbPairRequest(
            host="192.168.1.20",
            pairing_port=37123,
            pairing_code="123456",
            connect_port=37124,
        )
        with patch("server.pair_and_connect_android_chrome") as pair:
            with self.assertRaises(HTTPException) as caught:
                server.browser_android_adb_connect(payload, remote_request())
        self.assertEqual(caught.exception.status_code, 403)
        pair.assert_not_called()

    def test_disconnect_closes_browser_before_removing_adb_forward(self):
        with patch("server.run_browser_coroutine") as close, patch(
            "server.stop_browser_loop"
        ) as stop, patch(
            "server.disconnect_android_chrome", return_value={"disconnected": True}
        ) as disconnect:
            result = server.browser_android_adb_disconnect(loopback_request())
        self.assertTrue(result["disconnected"])
        close.assert_called_once()
        stop.assert_called_once()
        disconnect.assert_called_once()

    def test_disconnect_route_rejects_remote_clients(self):
        with patch("server.disconnect_android_chrome") as disconnect:
            with self.assertRaises(HTTPException) as caught:
                server.browser_android_adb_disconnect(remote_request())
        self.assertEqual(caught.exception.status_code, 403)
        disconnect.assert_not_called()


if __name__ == "__main__":
    unittest.main()
