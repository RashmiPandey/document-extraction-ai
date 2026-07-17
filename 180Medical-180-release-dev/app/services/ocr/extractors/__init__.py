"""Factory for OCR text extractors.

Pick the granularity at construction time via OCR_BBOX_GRANULARITY:
    "word"  -> WordLevelExtractor (default)  -- requires return_word_box=True
    "line"  -> LineLevelExtractor            -- legacy / fallback

Unknown values fall back to word with a warning so a typo doesn't silently
drop us to the line path.
"""
from __future__ import annotations

import logging

from app.services.ocr.extractors.base import TextExtractor
from app.services.ocr.extractors.line_extractor import LineLevelExtractor
from app.services.ocr.extractors.word_extractor import WordLevelExtractor

logger = logging.getLogger(__name__)


def get_text_extractor(name: str) -> TextExtractor:
    key = (name or "word").strip().lower()
    if key == "line":
        return LineLevelExtractor()
    if key == "word":
        return WordLevelExtractor()
    logger.warning(
        f"Unknown OCR_BBOX_GRANULARITY={name!r}; defaulting to 'word'"
    )
    return WordLevelExtractor()


__all__ = [
    "TextExtractor",
    "LineLevelExtractor",
    "WordLevelExtractor",
    "get_text_extractor",
]
