import os
import subprocess
import unittest
from unittest.mock import patch

from fastapi import HTTPException

import android_adb


class AndroidAdbBridgeTests(unittest.TestCase):
    def tearDown(self):
        android_adb._managed_cdp_endpoint = False
        android_adb._managed_cdp_engine = False
        android_adb._connected_target = None
        os.environ.pop("SLN_BROWSER_CDP_ENDPOINT", None)
        os.environ.pop("SLN_BROWSER_CDP_ENGINE", None)

    def test_wireless_target_accepts_private_and_loopback_ipv4(self):
        self.assertEqual(
            android_adb.validate_wireless_target("192.168.1.20", 37123),
            "192.168.1.20:37123",
        )
        self.assertEqual(
            android_adb.validate_wireless_target("127.0.0.1", 5555),
            "127.0.0.1:5555",
        )

    def test_wireless_target_rejects_public_ip_hostname_ipv6_and_bad_ports(self):
        for host, port in (
            ("8.8.8.8", 37123),
            ("example.com", 37123),
            ("::1", 37123),
            ("192.168.1.20", 0),
            ("192.168.1.20", 65536),
        ):
            with self.subTest(host=host, port=port):
                with self.assertRaises(HTTPException):
                    android_adb.validate_wireless_target(host, port)

    def test_status_reports_missing_optional_adb_without_running_commands(self):
        with patch.object(android_adb, "_adb_executable", return_value=None), patch.object(
            android_adb.subprocess, "run"
        ) as run:
            status = android_adb.android_adb_status()
        self.assertFalse(status["adb_available"])
        self.assertFalse(status["chrome_debugging"])
        run.assert_not_called()

    def test_status_selects_native_cdp_when_android_chrome_forward_is_ready(self):
        devices = subprocess.CompletedProcess(
            ["adb"], 0,
            "List of devices attached\\n192.168.1.20:37124 device model:Phone\\n",
            "",
        )
        with patch.dict(os.environ, {}, clear=True), patch.object(
            android_adb, "_adb_executable", return_value="/usr/bin/adb"
        ), patch.object(android_adb, "_run_adb", return_value=devices), patch.object(
            android_adb, "_probe_chrome_cdp", return_value=True
        ):
            status = android_adb.android_adb_status()
            self.assertEqual(os.environ["SLN_BROWSER_CDP_ENGINE"], "native")
            self.assertEqual(os.environ["SLN_BROWSER_CDP_ENDPOINT"], android_adb.CDP_ENDPOINT)
        self.assertTrue(status["chrome_debugging"])
        self.assertEqual(status["connected_device_count"], 1)

    def test_connected_devices_parser_ignores_unauthorized_and_offline_devices(self):
        output = (
            "List of devices attached\n"
            "192.168.1.20:5555 device product:phone model:Phone\n"
            "192.168.1.21:5555 unauthorized usb:1-1\n"
            "emulator-5554 offline\n"
        )
        self.assertEqual(
            android_adb._connected_device_serials(output),
            ["192.168.1.20:5555"],
        )

    def test_pair_code_is_stdin_only_and_adb_forward_is_verified(self):
        host = "192.168.1.20"
        connect_port = 37124
        target = f"{host}:{connect_port}"
        outputs = [
            subprocess.CompletedProcess(["adb"], 0, "Successfully paired", ""),
            subprocess.CompletedProcess(["adb"], 0, "connected to device", ""),
            subprocess.CompletedProcess(
                ["adb"], 0, f"List of devices attached\n{target} device product:phone model:Phone\n", ""
            ),
            subprocess.CompletedProcess(["adb"], 0, "package:/data/app/com.android.chrome.apk", ""),
            subprocess.CompletedProcess(["adb"], 0, "Events injected: 1", ""),
            subprocess.CompletedProcess(["adb"], 1, "No such device", ""),
            subprocess.CompletedProcess(["adb"], 0, "9222", ""),
        ]
        with patch.dict(os.environ, {}, clear=True), patch.object(
            android_adb, "_adb_executable", return_value="/usr/bin/adb"
        ), patch.object(android_adb.subprocess, "run", side_effect=outputs) as run, patch.object(
            android_adb, "_probe_chrome_cdp", return_value=True
        ):
            result = android_adb.pair_and_connect_android_chrome(
                host, 37123, "123456", connect_port
            )
            self.assertEqual(os.environ["SLN_BROWSER_CDP_ENDPOINT"], android_adb.CDP_ENDPOINT)
            self.assertEqual(os.environ["SLN_BROWSER_CDP_ENGINE"], "native")
            self.assertTrue(android_adb._managed_cdp_endpoint)
            self.assertTrue(android_adb._managed_cdp_engine)

        self.assertTrue(result["connected"])
        pair_call = run.call_args_list[0]
        self.assertEqual(pair_call.args[0][-2:], ["pair", f"{host}:37123"])
        self.assertNotIn("123456", " ".join(pair_call.args[0]))
        self.assertEqual(pair_call.kwargs["input"], "123456\n")
        self.assertTrue(all(call.kwargs.get("shell") is not True for call in run.call_args_list))
        self.assertIn("localabstract:chrome_devtools_remote", run.call_args_list[-1].args[0])

    def test_pairing_code_must_be_six_digits(self):
        with self.assertRaises(HTTPException):
            android_adb.pair_and_connect_android_chrome(
                "192.168.1.20", 37123, "12345", 37124
            )

    def test_disconnect_removes_only_managed_endpoint_and_adb_forward(self):
        os.environ["SLN_BROWSER_CDP_ENDPOINT"] = android_adb.CDP_ENDPOINT
        android_adb._managed_cdp_endpoint = True
        android_adb._managed_cdp_engine = True
        android_adb._connected_target = "192.168.1.20:37124"
        os.environ["SLN_BROWSER_CDP_ENGINE"] = "native"
        outputs = [
            subprocess.CompletedProcess(["adb"], 0, "", ""),
            subprocess.CompletedProcess(["adb"], 0, "", ""),
        ]
        with patch.object(android_adb, "_adb_executable", return_value="/usr/bin/adb"), patch.object(
            android_adb.subprocess, "run", side_effect=outputs
        ) as run:
            result = android_adb.disconnect_android_chrome()
        self.assertTrue(result["disconnected"])
        self.assertNotIn("SLN_BROWSER_CDP_ENDPOINT", os.environ)
        self.assertNotIn("SLN_BROWSER_CDP_ENGINE", os.environ)
        self.assertEqual(len(run.call_args_list), 2)
        self.assertIn("--remove", run.call_args_list[0].args[0])
        self.assertIn("disconnect", run.call_args_list[1].args[0])


if __name__ == "__main__":
    unittest.main()
