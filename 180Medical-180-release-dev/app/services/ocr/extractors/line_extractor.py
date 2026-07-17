"""Line-level extractor: one entry per detected line (legacy behavior).

Reads PP-OCRv5's parallel per-line arrays:
    rec_texts        list[str]              full line text
    rec_scores       list[float]            line confidence (0-1)
    dt_polys         list[ndarray (4,2)]    line polygon

Loose vertically (line polygons can wrap inter-line whitespace), useful as a
fallback when word-level data is missing or malformed.
"""
from __future__ import annotations

import json
import logging
import os
import tempfile
import uuid
from typing import Any, Dict, List

logger = logging.getLogger(__name__)


def _box_to_bbox(box) -> Dict[str, int]:
    """Convert a 4-point polygon (or 4-tuple rect) to {x, y, width, height}."""
    if box is None:
        return {"x": 0, "y": 0, "width": 0, "height": 0}
    pts = list(box)
    if len(pts) == 4 and all(isinstance(p, (int, float)) for p in pts):
        x1, y1, x2, y2 = pts
        return {"x": int(x1), "y": int(y1), "width": int(x2 - x1), "height": int(y2 - y1)}
    xs = [int(p[0]) for p in pts]
    ys = [int(p[1]) for p in pts]
    x0, y0 = min(xs), min(ys)
    x1, y1 = max(xs), max(ys)
    return {"x": x0, "y": y0, "width": x1 - x0, "height": y1 - y0}


def _safe_get(obj, key, default=None):
    val = getattr(obj, key, None)
    if val is None and hasattr(obj, "get"):
        val = obj.get(key, None)
    return val if val is not None else default


class LineLevelExtractor:
    """Emit one entry per detected text line."""

    requires_return_word_box: bool = False

    def extract(self, det_output: Any) -> List[Dict[str, Any]]:
        entries: List[Dict[str, Any]] = []
        for page_res in det_output:
            dt_polys = _safe_get(page_res, "dt_polys", [])
            rec_texts = _safe_get(page_res, "rec_texts", [])
            rec_scores = _safe_get(page_res, "rec_scores", [])

            # save_to_json fallback (some PaddleOCR result types hide fields here)
            if (not len(dt_polys) or not len(rec_texts)) and hasattr(page_res, "save_to_json"):
                try:
                    json_path = os.path.join(
                        tempfile.gettempdir(), f"_det_{uuid.uuid4().hex[:8]}.json"
                    )
                    page_res.save_to_json(save_path=json_path)
                    with open(json_path) as f:
                        data = json.load(f)
                    os.remove(json_path)
                    dt_polys = data.get("dt_polys", [])
                    rec_texts = data.get("rec_texts", [])
                    rec_scores = data.get("rec_scores", [])
                except Exception:
                    continue

            if not len(dt_polys) or not len(rec_texts):
                continue

            for idx, poly in enumerate(dt_polys):
                if idx >= len(rec_texts):
                    break
                text = rec_texts[idx]
                text = text.strip() if isinstance(text, str) else str(text).strip()
                if not text:
                    continue

                score = 0.9
                if rec_scores is not None and len(rec_scores) > idx:
                    try:
                        score = float(rec_scores[idx])
                    except (TypeError, ValueError):
                        pass

                poly_list = poly.tolist() if hasattr(poly, "tolist") else list(poly)
                entries.append({
                    "text": text,
                    "bbox": _box_to_bbox(poly_list),
                    "confidence": int(score * 100) if score <= 1.0 else int(score),
                })

        return entries
