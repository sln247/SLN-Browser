from __future__ import annotations

import ipaddress
import json
import re
import socket
import uuid
from urllib.parse import urljoin, urlsplit, urlunsplit

import requests
from bs4 import BeautifulSoup
from fastapi import HTTPException

USER_AGENT = "Mozilla/5.0 (Linux; Android 13) AppleWebKit/537.36 Chrome/120 Mobile Safari/537.36"
MAX_HTML_BYTES = 2_000_000
MAX_DOCUMENT_BYTES = 8_000_000
MAX_TEXT_CHARS = 18_000
SENSITIVE_FORM_FIELD_WORDS = re.compile(
    r"\b(password|passcode|username|user name|one.time.code|otp|verification code|"
    r"security code|cvv\d*|cvc\d*|credit card|debit card|card number|"
    r"bank account|routing number|account number|national id|pin)\b",
    re.IGNORECASE,
)
HIGH_RISK_FORM_WORDS = re.compile(
    r"\b(login|log in|sign in|sign up|password|account|payment|pay now|"
    r"purchase|checkout|buy now|order|refund|transfer|withdraw|delete|remove|"
    r"cancel subscription|subscribe|book now|reserve now)\b",
    re.IGNORECASE,
)
SENSITIVE_AUTOCOMPLETE_VALUES = {
    "username", "current-password", "new-password", "one-time-code",
    "cc-name", "cc-number", "cc-exp", "cc-exp-month", "cc-exp-year", "cc-csc",
}
_sessions: dict[str, "BrowserSession"] = {}


def _validate_form_submission_safety(
    form: BeautifulSoup,
    action: str,
    submitted_field_names: list[str],
) -> None:
    """Reject authentication, payment and other high-risk forms before any request."""
    description = [form.get_text(" ", strip=True), action, *submitted_field_names]
    if any(SENSITIVE_FORM_FIELD_WORDS.search(name) for name in submitted_field_names):
        raise HTTPException(403, "সংবেদনশীল তথ্য চাওয়া form জমা দেওয়া যাবে না।")
    for node in form.select("input, textarea, select"):
        field_type = str(node.get("type", "")).strip().lower()
        autocomplete = str(node.get("autocomplete", "")).strip().lower()
        attributes = " ".join(
            str(node.get(key, ""))
            for key in ("name", "id", "placeholder", "aria-label", "title", "type", "autocomplete")
        )
        label = node.find_previous("label")
        if label is not None:
            attributes += " " + label.get_text(" ", strip=True)
        if field_type == "password" or autocomplete in SENSITIVE_AUTOCOMPLETE_VALUES:
            raise HTTPException(403, "Authentication, OTP বা payment field থাকা form জমা দেওয়া যাবে না।")
        if SENSITIVE_FORM_FIELD_WORDS.search(attributes):
            raise HTTPException(403, "সংবেদনশীল তথ্য চাওয়া form জমা দেওয়া যাবে না।")
        description.append(attributes)
    if HIGH_RISK_FORM_WORDS.search(" ".join(description)):
        raise HTTPException(403, "Login, payment, purchase, transfer বা high-risk form জমা দেওয়া যাবে না।")


def _read_limited_response(response: requests.Response, max_bytes: int = MAX_HTML_BYTES) -> tuple[bytes, str, str, str]:
    """Read and close a response without buffering an unbounded body."""
    try:
        response.raise_for_status()
        chunks: list[bytes] = []
        size = 0
        for chunk in response.iter_content(65536):
            if not chunk:
                continue
            size += len(chunk)
            if size > max_bytes:
                raise HTTPException(413, f"ডকুমেন্টটি {max_bytes // 1_000_000} MB সীমা অতিক্রম করেছে।")
            chunks.append(chunk)
        return (
            b"".join(chunks),
            response.headers.get("content-type", ""),
            response.url,
            response.encoding or "utf-8",
        )
    finally:
        response.close()


def _cloud_mode_enabled() -> bool:
    return __import__("os").getenv("SLN_CLOUD_MODE", "").strip().lower() in {"1", "true", "yes"}


