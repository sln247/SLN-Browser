"""Optional Android Wireless ADB bridge for the SLN Interactive browser.

ADB remains an optional Termux tool. This module never installs it, never uses a
shell, and exposes pairing/forwarding only through localhost-protected API routes.
"""
from __future__ import annotations

import ipaddress
import json
import os
import re
import shutil
import subprocess
import time
from typing import Any
from urllib.parse import urlsplit

import requests
from fastapi import HTTPException

ADB_TIMEOUT_SECONDS = 8
PAIR_TIMEOUT_SECONDS = 20
CDP_LOCAL_PORT = 9222
CDP_ENDPOINT = f"http://127.0.0.1:{CDP_LOCAL_PORT}"
CHROME_SOCKET = "localabstract:chrome_devtools_remote"
PAIRING_CODE_RE = re.compile(r"^[0-9]{6}$")
_managed_cdp_endpoint = False
_managed_cdp_engine = False
_connected_target: str | None = None


def validate_wireless_target(host: str, port: int) -> str:
    """Accept only literal private/loopback/link-local IPv4 targets."""
    try:
        address = ipaddress.ip_address(host.strip())
    except ValueError as exc:
        raise HTTPException(422, "Wireless Debugging-এর host অবশ্যই বৈধ IPv4 address হতে হবে।") from exc
    if not isinstance(address, ipaddress.IPv4Address):
        raise HTTPException(422, "এই সংস্করণে Wireless Debugging-এর জন্য IPv4 address প্রয়োজন।")
    if not (address.is_private or address.is_loopback or address.is_link_local):
        raise HTTPException(422, "নিরাপত্তার কারণে শুধু private/local network-এর IP গ্রহণযোগ্য।")
    if address.is_multicast or address.is_unspecified or address.is_reserved:
        raise HTTPException(422, "এই IP address ব্যবহার করা যাবে না।")
    if not 1 <= int(port) <= 65535:
        raise HTTPException(422, "Port অবশ্যই ১ থেকে ৬৫৫৩৫-এর মধ্যে হতে হবে।")
    return f"{address}:{int(port)}"


def _adb_executable() -> str | None:
    configured = os.getenv("SLN_ADB_PATH", "").strip()
    if configured:
        if os.path.isfile(configured) and os.access(configured, os.X_OK):
            return configured
        return shutil.which(configured)
    return shutil.which("adb")


