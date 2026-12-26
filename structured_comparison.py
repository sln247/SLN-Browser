"""Evidence-validated structured extraction and source comparison."""
from __future__ import annotations

from typing import Any

MAX_FIELDS = 12
MAX_VALUES_PER_FIELD = 4
MAX_FIELD_NAME_CHARS = 80
MAX_VALUE_CHARS = 240
MAX_QUOTE_CHARS = 500


def _normalise(value: str) -> str:
    return " ".join(value.casefold().split())


def build_structured_comparison(
    payload: dict[str, Any],
    evidence_by_url: dict[str, str],
) -> list[dict[str, Any]]:
    """Validate proposed values against exact text from pages opened this run."""
    fields = payload.get("fields")
    if not isinstance(fields, list) or not 1 <= len(fields) <= MAX_FIELDS:
        raise ValueError("Provide between 1 and 12 fields.")

    output: list[dict[str, Any]] = []
    seen_names: set[str] = set()
    for field in fields:
        if not isinstance(field, dict):
            raise ValueError("Each field must be an object.")
        name, values = field.get("name"), field.get("values")
        if not isinstance(name, str) or not name.strip() or len(name.strip()) > MAX_FIELD_NAME_CHARS:
            raise ValueError("Invalid field name.")
        clean_name = name.strip()
        name_key = _normalise(clean_name)
        if name_key in seen_names:
            raise ValueError("Duplicate field name.")
        seen_names.add(name_key)
        if not isinstance(values, list) or len(values) > MAX_VALUES_PER_FIELD:
            raise ValueError("Each field may contain at most four source values.")

        validated_values: list[dict[str, str]] = []
        seen_sources: set[str] = set()
        for item in values:
            if not isinstance(item, dict):
                raise ValueError("Each extracted value must be an object.")
            source_url, value, quote = item.get("source_url"), item.get("value"), item.get("evidence")
            if (
                not isinstance(source_url, str) or not isinstance(value, str)
                or not isinstance(quote, str) or not value.strip() or not quote.strip()
                or len(value.strip()) > MAX_VALUE_CHARS or len(quote.strip()) > MAX_QUOTE_CHARS
            ):
                raise ValueError("Invalid extracted value or evidence quote.")
            source_text = evidence_by_url.get(source_url)
            if source_text is None:
                raise ValueError("Extraction source was not opened in this run.")
            if source_url in seen_sources:
                raise ValueError("A field may use each source only once.")
            seen_sources.add(source_url)
            clean_value = value.strip()
            clean_quote = " ".join(quote.split())
            if _normalise(clean_quote) not in _normalise(source_text):
                raise ValueError("Evidence quote does not match the opened page.")
            if _normalise(clean_value) not in _normalise(clean_quote):
                raise ValueError("Extracted value is not present in its evidence quote.")
            validated_values.append({
                "source_url": source_url,
                "value": clean_value,
                "evidence": clean_quote,
            })

        distinct = {_normalise(item["value"]) for item in validated_values}
        status = "not_found" if not validated_values else "conflict" if len(distinct) > 1 else "consistent"
        output.append({"name": clean_name, "status": status, "values": validated_values})
    return output
