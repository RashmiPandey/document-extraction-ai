"""Text extractor adapters for OCR pipelines.

Strategies that turn raw OCR engine output (e.g. PP-OCRv5 det_output) into
the per-entry list the rest of the pipeline consumes:

    [{text: str, bbox: {x, y, width, height}, confidence: int (0-100)}, ...]

The granularity (one entry per line vs one per word) is determined by the
implementation. The `requires_return_word_box` flag tells the OCR service
whether the underlying PaddleOCR pipeline needs to be initialized with
return_word_box=True.

This is intentionally a small, single-responsibility seam. Other sub-features
of the paddle pipeline (layout routing, VL fallback threshold, rasterization)
remain inline in PaddleOCRService until there is a second concrete reason to
refactor them.
"""
from typing import Any, Dict, List, Protocol, runtime_checkable


@runtime_checkable
class TextExtractor(Protocol):
    """Pulls per-entry text + bbox + confidence from a raw OCR engine output."""

    requires_return_word_box: bool

    def extract(self, det_output: Any) -> List[Dict[str, Any]]:
        ...
