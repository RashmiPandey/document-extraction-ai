"""
PaddleOCR VL 1.5 OCR Service — Text extraction using Vision-Language model

Uses the VL 1.5 "Spotting:" prompt to get text + 0-999 normalized coordinates
from scanned PDF pages via a vLLM-served model.

Output format is compatible with the existing pipeline:
{
    "page_number": int,
    "text": str,
    "confidence": float,
    "words": [{"text": str, "coords": [x1,y1,...,y4], "confidence": int}],
    "image_dimensions": {"width": int, "height": int},
    "ocr_provider": "paddle_vl"
}

NOTE: "words" here are actually line-level blocks (VL 1.5 gives line-level coords,
not word-level). The highlight_service_vl.py handles this correctly.
"""
import concurrent.futures
import os
import re
import time
import base64
import logging
from io import BytesIO
from typing import Dict, List, Tuple

from openai import OpenAI
from pdf2image import convert_from_path
from PIL import Image

logger = logging.getLogger(__name__)

# 0-999 normalized grid used by VL 1.5
COORD_GRID = 999


class PaddleVLService:
    """Service for extracting text from PDF files using PaddleOCR VL 1.5"""

    def __init__(self):
        """Initialize VL 1.5 service with settings from config"""
        from app.core.config import settings

        self.dpi = settings.ocr_dpi
        self.api_url = settings.vl_api_url
        self.model_name = settings.vl_model_name
        self.api_key = settings.vl_api_key
        self.max_tokens = settings.vl_max_tokens
        self.parallel_pages = settings.vl_parallel_pages
        self.ppocr_parallel_pages = settings.ocr_paddle_parallel_pages
        self.ocr_provider = settings.ocr_provider.lower().strip()
        self.confidence_backend = (
            "tesseract" if self.ocr_provider == "paddle_vl_tesseract" else "ppocr"
        )

        # Create OpenAI-compatible client for vLLM
        self.client = OpenAI(
            api_key=self.api_key,
            base_url=self.api_url,
            timeout=600
        )

        logger.info(
            f"PaddleOCR VL 1.5 Service initialized "
            f"(DPI={self.dpi}, API={self.api_url}, Model={self.model_name}, "
            f"confidence_backend={self.confidence_backend})"
        )

        # Lazy PP-OCRv5 service used only to compute confidence scores
        self._ppocr_service = None
        self._tesseract_service = None

    # ── Helpers ──────────────────────────────────────────────────────

    def _get_ppocr_service(self):
        """Lazily initialize and return the PaddleOCR (PP-OCRv5) service."""
        if self._ppocr_service is None:
            logger.debug("Initializing PP-OCRv5 service for confidence scoring")
            from app.services.paddle_ocr_service import PaddleOCRService
            self._ppocr_service = PaddleOCRService()
        return self._ppocr_service

    def _get_tesseract_service(self):
        """Lazily initialize and return the Tesseract OCR service."""
        if self._tesseract_service is None:
            logger.debug("Initializing Tesseract service for confidence scoring")
            from app.services.ocr_service import OCRService
            self._tesseract_service = OCRService()
        return self._tesseract_service

    def _get_page_confidence_from_ppocr(self, image: Image.Image, pipeline=None) -> float:
        """Get a per-page confidence score (0-100) from PP-OCRv5."""
        try:
            ppocr = self._get_ppocr_service()
            conf = ppocr.get_page_confidence(image, pipeline=pipeline)
            logger.debug(f"PP-OCRv5 page confidence={conf:.2f}%")
            return conf
        except Exception as e:
            logger.warning(
                f"Failed to compute PP-OCRv5 confidence (using placeholder): {e}"
            )
            # Return low confidence so downstream quality gating treats this as a failure.
            return 0.0

    def _get_page_confidence_from_tesseract(self, image: Image.Image) -> float:
        """Get a per-page confidence score (0-100) from Tesseract."""
        try:
            tesseract = self._get_tesseract_service()
            conf = tesseract.get_page_confidence(image)
            logger.debug(f"Tesseract page confidence={conf:.2f}%")
            return conf
        except Exception as e:
            logger.warning(
                f"Failed to compute Tesseract confidence (using placeholder): {e}"
            )
            return 0.0

    @staticmethod
    def _image_to_base64(image: Image.Image) -> str:
        """Convert PIL Image to base64 data URI."""
        buf = BytesIO()
        image.save(buf, format="PNG")
        b64 = base64.b64encode(buf.getvalue()).decode("utf-8")
        return f"data:image/png;base64,{b64}"

    def _call_vl_model(self, image: Image.Image) -> str:
        """Send image + 'Spotting:' prompt to VL 1.5. Returns raw response text."""
        response = self.client.chat.completions.create(
            model=self.model_name,
            messages=[{
                "role": "user",
                "content": [
                    {"type": "image_url", "image_url": {"url": self._image_to_base64(image)}},
                    {"type": "text", "text": "Spotting:"},
                ],
            }],
            temperature=0.0,
            max_tokens=self.max_tokens,
        )
        return response.choices[0].message.content

    @staticmethod
    def _parse_spotting_line(line: str):
        """
        Parse one line of VL 1.5 Spotting output.
        Returns (text, [x1,y1,x2,y2,x3,y3,x4,y4]) on 0-999 grid, or None.
        """
        loc_matches = re.findall(r'<\|LOC_(\d+)\|>', line)
        if len(loc_matches) < 8:
            return None
        text = re.split(r'<\|LOC_\d+\|>', line)[0].strip()
        if not text:
            return None
        return text, [int(c) for c in loc_matches[:8]]

    # ── Core OCR ─────────────────────────────────────────────────────

    def _ocr_single_page_vl_only(self, image: Image.Image, page_number: int) -> Dict:
        """Run VL text+coordinates extraction for a single page (no confidence)."""
        t0 = time.time()

        try:
            raw_response = self._call_vl_model(image)
            elapsed = time.time() - t0

            # Parse all text blocks from VL output
            blocks = []
            for line in raw_response.split('\n'):
                parsed = self._parse_spotting_line(line.strip())
                if parsed:
                    text, coords = parsed
                    blocks.append({
                        "text": text,
                        "coords": coords,  # raw 0-999 coordinates
                        # Placeholder until we compute a real PP-OCRv5 score later
                        "confidence": 0,
                    })

            # Build full-page text
            full_text = "\n".join(b["text"] for b in blocks)

            logger.info(
                f"  Page {page_number}: {len(blocks)} blocks, "
                f"{len(full_text)} chars (VL 1.5), {elapsed:.1f}s"
            )

            return {
                "page_number": page_number,
                "text": full_text,
                "confidence": 0.0,  # to be filled later
                "words": blocks,
                "image_dimensions": {
                    "width": image.width,
                    "height": image.height
                },
                "ocr_provider": "paddle_vl"
            }

        except Exception as e:
            logger.error(f"  Page {page_number} VL OCR failed: {e}")
            return {
                "page_number": page_number,
                "text": "",
                "confidence": 0.0,
                "words": [],
                "image_dimensions": {
                    "width": image.width,
                    "height": image.height
                },
                "ocr_provider": "paddle_vl"
            }

    def _apply_confidence(
        self,
        page_result: Dict,
        image: Image.Image,
        pipeline=None
    ) -> Dict:
        """Compute the configured confidence score and attach it to an existing page result."""
        page_num = page_result.get("page_number")
        if self.confidence_backend == "tesseract":
            raw_confidence = self._get_page_confidence_from_tesseract(image)
            backend_label = "Tesseract"
        else:
            raw_confidence = self._get_page_confidence_from_ppocr(image, pipeline=pipeline)
            backend_label = "PP-OCRv5"

        page_confidence = round(raw_confidence, 2)

        for b in page_result.get("words", []):
            b["confidence"] = int(page_confidence)

        page_result["confidence"] = page_confidence
        page_result["confidence_provider"] = self.confidence_backend

        logger.info(
            f"  Page {page_num}: {backend_label} confidence={page_confidence:.1f}%"
        )

        return page_result

    def _ocr_single_page(self, image: Image.Image, page_number: int) -> Dict:
        """Backward-compatible wrapper that runs VL + configured confidence backend."""
        result = self._ocr_single_page_vl_only(image, page_number)
        return self._apply_confidence(result, image)

    # ── Main pipeline entry point ──────────────────────────────────

    def extract_text_from_pdf_parallel(self, pdf_path: str) -> List[Dict]:
        """
        Extract text from all pages of a PDF file using VL 1.5.

        Args:
            pdf_path: Path to PDF file

        Returns:
            List of dicts with page_number, text, confidence, words, image_dimensions
        """
        if not os.path.exists(pdf_path):
            raise FileNotFoundError(f"PDF file not found: {pdf_path}")

        logger.info(f"Starting VL 1.5 OCR extraction for: {pdf_path}")

        try:
            logger.info(f"Converting PDF to images at {self.dpi} DPI...")
            images = convert_from_path(pdf_path, dpi=self.dpi, fmt="PNG")
            total_pages = len(images)
            logger.info(f"PDF converted to {total_pages} page images")
            logger.info(
                "VL OCR mode active: provider=%s, confidence_backend=%s, "
                "vl_parallel_pages=%s, confidence_parallel_pages=%s",
                self.ocr_provider,
                self.confidence_backend,
                max(1, self.parallel_pages),
                max(1, self.ppocr_parallel_pages if self.confidence_backend == "ppocr" else self._get_tesseract_service().max_workers),
            )

            # Phase 1: Run VL extraction in parallel (text + coords only).
            results: List[Dict] = []
            max_workers = max(1, self.parallel_pages)
            logger.info(
                f"Phase 1: Processing {total_pages} pages in parallel (max_workers={max_workers}) "
                f"to extract VL text + coords"
            )
            with concurrent.futures.ThreadPoolExecutor(max_workers=max_workers) as executor:
                futures = {
                    executor.submit(self._ocr_single_page_vl_only, image, page_num): page_num
                    for page_num, image in enumerate(images, start=1)
                }
                for future in concurrent.futures.as_completed(futures):
                    try:
                        results.append(future.result())
                    except Exception as e:
                        page_num = futures.get(future)
                        logger.error(
                            f"Page {page_num} failed during parallel VL OCR: {e}")

            # Ensure output is in page order for phase 2
            results.sort(key=lambda r: r.get("page_number", 0))

            # Phase 2: Compute confidence in parallel using the configured backend.
            if self.confidence_backend == "tesseract":
                tesseract_service = self._get_tesseract_service()
                max_conf_workers = max(1, tesseract_service.max_workers)
                logger.info(
                    f"Phase 2: Computing Tesseract confidence in parallel "
                    f"(max_workers={max_conf_workers}) for {len(results)} pages"
                )
                logger.info(
                    f"Phase 2 Tesseract worker source: auto from OCRService.max_workers={tesseract_service.max_workers}"
                )

                def _score_page_confidence(page_result: Dict) -> Dict:
                    """Compute and attach Tesseract confidence."""
                    page_num = page_result["page_number"]
                    image = images[page_num - 1]
                    logger.info(
                        f"  [VL+TESS-CONF] Scoring page {page_num} with Tesseract confidence"
                    )
                    return self._apply_confidence(page_result, image)
            else:
                max_conf_workers = max(1, self.ppocr_parallel_pages)
                logger.info(
                    f"Phase 2: Computing PP-OCRv5 confidence in parallel "
                    f"(max_workers={max_conf_workers}) for {len(results)} pages"
                )

                def _score_page_confidence(page_result: Dict) -> Dict:
                    """Compute and attach PP-OCRv5 confidence."""
                    page_num = page_result["page_number"]
                    image = images[page_num - 1]
                    logger.info(
                        f"  [VL+PPOCR-CONF] Scoring page {page_num} with PP-OCRv5 confidence"
                    )
                    return self._apply_confidence(page_result, image)

            with concurrent.futures.ThreadPoolExecutor(max_workers=max_conf_workers) as executor:
                futures = {
                    executor.submit(_score_page_confidence, page_result): page_result["page_number"]
                    for page_result in results
                }

                updated_results: List[Dict] = []
                for future in concurrent.futures.as_completed(futures):
                    try:
                        updated_results.append(future.result())
                    except Exception as e:
                        page_num = futures.get(future)
                        logger.error(
                            f"Page {page_num} failed during parallel {self.confidence_backend} confidence scoring: {e}"
                        )
                results = updated_results

            # Ensure output is in page order after parallel confidence scoring
            results.sort(key=lambda r: r.get("page_number", 0))

            logger.info(
                f"VL 1.5 OCR extraction complete: {len(results)} pages processed "
                f"(text_provider=paddle_vl, confidence_provider={self.confidence_backend})"
            )
            return results

        except Exception as e:
            logger.error(f"VL 1.5 OCR extraction failed: {str(e)}")
            raise Exception(f"VL 1.5 OCR processing error: {str(e)}")
