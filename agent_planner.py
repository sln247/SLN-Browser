"""Deterministic, bounded task planning for SLN Browser.

This module creates transparent plans only. It does not execute actions or imply
LLM reasoning; execution remains in the Agent runtime.
"""
from __future__ import annotations

import re
from typing import Any
from urllib.parse import urlsplit

PLANNER_VERSION = "SLN Rule Planner v0.2"

_RESEARCH_TERMS = (
    "গবেষণা", "বিস্তারিত", "বিশ্লেষণ", "তুলনা", "খুঁজে বের", "তথ্য সংগ্রহ",
    "research", "compare", "comparison", "analyze", "analysis", "investigate",
)
_EXTRACT_TERMS = (
    "তথ্য বের", "তথ্য সংগ্রহ", "তালিকা তৈরি", "ডেটা", "extract", "dataset",
    "structured data", "table",
)
_COMPARE_TERMS = ("তুলনা", "পার্থক্য", "compare", "comparison", "versus", "vs")
_MONITOR_TERMS = ("নজরদারি", "পর্যবেক্ষণ", "monitor", "track", "পরিবর্তন")
_MUTATION_TERMS = (
    "submit", "জমা দাও", "পোস্ট কর", "publish", "delete", "মুছে ফেল",
    "purchase", "buy", "কিনে দাও", "send", "পাঠিয়ে দাও", "পাঠিয়ে দাও",
    "book", "reserve", "লগইন", "login",
)


def _contains_any(text: str, terms: tuple[str, ...]) -> bool:
    return any(term in text for term in terms)


def _page_budget(task: str, direct_url: bool, task_type: str) -> int:
    if direct_url:
        return 1
    normalized = task.translate(str.maketrans("০১২৩৪৫৬৭৮৯", "0123456789")).lower()
    match = re.search(
        r"(?:সর্বোচ্চ|কমপক্ষে|অন্তত|read|pages?|sources?)\s*(\d{1,2})|\b(\d{1,2})\s*(?:টি|টা|pages?|sources?)",
        normalized,
    )
    if match:
        value = next((group for group in match.groups() if group), "5")
        return max(1, min(int(value), 12))
    return 8 if task_type in {"research", "compare"} else 5


def build_agent_plan(task: str) -> dict[str, Any]:
    """Return a bounded, read-only plan for a natural-language task."""
    clean_task = task.strip()
    lowered = clean_task.lower()
    url_match = re.search(r"https?://[^\s]+", clean_task)
    direct_url = bool(url_match)

    if direct_url:
        task_type = "browse"
    elif _contains_any(lowered, _COMPARE_TERMS):
        task_type = "compare"
    elif _contains_any(lowered, _MONITOR_TERMS):
        task_type = "monitor"
    elif _contains_any(lowered, _EXTRACT_TERMS):
        task_type = "extract"
    elif _contains_any(lowered, _RESEARCH_TERMS):
        task_type = "research"
    else:
        task_type = "search"

    target_pages = _page_budget(clean_task, direct_url, task_type)
    mutating_intent = _contains_any(lowered, _MUTATION_TERMS)

    if direct_url:
        target = url_match.group(0).rstrip(".,)")
        steps = [
            {"action": "navigate", "target": target, "status": "planned"},
            {"action": "extract_page", "target": "page text, links and forms", "status": "planned"},
        ]
    else:
        steps = [
            {"action": "search", "target": clean_task, "status": "planned"},
            {"action": "rank_sources", "target": "relevance and domain diversity", "status": "planned"},
            {"action": "read_sources", "target": f"up to {target_pages} relevant public pages", "status": "planned"},
        ]
        if task_type in {"extract", "compare"}:
            steps.append({
                "action": "structure_findings",
                "target": "validated fields and source URLs",
                "status": "planned",
            })
        steps.append({
            "action": "synthesize",
            "target": "evidence-linked response",
            "status": "planned",
        })

    return {
        "task": clean_task,
        "planner": PLANNER_VERSION,
        "task_type": task_type,
        "status": "planned",
        "target_pages": target_pages,
        "read_only": not mutating_intent,
        "requires_confirmation": mutating_intent,
        "steps": steps,
        "note": (
            "এটি নিয়মভিত্তিক পরিকল্পনা; কোনো পরিবর্তনকারী কাজ স্বয়ংক্রিয়ভাবে চালানো হবে না।"
            if mutating_intent else
            "এটি নিয়মভিত্তিক প্রাথমিক পরিকল্পনা; এখনো LLM-চালিত autonomous decision loop নয়।"
        ),
    }
