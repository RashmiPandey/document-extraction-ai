"""Text normalization helpers used across OCR and highlighting flows."""

import html
import re
import unicodedata


def normalize_text_for_matching(text: str) -> str:
    """
    Canonical normalization for evidence/text matching.

    Steps:
    1. Decode HTML entities (&gt;, &lt;, &amp;, ...)
    2. Apply Unicode compatibility normalization (NFKC)
    3. Lowercase
    4. Replace punctuation/symbols with spaces
    5. Collapse whitespace
    """
    if not text:
        return ""

    normalized = html.unescape(text)
    normalized = unicodedata.normalize("NFKC", normalized)
    normalized = normalized.lower()
    normalized = re.sub(r"[^\w\s]", " ", normalized)
    return " ".join(normalized.split())

