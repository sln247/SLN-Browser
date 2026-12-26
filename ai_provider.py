"""Server-side AI provider selection for SLN Browser."""
from __future__ import annotations

import os

DEFAULT_GEMINI_MODEL = "gemini-3.8-flash"


def selected_ai_provider() -> str | None:
    """Select the configured provider; auto preserves OpenAI-first compatibility."""
    preference = os.getenv("SLN_AI_PROVIDER", "auto").strip().lower()
    has_openai = bool(os.getenv("OPENAI_API_KEY", "").strip())
    has_gemini = bool(os.getenv("GEMINI_API_KEY", "").strip())
    if preference == "openai":
        return "openai" if has_openai else None
    if preference == "gemini":
        return "gemini" if has_gemini else None
    if preference == "auto":
        if has_openai:
            return "openai"
        if has_gemini:
            return "gemini"
    return None


def provider_api_key(provider: str) -> str:
    variable = "OPENAI_API_KEY" if provider == "openai" else "GEMINI_API_KEY"
    return os.getenv(variable, "").strip()


def provider_model(provider: str) -> str:
    if provider == "openai":
        return os.getenv("OPENAI_MODEL", "gpt-6.3-astra").strip()
    if provider == "gemini":
        return os.getenv("GEMINI_MODEL", DEFAULT_GEMINI_MODEL).strip()
    return ""
