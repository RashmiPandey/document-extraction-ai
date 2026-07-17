"""
PaddleOCR Service — Hybrid routing pipeline.

Architecture:
  PP-DocLayoutV2 (GPU) classifies every region on the page, then routes:
    - text / title / header / footer  ->  PP-OCRv5 (GPU, word-level bboxes)
    - table / chart / formula         ->  PaddleOCR-VL (vLLM, semantic understanding)

  Page Image
      |
      v
  PP-DocLayoutV2  --  layout detection + reading order  (~100ms GPU)
      |
      +- text regions ----> PP-OCRv5 (GPU)   ~200ms   native word bboxes
      |                     confidence: per-word rec_scores
      |
      +- complex regions -> PaddleOCR-VL     ~2-5s    only when needed
      |                     direct vLLM with logprobs=True
      |                     confidence: exp(mean(token logprob)) per block
      |
      v
  Merge by block_order -> {text, words, confidence, image_dimensions}

VL recognition uses direct vLLM chat completions with logprobs (NOT the
PaddleOCRVL python wrapper) so we get per-block confidence in-band and
avoid loading a duplicate PP-DocLayoutV2 inside the PaddleOCRVL pipeline.
"""
import base64
import json
import logging
import math
import os
import re
import tempfile
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
from typing import Dict, List, Tuple

from openai import OpenAI
from pdf2image import convert_from_path
from PIL import Image

logger = logging.getLogger(__name__)

# 0-999 normalized grid used by VL 1.5
_VL_COORD_GRID = 999
_VL_LOC_TOKEN_RE = re.compile(r"<\|LOC_(\d+)\|>")

# ---------------------------------------------------------------------------
# Region label routing
# ---------------------------------------------------------------------------
_TEXT_LABELS = frozenset({
    "text", "paragraph_title", "doc_title", "header", "footer",
    "page_number", "footnote", "reference", "sidebar", "abstract",
    "table_title", "chart_title", "figure_title", "image_caption",
})
_COMPLEX_LABELS = frozenset({
    "table", "chart", "formula", "algorithm",
})

# ---------------------------------------------------------------------------
# Bbox converters
# ---------------------------------------------------------------------------

def _polygon_to_bbox(polygon) -> Dict[str, int]:
    """Convert PaddleOCR polygon [[x1,y1],...,[x4,y4]] to {x, y, width, height}."""
    xs = [p[0] for p in polygon]
    ys = [p[1] for p in polygon]
    return {
        "x": int(min(xs)),
        "y": int(min(ys)),
        "width": int(max(xs) - min(xs)),
        "height": int(max(ys) - min(ys)),
    }


def _xyxy_to_bbox(box) -> Dict[str, int]:
    """Convert [x1, y1, x2, y2] to {x, y, width, height}."""
    x1, y1, x2, y2 = [int(v) for v in box[:4]]
    return {"x": x1, "y": y1, "width": x2 - x1, "height": y2 - y1}


def _box_to_bbox(box) -> Dict[str, int]:
    """Convert any box format to {x, y, width, height}."""
    if isinstance(box, dict):
        return box
    if box is None or (hasattr(box, '__len__') and len(box) == 0):
        return {"x": 0, "y": 0, "width": 0, "height": 0}
    first = box[0]
    if isinstance(first, (list, tuple)) or (hasattr(first, '__len__') and not isinstance(first, str)):
        return _polygon_to_bbox(box)
    return _xyxy_to_bbox(box)


# ---------------------------------------------------------------------------
# Service
# ---------------------------------------------------------------------------

