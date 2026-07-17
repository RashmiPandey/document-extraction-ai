"""Helpers for parsing and normalizing template selections."""
from __future__ import annotations

import json
from typing import Any, List


def parse_template_ids(raw_value: Any) -> List[int]:
    """
    Parse a template selection payload into ordered unique integer template IDs.

    Accepted input examples:
    - 11
    - "11"
    - "11,12,13"
    - [11, "12", "13"]
    - "[11, 12, 13]"
    """
    if raw_value is None:
        return []

    parsed_values: List[Any]
    if isinstance(raw_value, list):
        parsed_values = list(raw_value)
    elif isinstance(raw_value, (int, float)):
        parsed_values = [int(raw_value)]
    elif isinstance(raw_value, str):
        value = raw_value.strip()
        if not value:
            return []
        if value.startswith("[") and value.endswith("]"):
            try:
                json_loaded = json.loads(value)
                if isinstance(json_loaded, list):
                    parsed_values = json_loaded
                else:
                    parsed_values = [json_loaded]
            except json.JSONDecodeError:
                parsed_values = [value]
        else:
            parsed_values = [part.strip() for part in value.split(",") if part.strip()]
    else:
        parsed_values = [raw_value]

    ordered_unique: List[int] = []
    seen = set()
    for item in parsed_values:
        try:
            template_id = int(str(item).strip())
        except Exception as exc:
            raise ValueError(f"Invalid template id value: {item}") from exc
        if template_id <= 0:
            raise ValueError(f"Template ID must be positive: {template_id}")
        if template_id not in seen:
            seen.add(template_id)
            ordered_unique.append(template_id)
    return ordered_unique


def ensure_template_ids(
    primary_template_id: int | None,
    template_ids_raw: Any = None,
) -> List[int]:
    """
    Build final template list with backward compatibility.

    Priority:
    1. template_ids_raw when provided and valid
    2. fallback to primary_template_id
    """
    parsed = parse_template_ids(template_ids_raw)
    if parsed:
        return parsed
    if primary_template_id is None:
        return []
    return [int(primary_template_id)]
