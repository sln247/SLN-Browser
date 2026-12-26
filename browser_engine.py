from __future__ import annotations

import ipaddress
import socket
import uuid
from urllib.parse import urljoin, urlsplit, urlunsplit

import requests
from bs4 import BeautifulSoup
from fastapi import HTTPException

USER_AGENT = "Mozilla/5.0 (Linux; Android 13) AppleWebKit/537.36 Chrome/120 Mobile Safari/537.36"
MAX_HTML_BYTES = 2_000_000
MAX_TEXT_CHARS = 18_000
_sessions: dict[str, "BrowserSession"] = {}


def _read_limited_response(response: requests.Response) -> tuple[bytes, str, str, str]:
    """Read and close a response without buffering an unbounded body."""
    try:
        response.raise_for_status()
        chunks: list[bytes] = []
        size = 0
        for chunk in response.iter_content(65536):
            if not chunk:
                continue
            size += len(chunk)
            if size > MAX_HTML_BYTES:
                raise HTTPException(413, "পেজটি 2 MB সীমা অতিক্রম করেছে।")
            chunks.append(chunk)
        return (
            b"".join(chunks),
            response.headers.get("content-type", ""),
            response.url,
            response.encoding or "utf-8",
        )
    finally:
        response.close()


def validate_public_url(url: str) -> str:
    parts = urlsplit(url.strip())
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise HTTPException(400, "শুধু বৈধ http/https URL ব্যবহার করা যাবে।")
    if parts.username or parts.password:
        raise HTTPException(400, "URL-এর মধ্যে username/password গ্রহণযোগ্য নয়।")
    host = parts.hostname.rstrip(".").lower()
    if host in ("localhost",) or host.endswith(".localhost") or host.endswith(".local"):
        raise HTTPException(400, "লোকাল/প্রাইভেট ঠিকানায় অনুরোধ নিরাপত্তার কারণে বন্ধ।")
    try:
        addresses = {ipaddress.ip_address(host)}
    except ValueError:
        try:
            addresses = {
                ipaddress.ip_address(item[4][0])
                for item in socket.getaddrinfo(host, parts.port or (443 if parts.scheme == "https" else 80), type=socket.SOCK_STREAM)
            }
        except OSError:
            raise HTTPException(400, "ডোমেইন ঠিকানা যাচাই করা যায়নি।")
    if not addresses or any(not ip.is_global for ip in addresses):
        raise HTTPException(400, "প্রাইভেট/লোকাল নেটওয়ার্কে প্রবেশ বন্ধ।")
    clean = urlunsplit((parts.scheme, parts.netloc, parts.path or "/", parts.query, ""))
    return clean


