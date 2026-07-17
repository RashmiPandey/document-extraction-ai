"""
VL 1.5 Highlight Service — Evidence-based PDF highlighting using VL coordinates

This is a SEPARATE highlight service for PaddleOCR VL 1.5, independent from the
existing highlight_service.py (which uses word-level pixel bboxes for Tesseract/Paddle).

Key differences from highlight_service.py:
  - VL gives LINE-LEVEL 0-999 normalized coords (not word-level pixel bboxes)
  - Coordinates scale directly to PDF: LOC × pdf_page_size / 999
  - Uses pypdf annotations for highlighting (same as Tesseract/Paddle)
  - Fuzzy matching operates on concatenated page text, not sliding word windows
  - No word-level tight bbox matching (VL has no word-level coords)

Used when OCR_PROVIDER=paddle_vl
"""
import os
import hashlib
import colorsys
import logging
from typing import Dict, List, Tuple, Any, Optional

from pypdf import PdfReader, PdfWriter
from pypdf.generic import (
    RectangleObject, ArrayObject, FloatObject,
    NameObject, DictionaryObject
)
from rapidfuzz import fuzz
from app.utils.color_utils import hex_to_rgba_tuple
from app.utils.text_utils import normalize_text_for_matching

logger = logging.getLogger(__name__)

# 0-999 normalized grid used by VL 1.5
COORD_GRID = 999

# Fuzzy match threshold (90%)
FUZZY_THRESHOLD = 90