def _cloud_allowed_hosts() -> set[str]:
    """Return exact cloud egress hostnames; wildcards are intentionally unsupported."""
    import os

    configured = os.getenv("SLN_BROWSER_ALLOWED_HOSTS", "").strip()
    values = configured.split(",") if configured else [
        "rocketinternet.ispdigital.cloud",
        "github.com",
        "api.github.com",
        "raw.githubusercontent.com",
        "render.com",
        "dashboard.render.com",
    ]
    hosts: set[str] = set()
    for value in values:
        candidate = value.strip().rstrip(".").lower()
        if not candidate or "*" in candidate or "/" in candidate or ":" in candidate:
            continue
        try:
            hosts.add(candidate.encode("idna").decode("ascii"))
        except UnicodeError:
            continue
    return hosts


def validate_public_url(url: str) -> str:
    try:
        parts = urlsplit(url.strip())
        host = (parts.hostname or "").rstrip(".").lower()
        port = parts.port
    except ValueError as exc:
        raise HTTPException(400, "URL-এর গঠন সঠিক নয়।") from exc
    if parts.scheme not in ("http", "https") or not host:
        raise HTTPException(400, "শুধু বৈধ http/https URL ব্যবহার করা যাবে।")
    if parts.username or parts.password:
        raise HTTPException(400, "URL-এর মধ্যে username/password গ্রহণযোগ্য নয়।")
    try:
        normalized_host = host.encode("idna").decode("ascii")
    except UnicodeError as exc:
        raise HTTPException(400, "ডোমেইন নামটি বৈধ নয়।") from exc
    if normalized_host in ("localhost",) or normalized_host.endswith((".localhost", ".local")):
        raise HTTPException(400, "লোকাল/প্রাইভেট ঠিকানায় অনুরোধ নিরাপত্তার কারণে বন্ধ।")

    if _cloud_mode_enabled():
        allowed_hosts = _cloud_allowed_hosts()
        if normalized_host not in allowed_hosts:
            raise HTTPException(403, "Cloud Browser-এর জন্য এই ডোমেইন অনুমোদিত নয়।")
        if port not in (None, 80, 443):
            raise HTTPException(403, "Cloud Browser-এ শুধু standard HTTP/HTTPS port অনুমোদিত।")

    try:
        addresses = {ipaddress.ip_address(normalized_host)}
    except ValueError:
        try:
            addresses = {
                ipaddress.ip_address(item[4][0].split("%", 1)[0])
                for item in socket.getaddrinfo(
                    normalized_host,
                    port or (443 if parts.scheme == "https" else 80),
                    type=socket.SOCK_STREAM,
                )
            }
        except (OSError, ValueError):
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
        self.document_text = ""
        self.document_type = "html"

    def close(self) -> None:
        """Release the underlying HTTP connection pool."""
        self.http.close()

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
        content_type_hint = response.headers.get("content-type", "").lower()
        path = urlsplit(current).path.lower()
        is_pdf = "application/pdf" in content_type_hint or path.endswith(".pdf")
        is_docx = (
            "wordprocessingml.document" in content_type_hint
            or path.endswith(".docx")
        )
        raw, content_type, final_url, encoding = _read_limited_response(
            response, MAX_DOCUMENT_BYTES if (is_pdf or is_docx) else MAX_HTML_BYTES
        )
        self.url = validate_public_url(final_url)
        if is_pdf or raw.startswith(b"%PDF-"):
            from document_extractor import extract_pdf
            self.document_text = extract_pdf(raw)
            self.document_type = "pdf"
            self.html = ""
            self.soup = BeautifulSoup("", "html.parser")
            self.title = path.rsplit("/", 1)[-1] or "PDF document"
        elif is_docx or (raw.startswith(b"PK") and path.endswith(".docx")):
            from document_extractor import extract_docx
            self.document_text = extract_docx(raw)
            self.document_type = "docx"
            self.html = ""
            self.soup = BeautifulSoup("", "html.parser")
            self.title = path.rsplit("/", 1)[-1] or "Word document"
        else:
            if "html" not in content_type.lower() and b"<html" not in raw[:2048].lower():
                raise HTTPException(415, "এই Browser Engine শুধু HTML, PDF ও DOCX পড়তে পারে।")
            self.document_text = ""
            self.document_type = "html"
            self.html = raw.decode(encoding, errors="replace")
            self.soup = BeautifulSoup(self.html, "html.parser")
            self.title = self.soup.title.get_text(" ", strip=True) if self.soup.title else self.url
        return self.snapshot()

    def snapshot(self) -> dict:
        text = self.document_text or self.soup.get_text(" ", strip=True)
        links = []
        for index, node in enumerate(self.soup.select("a[href]")[:100] if self.document_type == "html" else []):
            href = urljoin(self.url, node.get("href", ""))
            label = node.get_text(" ", strip=True) or node.get("aria-label", "")
            if label and href.startswith(("http://", "https://")):
                links.append({"index": len(links), "text": label[:180], "url": href})
        forms = []
        for index, form in enumerate(self.soup.select("form")[:30] if self.document_type == "html" else []):
            fields = []
            for field in form.select("input, textarea, select, button")[:40]:
                name = field.get("name") or field.get("id") or ""
                if not name:
                    continue
                fields.append({"name": name, "type": field.get("type", field.name), "value": field.get("value", "")[:200]})
            forms.append({"index": index, "method": (form.get("method") or "get").lower(), "action": urljoin(self.url, form.get("action") or self.url), "fields": fields})
        return {"session_id": self.id, "url": self.url, "title": self.title, "text": text[:MAX_TEXT_CHARS], "links": links, "forms": forms, "document_type": self.document_type, "engine": "SLN HTTP Browser (HTML/PDF/DOCX; no JavaScript execution)"}

    def click(self, index: int) -> dict:
        links = self.snapshot()["links"]
        if index < 0 or index >= len(links):
            raise HTTPException(404, "এই index-এ কোনো link পাওয়া যায়নি।")
        return self.open(links[index]["url"])

    def submit_form(
        self,
        index: int,
        fields: dict[str, str],
        confirmed: bool = False,
    ) -> dict:
        if not confirmed:
            raise HTTPException(409, "Form জমা দিতে আলাদা স্পষ্ট confirmation প্রয়োজন।")
        forms = self.soup.select("form")
        if index < 0 or index >= min(len(forms), 30):
            raise HTTPException(404, "এই index-এ কোনো form পাওয়া যায়নি।")
        form = forms[index]
        action = validate_public_url(urljoin(self.url, form.get("action") or self.url))
        method = (form.get("method") or "get").lower()
        if method not in {"get", "post"}:
            raise HTTPException(400, "এই form method সমর্থিত নয়।")
        _validate_form_submission_safety(form, action, list(fields))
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
        self.url = validate_public_url(final_url)

        media_type = content_type.split(";", 1)[0].strip().lower()
        is_json = (
            media_type == "application/json"
            or (
                media_type.startswith("application/")
                and media_type.endswith("+json")
            )
        )

        if is_json:
            try:
                payload = json.loads(raw.decode(encoding or "utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                raise HTTPException(
                    502, "ওয়েবসাইটের JSON response সঠিক নয়।"
                ) from exc

            self.document_text = json.dumps(
                payload, ensure_ascii=False, indent=2
            )
            self.document_type = "json"
            self.html = ""
            self.soup = BeautifulSoup("", "html.parser")
            self.title = "JSON Response"
            return self.snapshot()

        if "html" not in media_type and b"<html" not in raw[:2048].lower():
            raise HTTPException(415, "ফর্মের উত্তরটি HTML বা JSON নয়।")

        self.document_text = ""
        self.document_type = "html"
        self.html = raw.decode(encoding or "utf-8", errors="replace")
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
        expired = _sessions.pop(oldest, None)
        if expired is not None:
            expired.close()
    return session


def close_session(session_id: str) -> bool:
    """Close and remove a browser session; return False when it is unknown."""
    session = _sessions.pop(session_id, None)
    if session is None:
        return False
    session.close()
    return True