class BrowserSession:
    def __init__(self) -> None:
        self.id = uuid.uuid4().hex
        self.http = requests.Session()
        self.http.headers.update({"User-Agent": USER_AGENT, "Accept-Language": "bn,en-US;q=0.9,en;q=0.8"})
        self.url = ""
        self.title = ""
        self.html = ""
        self.soup = BeautifulSoup("", "html.parser")

    def open(self, url: str) -> dict:
        current = validate_public_url(url)
        response = None
        for _ in range(6):
            response = self.http.get(current, timeout=(8, 18), allow_redirects=False, stream=True)
            if response.is_redirect or response.is_permanent_redirect:
                location = response.headers.get("location")
                response.close()
                if not location:
                    raise HTTPException(502, "ওয়েবসাইটের redirect ঠিকানা পাওয়া যায়নি।")
                current = validate_public_url(urljoin(current, location))
                continue
            break
        if response is None:
            raise HTTPException(502, "ওয়েবসাইটে সংযোগ করা যায়নি।")
        if response.is_redirect or response.is_permanent_redirect:
            response.close()
            raise HTTPException(502, "অতিরিক্ত redirect বন্ধ করা হয়েছে।")
        raw, content_type, final_url, encoding = _read_limited_response(response)
        if "html" not in content_type.lower() and b"<html" not in raw[:2048].lower():
            raise HTTPException(415, "এই প্রাথমিক Browser Engine শুধু HTML পেজ পড়তে পারে।")
        self.url = current
        self.html = raw.decode(encoding, errors="replace")
        self.soup = BeautifulSoup(self.html, "html.parser")
        self.title = self.soup.title.get_text(" ", strip=True) if self.soup.title else current
        return self.snapshot()

    def snapshot(self) -> dict:
        text = self.soup.get_text(" ", strip=True)
        links = []
        for index, node in enumerate(self.soup.select("a[href]")[:100]):
            href = urljoin(self.url, node.get("href", ""))
            label = node.get_text(" ", strip=True) or node.get("aria-label", "")
            if label and href.startswith(("http://", "https://")):
                links.append({"index": len(links), "text": label[:180], "url": href})
        forms = []
        for index, form in enumerate(self.soup.select("form")[:30]):
            fields = []
            for field in form.select("input, textarea, select, button")[:40]:
                name = field.get("name") or field.get("id") or ""
                if not name:
                    continue
                fields.append({"name": name, "type": field.get("type", field.name), "value": field.get("value", "")[:200]})
            forms.append({"index": index, "method": (form.get("method") or "get").lower(), "action": urljoin(self.url, form.get("action") or self.url), "fields": fields})
        return {"session_id": self.id, "url": self.url, "title": self.title, "text": text[:MAX_TEXT_CHARS], "links": links, "forms": forms, "engine": "SLN HTTP Browser (HTML; no JavaScript execution)"}

    def click(self, index: int) -> dict:
        links = self.snapshot()["links"]
        if index < 0 or index >= len(links):
            raise HTTPException(404, "এই index-এ কোনো link পাওয়া যায়নি।")
        return self.open(links[index]["url"])

    def submit_form(self, index: int, fields: dict[str, str]) -> dict:
        forms = self.soup.select("form")
        if index < 0 or index >= min(len(forms), 30):
            raise HTTPException(404, "এই index-এ কোনো form পাওয়া যায়নি।")
        form = forms[index]
        action = validate_public_url(urljoin(self.url, form.get("action") or self.url))
        method = (form.get("method") or "get").lower()
        data = {}
        for node in form.select("input, textarea, select"):
            name = node.get("name")
            if not name or node.has_attr("disabled"):
                continue
            kind = (node.get("type") or "").lower()
            if kind in ("submit", "button", "reset", "file", "image") or (kind in ("checkbox", "radio") and not node.has_attr("checked")):
                continue
            if node.name == "select":
                option = node.select_one("option[selected]") or node.select_one("option")
                value = option.get("value", option.get_text(" ", strip=True)) if option else ""
            else:
                value = node.get("value", node.get_text() if node.name == "textarea" else "")
            data[name] = value
        for key, value in fields.items():
            if len(key) > 120 or len(str(value)) > 2000:
                raise HTTPException(400, "ফর্মের field সীমা অতিক্রম করেছে।")
            data[key] = str(value)
        if len(data) > 40:
            raise HTTPException(400, "ফর্মে সর্বোচ্চ ৪০টি field পাঠানো যাবে।")
        if method == "post":
            response = self.http.post(action, data=data, timeout=(8, 18), allow_redirects=False, stream=True)
        else:
            response = self.http.get(action, params=data, timeout=(8, 18), allow_redirects=False, stream=True)
        if response.is_redirect or response.is_permanent_redirect:
            location = response.headers.get("location")
            response.close()
            if not location:
                raise HTTPException(502, "ফর্ম জমার redirect ঠিকানা পাওয়া যায়নি।")
            return self.open(urljoin(action, location))
        raw, content_type, final_url, encoding = _read_limited_response(response)
        if "html" not in content_type.lower() and b"<html" not in raw[:2048].lower():
            raise HTTPException(415, "ফর্মের উত্তরটি HTML পেজ নয়।")
        self.url = validate_public_url(final_url)
        self.html = raw[:MAX_HTML_BYTES].decode(encoding, errors="replace")
        self.soup = BeautifulSoup(self.html, "html.parser")
        self.title = self.soup.title.get_text(" ", strip=True) if self.soup.title else self.url
        return self.snapshot()


def get_session(session_id: str | None = None) -> BrowserSession:
    if session_id and session_id in _sessions:
        return _sessions[session_id]
    if session_id:
        raise HTTPException(404, "Browser session পাওয়া যায়নি; নতুন করে navigate করুন।")
    session = BrowserSession()
    _sessions[session.id] = session
    if len(_sessions) > 30:
        oldest = next(iter(_sessions))
        _sessions.pop(oldest, None)
    return session