def _run_adb(
    arguments: list[str],
    *,
    input_text: str | None = None,
    timeout: float = ADB_TIMEOUT_SECONDS,
    required: bool = True,
) -> subprocess.CompletedProcess[str]:
    executable = _adb_executable()
    if not executable:
        raise HTTPException(503, "Termux-এ optional android-tools/adb পাওয়া যায়নি।")
    try:
        result = subprocess.run(
            [executable, *arguments],
            input=input_text,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise HTTPException(504, "ADB command-এর সময়সীমা অতিক্রম করেছে।") from exc
    except OSError as exc:
        raise HTTPException(503, "ADB চালু করা যায়নি।") from exc
    if required and result.returncode != 0:
        raise HTTPException(502, "ADB command ব্যর্থ হয়েছে। Wireless Debugging ও pairing অবস্থা পরীক্ষা করুন.")
    return result


def _connected_device_serials(output: str) -> list[str]:
    devices: list[str] = []
    for line in output.splitlines():
        parts = line.strip().split()
        if len(parts) >= 2 and parts[1] == "device" and parts[0] != "List":
            devices.append(parts[0])
    return devices


def _probe_chrome_cdp() -> bool:
    session = requests.Session()
    session.trust_env = False
    try:
        response = session.get(f"{CDP_ENDPOINT}/json/version", timeout=(1, 2))
        response.raise_for_status()
        payload = response.json()
        if not isinstance(payload, dict):
            return False
        websocket_url = payload.get("webSocketDebuggerUrl", "")
        parts = urlsplit(websocket_url)
        return (
            parts.scheme == "ws"
            and parts.hostname in {"127.0.0.1", "localhost", "::1"}
            and parts.port == CDP_LOCAL_PORT
            and parts.path.startswith("/devtools/browser/")
        )
    except (requests.RequestException, ValueError, json.JSONDecodeError):
        return False
    finally:
        session.close()


def android_adb_status() -> dict[str, Any]:
    """Return a privacy-preserving local ADB/Chrome readiness summary."""
    if not _adb_executable():
        return {
            "adb_available": False,
            "device_connected": False,
            "chrome_debugging": False,
            "reason": "Termux-এর optional android-tools package ইনস্টল করা নেই।",
        }
    try:
        result = _run_adb(["devices", "-l"], timeout=5)
    except HTTPException as exc:
        return {
            "adb_available": True,
            "device_connected": False,
            "chrome_debugging": False,
            "reason": str(exc.detail),
        }
    global _connected_target, _managed_cdp_endpoint, _managed_cdp_engine
    serials = _connected_device_serials(result.stdout)
    _connected_target = serials[0] if len(serials) == 1 else None
    chrome_ready = _probe_chrome_cdp()
    if chrome_ready and not os.getenv("SLN_BROWSER_CDP_ENDPOINT", "").strip():
        os.environ["SLN_BROWSER_CDP_ENDPOINT"] = CDP_ENDPOINT
        _managed_cdp_endpoint = True
    if chrome_ready and not os.getenv("SLN_BROWSER_CDP_ENGINE", "").strip():
        os.environ["SLN_BROWSER_CDP_ENGINE"] = "native"
        _managed_cdp_engine = True
    return {
        "adb_available": True,
        "device_connected": bool(serials),
        "connected_device_count": len(serials),
        "chrome_debugging": chrome_ready,
        "reason": (
            "Android Chrome CDP প্রস্তুত।"
            if chrome_ready
            else "ADB পাওয়া গেছে; Wireless Debugging device connect করে Chrome খুলুন।"
            if serials
            else "Wireless Debugging device এখনো ADB-তে connected নয়।"
        ),
    }


def pair_and_connect_android_chrome(
    host: str,
    pairing_port: int,
    pairing_code: str,
    connect_port: int,
) -> dict[str, Any]:
    """Pair ADB, connect to the paired device, forward Chrome CDP and verify it."""
    global _managed_cdp_endpoint, _managed_cdp_engine, _connected_target
    if not PAIRING_CODE_RE.fullmatch(pairing_code):
        raise HTTPException(422, "Pairing code অবশ্যই ৬ সংখ্যার হতে হবে।")
    pairing_target = validate_wireless_target(host, pairing_port)
    connect_target = validate_wireless_target(host, connect_port)

    configured_endpoint = os.getenv("SLN_BROWSER_CDP_ENDPOINT", "").strip()
    configured_engine = os.getenv("SLN_BROWSER_CDP_ENGINE", "").strip()
    if configured_endpoint and configured_endpoint != CDP_ENDPOINT:
        raise HTTPException(
            409,
            "SLN_BROWSER_CDP_ENDPOINT-এ অন্য local endpoint কনফিগার করা আছে; সেটি পরিবর্তন করা হয়নি।",
        )

    # Keep the one-time pairing code out of argv, environment variables and logs.
    _run_adb(["pair", pairing_target], input_text=pairing_code + "\n", timeout=PAIR_TIMEOUT_SECONDS)
    _run_adb(["connect", connect_target], timeout=PAIR_TIMEOUT_SECONDS)

    try:
        devices = _run_adb(["devices", "-l"], timeout=5)
        serials = _connected_device_serials(devices.stdout)
        if connect_target not in serials:
            raise HTTPException(409, "Pairing হয়েছে, কিন্তু নির্দিষ্ট Android device ADB-তে authorized নয়।")

        package = _run_adb(
            ["-s", connect_target, "shell", "pm", "path", "com.android.chrome"],
            timeout=5,
        )
        if "package:" not in package.stdout:
            raise HTTPException(409, "Android device-এ Google Chrome Stable পাওয়া যায়নি।")
        _run_adb(
            ["-s", connect_target, "shell", "monkey", "-p", "com.android.chrome", "1"],
            timeout=8,
        )
        _run_adb(
            ["-s", connect_target, "forward", "--remove", f"tcp:{CDP_LOCAL_PORT}"],
            timeout=5,
            required=False,
        )
        _run_adb(
            ["-s", connect_target, "forward", f"tcp:{CDP_LOCAL_PORT}", CHROME_SOCKET],
            timeout=8,
        )

        deadline = time.monotonic() + 8
        while time.monotonic() < deadline:
            if _probe_chrome_cdp():
                os.environ["SLN_BROWSER_CDP_ENDPOINT"] = CDP_ENDPOINT
                _managed_cdp_endpoint = not bool(configured_endpoint)
                if not configured_engine:
                    os.environ["SLN_BROWSER_CDP_ENGINE"] = "native"
                    _managed_cdp_engine = True
                _connected_target = connect_target
                return {
                    "connected": True,
                    "chrome_debugging": True,
                    "engine": "playwright_cdp",
                    "reason": "Android Chrome CDP সংযোগ যাচাই সফল হয়েছে।",
                }
            time.sleep(0.25)

        raise HTTPException(
            503,
            "ADB device connected, কিন্তু Chrome DevTools endpoint পাওয়া যায়নি। Chrome খুলে Wireless Debugging সক্রিয় আছে কি না পরীক্ষা করুন।",
        )
    except HTTPException:
        _run_adb(
            ["-s", connect_target, "forward", "--remove", f"tcp:{CDP_LOCAL_PORT}"],
            timeout=5,
            required=False,
        )
        _run_adb(["disconnect", connect_target], timeout=5, required=False)
        raise



def disconnect_android_chrome() -> dict[str, Any]:
    """Remove only SLN's fixed local CDP forward and its selected ADB device connection."""
    global _managed_cdp_endpoint, _managed_cdp_engine, _connected_target
    connect_target = _connected_target
    if not connect_target:
        raise HTTPException(409, "এই SLN session-এ কোনো নির্দিষ্ট Android ADB device সংরক্ষিত নেই।")
    _run_adb(
        ["-s", connect_target, "forward", "--remove", f"tcp:{CDP_LOCAL_PORT}"],
        timeout=5,
        required=False,
    )
    _run_adb(["disconnect", connect_target], timeout=5, required=False)
    if _managed_cdp_endpoint and os.getenv("SLN_BROWSER_CDP_ENDPOINT", "").strip() == CDP_ENDPOINT:
        os.environ.pop("SLN_BROWSER_CDP_ENDPOINT", None)
    _managed_cdp_endpoint = False
    if _managed_cdp_engine and os.getenv("SLN_BROWSER_CDP_ENGINE", "").strip() == "native":
        os.environ.pop("SLN_BROWSER_CDP_ENGINE", None)
    _managed_cdp_engine = False
    _connected_target = None
    return {"disconnected": True, "reason": "Android Chrome-এর ADB forward বন্ধ করা হয়েছে।"}
