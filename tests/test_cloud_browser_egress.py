"""Cloud-mode SSRF and egress allowlist regression tests."""

import os
import unittest
from unittest.mock import patch

from fastapi import HTTPException

from browser_engine import validate_public_url


def _public_dns(host, port, type=None):
    return [
        (2, 1, 6, "", ("93.184.216.34", port or 443)),
    ]


def _mixed_dns(host, port, type=None):
    return [
        (2, 1, 6, "", ("93.184.216.34", port or 443)),
        (2, 1, 6, "", ("169.254.169.254", port or 443)),
    ]


class CloudBrowserEgressTests(unittest.TestCase):
    def test_cloud_mode_allows_an_exact_approved_host(self):
        with patch.dict(os.environ, {
            "SLN_CLOUD_MODE": "1",
            "SLN_BROWSER_ALLOWED_HOSTS": "rocketinternet.ispdigital.cloud,github.com",
        }), patch("browser_engine.socket.getaddrinfo", side_effect=_public_dns):
            self.assertEqual(
                validate_public_url("https://rocketinternet.ispdigital.cloud/MACResellerClient/Index"),
                "https://rocketinternet.ispdigital.cloud/MACResellerClient/Index",
            )

    def test_cloud_mode_rejects_unlisted_host_before_dns_lookup(self):
        with patch.dict(os.environ, {
            "SLN_CLOUD_MODE": "true",
            "SLN_BROWSER_ALLOWED_HOSTS": "github.com",
        }), patch("browser_engine.socket.getaddrinfo") as dns:
            with self.assertRaises(HTTPException) as caught:
                validate_public_url("https://attacker.example/")
        self.assertEqual(caught.exception.status_code, 403)
        dns.assert_not_called()

    def test_cloud_mode_rejects_nonstandard_ports(self):
        with patch.dict(os.environ, {
            "SLN_CLOUD_MODE": "1",
            "SLN_BROWSER_ALLOWED_HOSTS": "github.com",
        }), patch("browser_engine.socket.getaddrinfo", side_effect=_public_dns):
            with self.assertRaises(HTTPException) as caught:
                validate_public_url("https://github.com:8443/")
        self.assertEqual(caught.exception.status_code, 403)

    def test_cloud_mode_rejects_private_or_mixed_dns_answers(self):
        with patch.dict(os.environ, {
            "SLN_CLOUD_MODE": "1",
            "SLN_BROWSER_ALLOWED_HOSTS": "github.com",
        }), patch("browser_engine.socket.getaddrinfo", side_effect=_mixed_dns):
            with self.assertRaises(HTTPException) as caught:
                validate_public_url("https://github.com/")
        self.assertEqual(caught.exception.status_code, 400)

    def test_cloud_mode_rejects_ip_literal_not_in_exact_allowlist(self):
        with patch.dict(os.environ, {
            "SLN_CLOUD_MODE": "1",
            "SLN_BROWSER_ALLOWED_HOSTS": "github.com",
        }):
            with self.assertRaises(HTTPException) as caught:
                validate_public_url("http://93.184.216.34/")
        self.assertEqual(caught.exception.status_code, 403)

    def test_cloud_mode_rejects_wildcard_allowlist_entries(self):
        with patch.dict(os.environ, {
            "SLN_CLOUD_MODE": "1",
            "SLN_BROWSER_ALLOWED_HOSTS": "*.github.com",
        }), patch("browser_engine.socket.getaddrinfo") as dns:
            with self.assertRaises(HTTPException) as caught:
                validate_public_url("https://api.github.com/")
        self.assertEqual(caught.exception.status_code, 403)
        dns.assert_not_called()

    def test_local_mode_keeps_public_web_navigation_available(self):
        with patch.dict(os.environ, {}, clear=True), patch(
            "browser_engine.socket.getaddrinfo", side_effect=_public_dns
        ):
            self.assertEqual(validate_public_url("https://example.com/"), "https://example.com/")

    def test_malformed_url_is_rejected_cleanly(self):
        with patch.dict(os.environ, {}, clear=True):
            with self.assertRaises(HTTPException) as caught:
                validate_public_url("http://[invalid-ipv6/")
        self.assertEqual(caught.exception.status_code, 400)


if __name__ == "__main__":
    unittest.main()
