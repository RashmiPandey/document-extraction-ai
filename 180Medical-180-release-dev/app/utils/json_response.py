"""
Shared helpers for extracting JSON payloads from LLM text responses.
"""


def extract_json_text(response_text: str) -> str:
    """
    Extract the most likely JSON object payload from raw LLM text.

    Handles:
    - Markdown code fences (```json ... ```, ``` ... ```)
    - Extra prose before/after JSON
    - Direct JSON body responses
    """
    cleaned = (response_text or "").strip()

    if "```json" in cleaned:
        start = cleaned.find("```json") + 7
        end = cleaned.find("```", start)
        cleaned = cleaned[start:end].strip() if end != -1 else cleaned[start:].strip()
    elif "```" in cleaned:
        start = cleaned.find("```") + 3
        end = cleaned.find("```", start)
        cleaned = cleaned[start:end].strip() if end != -1 else cleaned[start:].strip()

    first_brace = cleaned.find("{")
    last_brace = cleaned.rfind("}")
    if first_brace != -1 and last_brace != -1 and last_brace > first_brace:
        return cleaned[first_brace:last_brace + 1].strip()

    return cleaned

