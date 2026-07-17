"""Word-level extractor: one entry per word using PP-OCRv5 return_word_box.

Reads PP-OCRv5's parallel per-line arrays plus per-word data:
    rec_texts        list[str]              full line text
    rec_scores       list[float]            line confidence (0-1)
    dt_polys         list[ndarray (4,2)]    line polygon (used for fallback)
    text_word        list[list[str]]        words per line
    text_word_boxes  list[ndarray (N,4)]    word rects [x1,y1,x2,y2] per line

Per-word boxes share the line's y-range but have tight per-word x-range,
which is what the highlight service's _get_tight_bbox_for_matches needs to
draw snug rects for a matched phrase. Per-word confidence is not exposed by
PP-OCRv5; the line's rec_score is broadcast to every word in the line.

If the word-level fields are missing or malformed for a page, falls back to
emitting one entry per line so the pipeline degrades rather than dropping
content.
"""
from __future__ import annotations

import json
import logging
import os
import tempfile
import uuid
from typing import Any, Dict, List

from app.services.ocr.extractors.line_extractor import _box_to_bbox, _safe_get

logger = logging.getLogger(__name__)


class WordLevelExtractor:
    """Emit one entry per word; fall back to line on malformed input."""

    requires_return_word_box: bool = True

    def extract(self, det_output: Any) -> List[Dict[str, Any]]:
        entries: List[Dict[str, Any]] = []

        for page_res in det_output:
            rec_texts = _safe_get(page_res, "rec_texts", [])
            rec_scores = _safe_get(page_res, "rec_scores", [])
            text_word = _safe_get(page_res, "text_word", [])
            text_word_boxes = _safe_get(page_res, "text_word_boxes", [])
            dt_polys = _safe_get(page_res, "dt_polys", [])

            # save_to_json fallback for result types that hide fields behind it
            if (not rec_texts and not text_word) and hasattr(page_res, "save_to_json"):
                try:
                    json_path = os.path.join(
                        tempfile.gettempdir(), f"_det_{uuid.uuid4().hex[:8]}.json"
                    )
                    page_res.save_to_json(save_path=json_path)
                    with open(json_path) as f:
                        data = json.load(f)
                    os.remove(json_path)
                    rec_texts = data.get("rec_texts", [])
                    rec_scores = data.get("rec_scores", [])
                    text_word = data.get("text_word", [])
                    text_word_boxes = data.get("text_word_boxes", [])
                    dt_polys = data.get("dt_polys", [])
                except Exception:
                    pass

            n_lines = len(rec_texts) if rec_texts else len(dt_polys)
            if not n_lines:
                continue

            word_level_ok = (
                text_word is not None
                and len(text_word) == n_lines
                and text_word_boxes is not None
                and len(text_word_boxes) == n_lines
            )

            for li in range(n_lines):
                line_score = 0.9
                if rec_scores is not None and li < len(rec_scores):
                    try:
                        line_score = float(rec_scores[li])
                    except (TypeError, ValueError):
                        pass
                conf_int = int(line_score * 100) if line_score <= 1.0 else int(line_score)

                if word_level_ok and len(text_word[li]) > 0:
                    words = text_word[li]
                    boxes = text_word_boxes[li]
                    n_w = min(len(words), len(boxes))
                    for wi in range(n_w):
                        word = words[wi]
                        if not isinstance(word, str):
                            word = str(word)
                        word = word.strip()
                        if not word:
                            continue
                        b = boxes[wi]
                        try:
                            x1, y1, x2, y2 = int(b[0]), int(b[1]), int(b[2]), int(b[3])
                        except (TypeError, ValueError, IndexError):
                            continue
                        if x2 <= x1 or y2 <= y1:
                            continue
                        entries.append({
                            "text": word,
                            "bbox": {"x": x1, "y": y1, "width": x2 - x1, "height": y2 - y1},
                            "confidence": conf_int,
                        })
                else:
                    # Fallback: one entry per line for this page
                    if li >= len(dt_polys):
                        continue
                    text = rec_texts[li] if li < len(rec_texts) else ""
                    if not isinstance(text, str):
                        text = str(text)
                    text = text.strip()
                    if not text:
                        continue
                    poly = dt_polys[li]
                    poly_list = poly.tolist() if hasattr(poly, "tolist") else list(poly)
                    entries.append({
                        "text": text,
                        "bbox": _box_to_bbox(poly_list),
                        "confidence": conf_int,
                    })

        return entries
