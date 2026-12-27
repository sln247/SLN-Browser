"""Schema-driven dataset shaping for source-validated Agent comparisons."""
from __future__ import annotations

import csv
import io
from typing import Any

MAX_DATASET_FIELDS = 12
MAX_DATASET_ROWS = 4
MAX_FIELD_NAME_CHARS = 80
MAX_TOTAL_FIELD_NAME_CHARS = 250


def normalize_dataset_fields(fields: list[str]) -> list[str]:
    if not isinstance(fields, list) or not 1 <= len(fields) <= MAX_DATASET_FIELDS:
        raise ValueError("একটি Dataset-এ ১ থেকে ১২টি field দিতে হবে।")
    clean: list[str] = []
    seen: set[str] = set()
    total_chars = 0
    for raw in fields:
        if not isinstance(raw, str):
            raise ValueError("প্রতিটি field-এর নাম text হতে হবে।")
        name = " ".join(raw.split())
        if not name or len(name) > MAX_FIELD_NAME_CHARS:
            raise ValueError("প্রতিটি field-এর নাম ১ থেকে ৮০ অক্ষরের মধ্যে হতে হবে।")
        key = name.casefold()
        if key in seen:
            raise ValueError("একই field-এর নাম একাধিকবার দেওয়া যাবে না।")
        seen.add(key)
        clean.append(name)
        total_chars += len(name)
    if total_chars > MAX_TOTAL_FIELD_NAME_CHARS:
        raise ValueError("সব field-এর নাম মিলিয়ে সর্বোচ্চ ২৫০ অক্ষর হতে পারবে।")
    return clean


def build_dataset_task(query: str, fields: list[str]) -> str:
    names = normalize_dataset_fields(fields)
    clean_query = " ".join(query.split())
    if not 3 <= len(clean_query) <= 250:
        raise ValueError("Dataset topic ৩ থেকে ২৫০ অক্ষরের মধ্যে হতে হবে।")
    task = (
        f"Build a source-backed dataset about: {clean_query}. "
        f"Collect at most {MAX_DATASET_ROWS} independent public sources and extract exactly these fields: "
        f"{'; '.join(names)}. Open the source pages before extracting. "
        "Call submit_comparison with every requested field and each value's exact opened source URL plus a verbatim evidence quote containing that value. "
        "Use an empty values list when a field is not found. Never guess, infer, or fill missing values. "
        "Do not log in, submit forms, or modify any website."
    )
    if len(task) > 1000:
        raise ValueError("Dataset query ও field-এর নির্দেশনা Agent-এর ১,০০০ অক্ষরের সীমা অতিক্রম করেছে।")
    return task