class HighlightServiceVL:
    """Highlight service for PaddleOCR VL 1.5 output"""

    def __init__(self):
        """Initialize VL highlight service"""
        self.fuzzy_threshold = FUZZY_THRESHOLD
        logger.info("VL Highlight service initialized (using pypdf annotations + direct LOC scaling)")

    # ── Color Generation (same logic as highlight_service.py) ────────

    def generate_color_for_field(self, field_name: str, opacity: float = 0.3) -> Tuple[float, float, float, float]:
        """Generate unique color for a field name."""
        predefined_colors = {
            'diagnosis': (0.0, 0.0, 1.0, 0.3),
            'frequency': (0.0, 0.8, 1.0, 0.3),
            'frequency of catheterization': (0.0, 0.8, 1.0, 0.3),
            'permanency': (1.0, 0.0, 1.0, 0.3),
            'catheter type': (0.0, 0.8, 0.0, 0.3),
            'coude justification': (1.0, 1.0, 0.0, 0.3),
            'follow-up': (1.0, 0.5, 0.0, 0.3),
        }

        field_lower = field_name.lower().strip()
        field_slug = field_lower.replace('_', ' ')

        if field_lower in predefined_colors:
            return predefined_colors[field_lower]
        if field_slug in predefined_colors:
            return predefined_colors[field_slug]

        # Dynamic generation
        hash_val = int(hashlib.md5(field_name.encode()).hexdigest()[:8], 16)
        hue = (hash_val % 360) / 360.0
        r, g, b = colorsys.hsv_to_rgb(hue, 0.4, 0.95)
        return (r, g, b, 0.3)

    # ── Fuzzy Matching ──────────────────────────────────────────────

    def _normalize_for_match(self, text: str) -> str:
        """
        Canonical text normalization for evidence matching.
        Delegates to shared utility used by all highlight services to keep
        matching behavior consistent across OCR providers.
        """
        return normalize_text_for_matching(text)

    def _find_matching_blocks(
        self,
        evidence_text: str,
        blocks: List[Dict],
        threshold: int = None
    ) -> List[Tuple[Dict, int]]:
        """
        Find which OCR blocks on a page match the evidence text as a FULL line.

        Approach:
          1. Build concatenated page text from all blocks, tracking char→block mapping
          2. Slide evidence_text across the concatenated text
          3. Find best fuzzy match position
          4. Return the blocks that overlap with the match

        Args:
            evidence_text: The evidence text to search for
            blocks: List of OCR blocks on the page [{text, coords, confidence}]
            threshold: Fuzzy match threshold (default: self.fuzzy_threshold)

        Returns:
            List of (block, score) tuples for matching blocks
        """
        if threshold is None:
            threshold = self.fuzzy_threshold

        if not blocks or not evidence_text.strip():
            return []

        normalized_evidence = self._normalize_for_match(evidence_text)
        if not normalized_evidence:
            return []

        # Build normalized concatenated text with char→block index mapping
        concat_text = ""
        char_to_block = []

        for idx, block in enumerate(blocks):
            text = self._normalize_for_match(block.get("text", ""))
            if not text:
                continue
            if concat_text:
                concat_text += " "
                char_to_block.append(idx)
            concat_text += text
            char_to_block.extend([idx] * len(text))

        if not concat_text:
            return []

        # Try exact substring match first
        pos = concat_text.find(normalized_evidence)
        if pos != -1:
            end_pos = min(pos + len(normalized_evidence), len(char_to_block))
            matched_indices = set(char_to_block[pos:end_pos])
            return [(blocks[i], 100) for i in sorted(matched_indices)]

        # Fuzzy sliding window
        window_size = len(normalized_evidence)

        if window_size > len(concat_text):
            score = int(fuzz.ratio(normalized_evidence, concat_text))
            if score >= threshold:
                return [(b, score) for b in blocks]
            return []

        best_score = 0
        best_pos = -1

        # Slide window with some tolerance on size (±10%)
        for size_offset in [0, -int(window_size * 0.1), int(window_size * 0.1)]:
            ws = window_size + size_offset
            if ws <= 0 or ws > len(concat_text):
                continue
            for i in range(len(concat_text) - ws + 1):
                window = concat_text[i:i + ws]
                score = int(fuzz.ratio(normalized_evidence, window))
                if score > best_score:
                    best_score = score
                    best_pos = i

        if best_score >= threshold and best_pos >= 0:
            match_end = min(best_pos + window_size, len(char_to_block))
            matched_indices = set(char_to_block[best_pos:match_end])
            return [(blocks[i], best_score) for i in sorted(matched_indices)]

        return []

    # ── Annotation Creation (same pattern as highlight_service.py) ──

    def _create_highlight_annotation(
        self,
        rect: RectangleObject,
        color: Tuple[float, float, float, float]
    ) -> DictionaryObject:
        """
        Create a highlight annotation for pypdf.
        Same approach as highlight_service.py create_highlight_annotation().
        """
        annotation = DictionaryObject()
        annotation.update({
            NameObject("/Type"): NameObject("/Annot"),
            NameObject("/Subtype"): NameObject("/Highlight"),
            NameObject("/Rect"): rect,
            NameObject("/C"): ArrayObject([
                FloatObject(color[0]), FloatObject(color[1]), FloatObject(color[2])
            ]),
            NameObject("/CA"): FloatObject(color[3]),
            NameObject("/BM"): NameObject("/Multiply"),
            NameObject("/QuadPoints"): ArrayObject([
                FloatObject(rect[0]), FloatObject(rect[3]),
                FloatObject(rect[2]), FloatObject(rect[3]),
                FloatObject(rect[0]), FloatObject(rect[1]),
                FloatObject(rect[2]), FloatObject(rect[1])
            ]),
        })
        return annotation

    # ── Core Drawing ────────────────────────────────────────────────

    def _draw_highlight(
        self,
        page,
        coords: List[int],
        color: Tuple[float, float, float, float],
        page_width: float,
        page_height: float
    ) -> List[float]:
        """
        Add a highlight annotation on a PDF page using VL 0-999 coords.

        Args:
            page: pypdf page object
            coords: [x1,y1,x2,y2,x3,y3,x4,y4] on 0-999 grid
            color: (r, g, b, opacity) tuple
            page_width: PDF page width in points
            page_height: PDF page height in points

        Returns:
            PDF-space bbox [x0, y0, x1, y1] for coordinate collection
        """
        # Scale 0-999 coords to PDF points
        xs = [coords[i] * page_width / COORD_GRID for i in range(0, 8, 2)]
        ys_raw = [coords[i] * page_height / COORD_GRID for i in range(1, 8, 2)]

        # PDF coordinate system: origin at bottom-left, Y increases upward
        # VL coordinate system: origin at top-left, Y increases downward
        # Convert: pdf_y = page_height - vl_y
        ys = [page_height - y for y in ys_raw]

        x0, x1 = min(xs), max(xs)
        y0, y1 = min(ys), max(ys)

        rect = RectangleObject([x0, y0, x1, y1])
        annotation = self._create_highlight_annotation(rect, color)

        # Add annotation to page (same pattern as highlight_service.py)
        if "/Annots" in page:
            page["/Annots"].append(annotation)
        else:
            page[NameObject("/Annots")] = ArrayObject([annotation])

        return [round(x0, 1), round(y0, 1), round(x1, 1), round(y1, 1)]

    # ── Main Entry Point ────────────────────────────────────────────

    def highlight_document(
        self,
        pdf_path: str,
        extracted_data: Dict,
        ocr_results: List[Dict],
        output_path: str,
        source_notes: Dict[str, str] = None,
        field_coordinates: Dict[str, Any] = None,
        current_pages: List[int] = None,
        strict_page_only: bool = False,
        category_colors: Dict[str, str] = None
    ) -> Tuple[str, Dict, Dict]:
        """
        Main highlighting function for VL 1.5 — highlights evidence in PDF.

        Uses the same interface as highlight_service.py but different internal logic:
        - Fuzzy matches full evidence lines against concatenated OCR text
        - Scales 0-999 coords directly to PDF points
        - Uses pypdf annotations (same as Tesseract/Paddle highlighting)

        Args:
            pdf_path: Path to original PDF
            extracted_data: Dictionary of extracted field values
            ocr_results: OCR data from paddle_vl_service (with 'coords' in words)
            output_path: Where to save highlighted PDF
            source_notes: (unused, kept for interface compatibility)
            field_coordinates: Evidence items per category from extraction/evidence agent
            current_pages: (unused for VL, evidence comes with page_number)
            strict_page_only: If True, only highlight on exact evidence page

        Returns:
            Tuple of (output_path, coordinates_collected, colors_collected)
        """
        if not os.path.exists(pdf_path):
            raise FileNotFoundError(f"PDF not found: {pdf_path}")

        field_coordinates = field_coordinates or {}

        logger.info("=" * 80)
        logger.info("VL HIGHLIGHT SERVICE: Starting document highlighting")
        logger.info("=" * 80)
        logger.info(f"PDF Path: {pdf_path}")
        logger.info(f"Fields: {len(extracted_data)}, Evidence categories: {len(field_coordinates)}")

        # Build page OCR blocks map: {page_number: [blocks]}
        page_blocks_map = {}
        for page_data in ocr_results:
            page_num = page_data["page_number"]
            page_blocks_map[page_num] = page_data.get("words", [])

        try:
            reader = PdfReader(pdf_path)
            writer = PdfWriter()
            writer.append_pages_from_reader(reader)

            total_highlights = 0
            coordinates_collected = {}
            colors_collected = {}

            # Process each field/category
            for field_name, field_value in extracted_data.items():
                if not field_value:
                    continue

                # Get evidence items for this category
                pre_extracted = field_coordinates.get(field_name)
                if not pre_extracted or not isinstance(pre_extracted, list):
                    logger.info(f"  [VL-HIGHLIGHT] No evidence for '{field_name}' — skipping")
                    continue

                hex_color = category_colors.get(field_name) if category_colors else None
                if hex_color:
                    color = hex_to_rgba_tuple(hex_color, opacity=0.4) or self.generate_color_for_field(field_name)
                else:
                    color = self.generate_color_for_field(field_name)

                if field_name not in colors_collected:
                    if hex_color:
                        colors_collected[field_name] = hex_color
                    else:
                        colors_collected[field_name] = (
                            f"rgba({int(color[0]*255)}, {int(color[1]*255)}, "
                            f"{int(color[2]*255)}, {color[3]})"
                        )

                field_highlights = 0
                highlighted_rects = set()  # Deduplication

                for evidence_item in pre_extracted:
                    evidence_text = evidence_item.get("evidence_text", "")
                    evidence_page = evidence_item.get("page_number", 1)
                    evidence_section = evidence_item.get("section", "")
                    evidence_value = evidence_item.get("value", "")

                    if not evidence_text:
                        continue

                    # Get blocks for this page
                    blocks = page_blocks_map.get(evidence_page, [])
                    if not blocks:
                        logger.warning(
                            f"  [VL-HIGHLIGHT] No OCR blocks on page {evidence_page} "
                            f"for evidence: '{evidence_text[:50]}'"
                        )
                        continue

                    # Fuzzy match evidence against concatenated page text
                    matched = self._find_matching_blocks(evidence_text, blocks)

                    if not matched:
                        logger.warning(
                            f"  [VL-HIGHLIGHT] No match for '{evidence_text[:60]}' "
                            f"on page {evidence_page}"
                        )
                        continue

                    best_score = max(s for _, s in matched)
                    logger.info(
                        f"  [VL-HIGHLIGHT] '{field_name}' page {evidence_page}: "
                        f"{len(matched)} blocks matched ({best_score}%)"
                    )

                    # Draw highlights for matched blocks
                    page_idx = evidence_page - 1
                    if page_idx >= len(writer.pages):
                        continue

                    page = writer.pages[page_idx]
                    page_width = float(page.mediabox.width)
                    page_height = float(page.mediabox.height)

                    for block, score in matched:
                        coords = block.get("coords")
                        if not coords or len(coords) < 8:
                            continue

                        # Deduplicate
                        rect_key = (evidence_page, tuple(coords))
                        if rect_key in highlighted_rects:
                            continue
                        highlighted_rects.add(rect_key)

                        # Draw and collect PDF-space bbox
                        pdf_bbox = self._draw_highlight(
                            page, coords, color, page_width, page_height
                        )

                        total_highlights += 1
                        field_highlights += 1

                        # Collect coordinates for JSON output
                        if field_name not in coordinates_collected:
                            coordinates_collected[field_name] = []
                        coordinates_collected[field_name].append({
                            "value": evidence_value,
                            "page": evidence_page,
                            "evidence_text": evidence_text,
                            "section": evidence_section,
                            "bbox": pdf_bbox
                        })

                if field_highlights > 0:
                    logger.info(
                        f"  [VL-HIGHLIGHT] '{field_name}': {field_highlights} highlights applied"
                    )

            # Save highlighted PDF
            with open(output_path, "wb") as f:
                writer.write(f)

            # Verification report
            logger.info("=" * 60)
            logger.info("VL HIGHLIGHT VERIFICATION REPORT")
            logger.info("=" * 60)
            for field_name, coords in coordinates_collected.items():
                logger.info(f"  {field_name}: {len(coords)} highlights")
            logger.info(f"TOTAL: {total_highlights} highlights applied")
            logger.info("=" * 60)

            return output_path, coordinates_collected, colors_collected

        except Exception as e:
            logger.error(f"[VL-HIGHLIGHT] Failed to highlight PDF: {str(e)}")
            raise


# Singleton instance
highlight_service_vl = HighlightServiceVL()