class PaddleOCRService:
    """Hybrid OCR: PP-DocLayoutV2 routing + PP-OCRv5 words + VL for complex regions."""

    def __init__(self):
        from app.core.config import settings

        self.image_format = "PNG"
        self.max_workers = settings.ocr_max_workers
        # Page-level concurrency for the per-document ThreadPoolExecutor.
        # Reuses VL_PARALLEL_PAGES because that's the existing knob on stg/prod
        # for controlling vLLM in-flight requests; the hybrid only hits vLLM
        # for complex regions, so this caps the worst-case fan-out.
        self.vllm_concurrency = max(1, settings.vl_parallel_pages)
        self.dpi = settings.ocr_dpi
        self.vllm_url = settings.vl_api_url
        self.vllm_model = settings.vl_model_name
        self.vllm_api_key = settings.vl_api_key
        self.vllm_max_tokens = settings.vl_max_tokens
        self.fallback_threshold = settings.ocr_v5_text_fallback_threshold

        # Pluggable bbox granularity (line vs word) -- see app/services/ocr/extractors
        from app.services.ocr.extractors import get_text_extractor
        self.extractor = get_text_extractor(settings.ocr_bbox_granularity)
        logger.info(
            f"OCR text extractor: {type(self.extractor).__name__} "
            f"(granularity={settings.ocr_bbox_granularity}, "
            f"return_word_box={self.extractor.requires_return_word_box})"
        )

        # Three lazy-init resources with thread-safe guards
        self._layout_model = None       # PP-DocLayoutV2 -- layout classification (GPU)
        self._layout_lock = threading.Lock()
        self._det_pipeline = None       # PP-OCRv5 -- word-level bboxes (GPU)
        self._det_lock = threading.Lock()
        self._vl_client = None          # OpenAI client -> vLLM (PaddleOCR-VL)
        self._vl_lock = threading.Lock()

        mode = "hybrid (VL for complex)" if self.vllm_url else "OCRv5-only"
        logger.info(
            f"PaddleOCR Service initialized (mode={mode}, DPI={self.dpi}, "
            f"page_concurrency={self.vllm_concurrency}, vl_url={self.vllm_url or 'disabled'})"
        )

    # ------------------------------------------------------------------
    # Pipeline loaders
    # ------------------------------------------------------------------

    def _get_layout_model(self):
        """PP-DocLayoutV2 standalone -- layout detection + region classification."""
        if self._layout_model is not None:
            return self._layout_model
        with self._layout_lock:
            if self._layout_model is None:
                from paddlex import create_model

                self._layout_model = create_model(model_name="PP-DocLayoutV2")
                logger.info("PP-DocLayoutV2 layout model loaded (GPU)")
        return self._layout_model

    def _get_det_pipeline(self):
        """PP-OCRv5 detection pipeline.

        return_word_box is set based on the chosen text extractor: WordLevel
        needs it to populate page_res.text_word / text_word_boxes; LineLevel
        ignores those fields entirely and reads dt_polys + rec_texts.
        """
        if self._det_pipeline is not None:
            return self._det_pipeline
        with self._det_lock:
            if self._det_pipeline is None:
                from paddleocr import PaddleOCR

                self._det_pipeline = PaddleOCR(
                    lang="en",
                    device="gpu",
                    return_word_box=self.extractor.requires_return_word_box,
                    # UVDoc unwarping geometrically corrects perspective in
                    # photographed documents; on flat fax scans it instead
                    # warps coordinates ~50pt by the bottom of the page,
                    # which makes highlight rects drift below the matched
                    # text. Coords stay aligned with the original rendering
                    # only when this is off. Verified end-to-end on Austin
                    # Notes p5 with overlay.
                    use_doc_unwarping=False,
                    use_doc_orientation_classify=False,
                )
                granularity = "word" if self.extractor.requires_return_word_box else "line"
                logger.info(f"PP-OCRv5 pipeline loaded (GPU, {granularity}-level bboxes)")
        return self._det_pipeline

    def _get_vl_client(self) -> OpenAI:
        """OpenAI-compatible client pointing at the vLLM PaddleOCR-VL endpoint.

        We talk to vLLM directly (instead of via the PaddleOCRVL python wrapper)
        so we can request logprobs and derive per-block confidence in-band, and
        so we don't load a duplicate PP-DocLayoutV2 inside the wrapper.
        """
        if self._vl_client is not None:
            return self._vl_client
        with self._vl_lock:
            if self._vl_client is None:
                self._vl_client = OpenAI(
                    api_key=self.vllm_api_key or "EMPTY",
                    base_url=self.vllm_url,
                    timeout=600,
                )
                logger.info(f"VL vLLM client initialized (url={self.vllm_url}, model={self.vllm_model})")
        return self._vl_client

    # ------------------------------------------------------------------
    # Public API -- matches OCRService contract
    # ------------------------------------------------------------------

    def extract_text_from_pdf(self, pdf_path: str) -> List[Dict]:
        if not os.path.exists(pdf_path):
            raise FileNotFoundError(f"PDF file not found: {pdf_path}")

        work_dir = os.path.dirname(os.path.abspath(pdf_path))

        logger.info(f"Starting PaddleOCR extraction for: {pdf_path}")
        images = self._convert_pdf_parallel(pdf_path)
        logger.info(f"PDF converted to {len(images)} page images")

        concurrency = min(len(images), self.vllm_concurrency)

        def _process_and_log(args):
            page_num, image = args
            t0 = time.perf_counter()
            result = self._process_page(image, page_num, work_dir)
            elapsed_ms = int((time.perf_counter() - t0) * 1000)
            route = result.get("_route", "text-only")
            logger.info(
                f"Page {page_num} [{route}] {elapsed_ms}ms: "
                f"{len(result['text'])} chars, {len(result['words'])} words"
            )
            return result

        with ThreadPoolExecutor(max_workers=concurrency) as pool:
            results = list(pool.map(_process_and_log, enumerate(images, start=1)))

        return results

    def _convert_pdf_parallel(self, pdf_path: str) -> List[Image.Image]:
        """Convert PDF to images using parallel page-range rendering."""
        from pdf2image import pdfinfo_from_path

        info = pdfinfo_from_path(pdf_path)
        total_pages = info["Pages"]

        if total_pages <= 4:
            return convert_from_path(pdf_path, dpi=self.dpi, fmt=self.image_format, use_cropbox=True)

        num_chunks = min(self.max_workers, total_pages)
        chunk_size = (total_pages + num_chunks - 1) // num_chunks
        ranges = []
        for i in range(0, total_pages, chunk_size):
            start = i + 1
            end = min(i + chunk_size, total_pages)
            ranges.append((start, end))

        def _convert_range(page_range):
            start, end = page_range
            return convert_from_path(
                pdf_path, dpi=self.dpi, fmt=self.image_format,
                first_page=start, last_page=end, thread_count=2,
                use_cropbox=True,
            )

        with ThreadPoolExecutor(max_workers=num_chunks) as pool:
            chunk_results = list(pool.map(_convert_range, ranges))

        return [img for chunk in chunk_results for img in chunk]

    def extract_text_from_pdf_parallel(self, pdf_path: str) -> List[Dict]:
        return self.extract_text_from_pdf(pdf_path)

    def extract_text_from_image_file(self, image_path: str) -> Tuple[str, float]:
        if not os.path.exists(image_path):
            raise FileNotFoundError(f"Image file not found: {image_path}")
        image = Image.open(image_path)
        work_dir = os.path.dirname(os.path.abspath(image_path))
        result = self._process_page(image, 1, work_dir)
        return result["text"], result["confidence"]

    def get_page_confidence(self, image: Image.Image, pipeline=None) -> float:
        """Return page confidence (0-100) for compatibility with VL confidence backends.

        The optional ``pipeline`` parameter is accepted for backward compatibility
        with older callers and is intentionally ignored by this implementation.
        """
        image_filename = f"_ocr_conf_{uuid.uuid4().hex[:8]}.png"
        image_path = os.path.join(tempfile.gettempdir(), image_filename)
        image.save(image_path, format="PNG")
        try:
            words = self._detect_words(image_path)
            if not words:
                return 0.0
            avg_conf = sum(w.get("confidence", 0) for w in words) / len(words)
            return round(float(avg_conf), 2)
        finally:
            try:
                os.remove(image_path)
            except OSError:
                pass

    # ------------------------------------------------------------------
    # Core: hybrid routing per page
    # ------------------------------------------------------------------

    def _process_page(self, image: Image.Image, page_number: int, work_dir: str = "") -> Dict:
        """Hybrid pipeline: layout route -> OCRv5 (text) / VL (complex).

        1. PP-DocLayoutV2 -- classify regions + reading order
        2. PP-OCRv5 -- word-level bboxes for entire page (always)
        3. PaddleOCR-VL -- only for complex region crops (tables/charts/formulas)
        4. Merge: OCRv5 words + reading-order text (VL text for complex regions)
        """
        image_filename = f"_ocr_page_{page_number}_{uuid.uuid4().hex[:8]}.png"
        image_path = os.path.join(work_dir, image_filename) if work_dir else f"/tmp/{image_filename}"
        image.save(image_path, format="PNG")

        try:
            # Step 1: Layout detection -- classify regions
            layout_regions = self._detect_layout(image_path)

            # Step 2: PP-OCRv5 -- word-level bboxes for full page
            words = self._detect_words(image_path)

            # Step 3: Route complex regions to VL (always)
            complex_regions = [r for r in layout_regions if r["label"] in _COMPLEX_LABELS]

            # Step 3b: Quality fallback — if a TEXT region's PP-OCRv5 confidence
            # is below settings.ocr_v5_text_fallback_threshold, also send it to VL.
            # Same VL pipeline; assembly already prefers vl_texts[order] over OCRv5
            # words for any region whose order shows up in vl_results.
            fallback_threshold = self.fallback_threshold
            fallback_text_regions: List[Dict] = []
            if fallback_threshold > 0 and self.vllm_url:
                for r in layout_regions:
                    if r["label"] in _COMPLEX_LABELS:
                        continue
                    region_words_text, idx_set = self._words_in_region(words, r["bbox"])
                    if not idx_set:
                        continue
                    region_confs = [words[i]["confidence"] for i in idx_set]
                    region_avg = sum(region_confs) / len(region_confs)
                    if region_avg < fallback_threshold:
                        logger.info(
                            f"OCRv5 fallback: region order={r.get('order')} label={r['label']} "
                            f"avg_conf={region_avg:.1f} < {fallback_threshold} -> VL"
                        )
                        fallback_text_regions.append(r)

            regions_for_vl = complex_regions + fallback_text_regions
            vl_results: Dict[int, Dict] = {}
            if regions_for_vl and self.vllm_url:
                vl_results = self._recognize_complex_regions(image, work_dir, regions_for_vl)

            # Build a human-readable route tag: complex labels + fallback count
            route_parts = [r["label"] for r in complex_regions]
            if fallback_text_regions:
                route_parts.append(f"text-fallback({len(fallback_text_regions)})")
            route = "text-only" if not route_parts else f"VL({','.join(route_parts)})"

            # vl_texts: order -> str  (back-compat shape consumed by _assemble_page_text)
            vl_texts = {order: payload["text"] for order, payload in vl_results.items()}

            # Step 4: Assemble page text in reading order
            page_text = self._assemble_page_text(layout_regions, words, vl_texts)

            # Page confidence: weighted blend of OCRv5 word scores and VL block scores.
            # OCRv5 words come from the text regions, VL blocks from the complex regions.
            ocrv5_confs = [w["confidence"] for w in words]
            vl_block_confs = [
                b["confidence"]
                for payload in vl_results.values()
                for b in payload.get("blocks", [])
            ]
            all_confs = ocrv5_confs + vl_block_confs
            avg_conf = sum(all_confs) / len(all_confs) if all_confs else 0.0

            return {
                "page_number": page_number,
                "text": page_text,
                "confidence": round(avg_conf, 2),
                "words": words,
                "image_dimensions": {"width": image.width, "height": image.height},
                "_route": route,
            }
        finally:
            try:
                os.remove(image_path)
            except OSError:
                pass

    # ------------------------------------------------------------------
    # Step 1: Layout detection
    # ------------------------------------------------------------------

    def _detect_layout(self, image_path: str) -> List[Dict]:
        """Run PP-DocLayoutV2 to get labeled regions with reading order."""
        model = self._get_layout_model()
        output = model.predict(input=image_path)

        regions = []
        for res in output:
            parsed = self._parse_layout_result(res)
            regions.extend(parsed)

        # Sort by reading order (top-to-bottom, left-to-right fallback)
        regions.sort(key=lambda r: (r.get("order", 0), r["bbox"]["y"], r["bbox"]["x"]))
        return regions

    def _parse_layout_result(self, res) -> List[Dict]:
        """Parse PP-DocLayoutV2 result into list of {label, bbox, score, order}."""
        regions: List[Dict] = []

        # Try save_to_json
        try:
            json_path = os.path.join(
                tempfile.gettempdir(),
                f"_layout_{uuid.uuid4().hex[:8]}.json",
            )
            res.save_to_json(save_path=json_path)
            with open(json_path) as f:
                data = json.load(f)
            os.remove(json_path)

            # PaddleX layout output: {"result": {"boxes": [...]}} or {"boxes": [...]}
            boxes = []
            if isinstance(data, dict):
                if "result" in data and isinstance(data["result"], dict):
                    boxes = data["result"].get("boxes", [])
                else:
                    boxes = data.get("boxes", [])
            elif isinstance(data, list):
                boxes = data

            for idx, box in enumerate(boxes):
                if isinstance(box, dict):
                    label = box.get("label", box.get("cls_name", "text"))
                    coord = box.get("coordinate", box.get("bbox", []))
                    score = float(box.get("score", box.get("confidence", 0.9)))
                    regions.append({
                        "label": label.lower(),
                        "bbox": _box_to_bbox(coord),
                        "score": score,
                        "order": idx,
                    })
            if regions:
                return regions
        except Exception as e:
            logger.debug(f"Layout save_to_json failed: {e}")

        # Fallback: direct attribute access
        try:
            boxes = getattr(res, "boxes", None)
            if boxes is not None and len(boxes) > 0:
                for idx, box in enumerate(boxes):
                    label = getattr(box, "label", "text") if hasattr(box, "label") else box.get("label", "text")
                    coord = getattr(box, "coordinate", []) if hasattr(box, "coordinate") else box.get("coordinate", [])
                    score = float(getattr(box, "score", 0.9) if hasattr(box, "score") else box.get("score", 0.9))
                    regions.append({
                        "label": str(label).lower(),
                        "bbox": _box_to_bbox(coord),
                        "score": score,
                        "order": idx,
                    })
                return regions
        except Exception as e:
            logger.debug(f"Layout attribute access failed: {e}")

        logger.warning(f"Could not parse layout result: {type(res)}")
        return regions

    # ------------------------------------------------------------------
    # Step 2: Word-level detection (PP-OCRv5)
    # ------------------------------------------------------------------

    def _detect_words(self, image_path: str) -> List[Dict]:
        """Run PP-OCRv5 on full page; return per-entry text + bbox + confidence.

        Granularity (one entry per word vs per line) is determined by the
        configured extractor. The output field is still called "words" to
        preserve the downstream contract with the highlight service.
        """
        det = self._get_det_pipeline()
        det_output = det.predict(image_path)
        return self.extractor.extract(det_output)

    def _recognize_complex_regions(
        self, image: Image.Image, work_dir: str, regions: List[Dict]
    ) -> Dict[int, Dict]:
        """Crop complex regions and recognize them with PaddleOCR-VL via vLLM.

        Uses direct vLLM chat completions with logprobs=True so each block gets
        a real per-block confidence score from the model's own token logprobs —
        no second OCR pass needed.

        Returns dict mapping region order ->
            {"text": str, "confidence": int (0-100), "blocks": List[{text, confidence}]}
        """
        client = self._get_vl_client()
        results: Dict[int, Dict] = {}

        for region in regions:
            bbox = region["bbox"]
            x1 = max(0, bbox["x"])
            y1 = max(0, bbox["y"])
            x2 = min(image.width, bbox["x"] + bbox["width"])
            y2 = min(image.height, bbox["y"] + bbox["height"])

            if x2 <= x1 or y2 <= y1:
                continue

            crop = image.crop((x1, y1, x2, y2))
            try:
                payload = self._call_vl_with_logprobs(client, crop)
                if payload and payload.get("text"):
                    results[region["order"]] = payload
            except Exception as e:
                logger.warning(f"VL recognition failed for {region['label']} region: {e}")

        return results

    def _call_vl_with_logprobs(self, client: OpenAI, image: Image.Image) -> Dict:
        """Send a cropped region to vLLM with logprobs=True; return text + per-block confidence.

        Output: {
          "text":       full concatenated text of the region,
          "confidence": 0-100 average across blocks,
          "blocks":     [{"text": str, "confidence": int (0-100)}],
        }
        """
        buf = BytesIO()
        image.save(buf, format="PNG")
        data_uri = f"data:image/png;base64,{base64.b64encode(buf.getvalue()).decode()}"

        response = client.chat.completions.create(
            model=self.vllm_model,
            messages=[{
                "role": "user",
                "content": [
                    {"type": "image_url", "image_url": {"url": data_uri}},
                    {"type": "text", "text": "Spotting:"},
                ],
            }],
            temperature=0.0,
            max_tokens=self.vllm_max_tokens,
            logprobs=True,
            top_logprobs=1,
        )

        choices = getattr(response, "choices", None) or []
        if not choices:
            response_id = getattr(response, "id", "unknown")
            response_model = getattr(response, "model", self.vllm_model)
            raise RuntimeError(
                "VL_EMPTY_CHOICES: no completion choices returned "
                f"(response_id={response_id}, model={response_model}, api={self.vllm_api_url})"
            )

        choice = choices[0]
        content_lp = getattr(choice.logprobs, "content", None) if choice.logprobs else None
        if not content_lp:
            # vLLM didn't return logprobs — fall back to the raw text with conf=0
            raw = choice.message.content or ""
            return {"text": raw.strip(), "confidence": 0, "blocks": []}

        blocks = self._parse_spotting_blocks(content_lp)
        if not blocks:
            raw = choice.message.content or ""
            return {"text": raw.strip(), "confidence": 0, "blocks": []}

        full_text = "\n".join(b["text"] for b in blocks)
        avg_conf = sum(b["confidence"] for b in blocks) / len(blocks)
        return {
            "text": full_text,
            "confidence": int(round(avg_conf)),
            "blocks": blocks,
        }

    @staticmethod
    def _parse_spotting_blocks(content_logprobs) -> List[Dict]:
        """Walk the vLLM token stream, group into lines on '\\n', and compute
        per-block confidence as exp(mean logprob) over the *text* tokens of
        each line (tokens before the first <|LOC_*|> tag).
        """
        blocks: List[Dict] = []
        cur_tokens: List[Tuple[str, float]] = []

        def finish_line():
            nonlocal cur_tokens
            if not cur_tokens:
                return
            text_only: List[Tuple[str, float]] = []
            for tok, lp in cur_tokens:
                if _VL_LOC_TOKEN_RE.search(tok):
                    break
                text_only.append((tok, lp))
            joined = "".join(t for t, _ in text_only).strip()
            if joined and text_only:
                mean_lp = sum(lp for _, lp in text_only) / len(text_only)
                conf = math.exp(mean_lp)
                blocks.append({
                    "text": joined,
                    "confidence": int(round(conf * 100)),
                })
            cur_tokens = []

        for entry in content_logprobs:
            tok = entry.token
            lp = entry.logprob
            if "\n" in tok:
                parts = tok.split("\n")
                if parts[0]:
                    cur_tokens.append((parts[0], lp))
                finish_line()
                for p in parts[1:-1]:
                    if p:
                        cur_tokens.append((p, lp))
                    finish_line()
                if parts[-1]:
                    cur_tokens.append((parts[-1], lp))
            else:
                cur_tokens.append((tok, lp))

        finish_line()
        return blocks

    # ------------------------------------------------------------------
    # Step 4: Assemble page text in reading order
    # ------------------------------------------------------------------

    def _assemble_page_text(
        self,
        layout_regions: List[Dict],
        words: List[Dict],
        vl_texts: Dict[int, str],
    ) -> str:
        """Build page text in reading order using layout regions.

        - Complex regions (tables/charts): use VL text (semantic understanding)
        - Text regions: gather PP-OCRv5 words that fall within the region bbox
        - If no layout regions: fall back to all PP-OCRv5 words in order
        """
        if not layout_regions:
            # No layout info -- just return all words top-to-bottom
            sorted_words = sorted(words, key=lambda w: (w["bbox"]["y"], w["bbox"]["x"]))
            return " ".join(w["text"] for w in sorted_words)

        parts: List[str] = []
        claimed: set = set()  # indices of words captured by a region
        for region in layout_regions:
            order = region.get("order", 0)

            # Complex region -- use VL text
            if order in vl_texts:
                parts.append(vl_texts[order])
                # Mark words in this region as claimed so they aren't duplicated
                for i, w in enumerate(words):
                    cx = w["bbox"]["x"] + w["bbox"]["width"] / 2
                    cy = w["bbox"]["y"] + w["bbox"]["height"] / 2
                    rb = region["bbox"]
                    if rb["x"] <= cx <= rb["x"] + rb["width"] and rb["y"] <= cy <= rb["y"] + rb["height"]:
                        claimed.add(i)
                continue

            # Text region -- gather OCRv5 words within this bbox
            region_text, matched_indices = self._words_in_region(words, region["bbox"])
            claimed.update(matched_indices)
            if region_text:
                parts.append(region_text)

        # Append orphan words not captured by any layout region
        orphans = [w for i, w in enumerate(words) if i not in claimed]
        if orphans:
            orphans.sort(key=lambda w: (w["bbox"]["y"], w["bbox"]["x"]))
            parts.append(" ".join(w["text"] for w in orphans))

        if not parts and words:
            sorted_words = sorted(words, key=lambda w: (w["bbox"]["y"], w["bbox"]["x"]))
            return " ".join(w["text"] for w in sorted_words)

        return "\n".join(parts)

    @staticmethod
    def _words_in_region(words: List[Dict], region_bbox: Dict[str, int]) -> Tuple[str, set]:
        """Find OCRv5 words whose centers fall within a region bbox.

        Returns (text, set of matched word indices).
        """
        rx = region_bbox["x"]
        ry = region_bbox["y"]
        rw = region_bbox["width"]
        rh = region_bbox["height"]

        matching = []
        indices = set()
        for i, w in enumerate(words):
            cx = w["bbox"]["x"] + w["bbox"]["width"] / 2
            cy = w["bbox"]["y"] + w["bbox"]["height"] / 2
            if rx <= cx <= rx + rw and ry <= cy <= ry + rh:
                matching.append(w)
                indices.add(i)

        matching.sort(key=lambda w: (w["bbox"]["y"], w["bbox"]["x"]))
        return " ".join(w["text"] for w in matching), indices