def build_dataset_result(
    agent_result: dict[str, Any],
    requested_fields: list[str],
    query: str = "",
) -> dict[str, Any]:
    """Convert already evidence-validated structured comparison into one row per source."""
    fields = normalize_dataset_fields(requested_fields)
    raw_findings = agent_result.get("findings", [])
    if not isinstance(raw_findings, list):
        raw_findings = []
    findings = [
        item for item in raw_findings
        if isinstance(item, dict)
        and isinstance(item.get("url"), str)
        and item["url"].startswith(("http://", "https://"))
    ][:MAX_DATASET_ROWS]
    source_by_url: dict[str, dict[str, str]] = {}
    for item in findings:
        url = item["url"][:1000]
        source_by_url.setdefault(url, {
            "title": str(item.get("title", ""))[:300],
            "url": url,
            "source": str(item.get("source", ""))[:120],
        })

    requested_by_key = {name.casefold(): name for name in fields}
    cell_values: dict[str, dict[str, dict[str, str]]] = {
        url: {} for url in source_by_url
    }
    comparison = agent_result.get("structured_comparison", [])
    if isinstance(comparison, list):
        for extracted_field in comparison[:MAX_DATASET_FIELDS]:
            if not isinstance(extracted_field, dict):
                continue
            requested_name = requested_by_key.get(str(extracted_field.get("name", "")).strip().casefold())
            if requested_name is None:
                continue
            values = extracted_field.get("values", [])
            if not isinstance(values, list):
                continue
            for value in values[:MAX_DATASET_ROWS]:
                if not isinstance(value, dict):
                    continue
                url = value.get("source_url")
                extracted = value.get("value")
                evidence = value.get("evidence")
                if (
                    not isinstance(url, str)
                    or url not in source_by_url
                    or not isinstance(extracted, str)
                    or not extracted.strip()
                    or not isinstance(evidence, str)
                    or not evidence.strip()
                ):
                    continue
                cell_values[url][requested_name] = {
                    "value": extracted.strip()[:240],
                    "evidence": " ".join(evidence.split())[:500],
                }

    rows: list[dict[str, Any]] = []
    populated_cells = 0
    for url, source in source_by_url.items():
        row_fields: dict[str, dict[str, str]] = {}
        for name in fields:
            cell = cell_values[url].get(name, {"value": "", "evidence": ""})
            if cell["value"]:
                populated_cells += 1
            row_fields[name] = cell
        rows.append({
            "source_title": source["title"],
            "source_url": source["url"],
            "source": source["source"],
            "fields": row_fields,
        })

    if not rows:
        status = "failed"
        note = "কোনো নির্ভরযোগ্য public source সংগ্রহ করা যায়নি।"
    elif populated_cells:
        status = "completed" if populated_cells == len(rows) * len(fields) else "partial"
        note = (
            "সব field-এর জন্য source-backed value পাওয়া গেছে।"
            if status == "completed"
            else "কিছু field বা source-এ তথ্য পাওয়া যায়নি; সেগুলো ইচ্ছাকৃতভাবে খালি রাখা হয়েছে।"
        )
    else:
        status = "partial"
        note = (
            "উৎস সংগ্রহ হয়েছে, কিন্তু যাচাইকৃত field value পাওয়া যায়নি। "
            "Schema-driven extraction-এর জন্য server-এ OpenAI বা Gemini provider configure থাকতে হবে।"
        )

    return {
        "status": status,
        "query": query[:300],
        "fields": fields,
        "rows": rows,
        "row_count": len(rows),
        "populated_cells": populated_cells,
        "answer": str(agent_result.get("answer", ""))[:4000],
        "note": note,
        "errors": [str(item)[:240] for item in agent_result.get("errors", [])[:8]]
        if isinstance(agent_result.get("errors", []), list) else [],
        "agent_mode": str(agent_result.get("agent_mode", "unknown"))[:40],
    }


def _safe_csv_cell(value: Any) -> str:
    """Neutralize spreadsheet formula prefixes in untrusted web-derived values."""
    text = str(value)
    if text.lstrip().startswith(("=", "+", "-", "@", "\t", "\r")):
        return "'" + text
    return text


def dataset_to_csv(dataset: dict[str, Any]) -> str:
    fields = normalize_dataset_fields(dataset.get("fields", []))
    output = io.StringIO(newline="")
    writer = csv.writer(output)
    header = ["Source title", "Source URL", "Source"]
    for name in fields:
        header.extend([_safe_csv_cell(name), _safe_csv_cell(f"{name} evidence")])
    writer.writerow(header)
    for row in dataset.get("rows", [])[:MAX_DATASET_ROWS]:
        values: list[str] = [
            _safe_csv_cell(row.get("source_title", "")),
            _safe_csv_cell(row.get("source_url", "")),
            _safe_csv_cell(row.get("source", "")),
        ]
        row_fields = row.get("fields", {})
        for name in fields:
            cell = row_fields.get(name, {}) if isinstance(row_fields, dict) else {}
            values.extend([
                _safe_csv_cell(cell.get("value", "")) if isinstance(cell, dict) else "",
                _safe_csv_cell(cell.get("evidence", "")) if isinstance(cell, dict) else "",
            ])
        writer.writerow(values)
    return "\ufeff" + output.getvalue()
