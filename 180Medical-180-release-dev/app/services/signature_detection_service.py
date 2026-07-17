"""
signature_detection_service.py
──────────────────────────────
Signature Detection Service — 2-stage pipeline.

Stage 1: PDF file -> PIL Images (all pages, no limit)
Stage 2: Each page image -> Vision model (SIGNATURE_DETECTION_VISION_BASE_URL)
         Prompt version from SIGNATURE_DETECTION_PROMPT_VERSION (sd1, sd2, ...)
         Concurrent pages limited by SIGNATURE_DETECTION_MAX_CONCURRENT_PAGES

Final output:
  - Only pages where signature_present=True AND confidence >= SIGNATURE_DETECTION_MIN_CONFIDENCE
  - document_signed = True if any signed page exists
  - No Stage 3 — aggregation is pure Python, no extra LLM call

Design:
  - Works with any OpenAI-compatible endpoint (local vLLM, OpenRouter, Ollama)
  - No OCR — works entirely on raw page images
  - No highlighting — document_sources_coordinates is always {}
  - Self-contained — does not import from SignatureDetection/ project
"""

import asyncio
import base64
import concurrent.futures
import io
import json
import logging
import re
import time
from typing import Any, Dict, List, Optional

from openai import AsyncOpenAI
from pdf2image import convert_from_path
from PIL import Image

from app.core.config import settings
from app.prompts.signature_detection_registry import SignatureDetectionPromptRegistry

logger = logging.getLogger(__name__)

TEMPLATE_TYPE_SIGNATURE_DETECTION = "sig_detect"


# ── Stage 1: PDF → Images ──────────────────────────────────────────────────────

def _pdf_to_images(file_path: str, file_id: int) -> List[Image.Image]:
    """Convert all pages of a PDF to PIL Images. No page limit."""
    from app.utils.file_converter import get_file_type, convert_to_pdf

    file_type = get_file_type(file_path)
    if file_type == 'image':
        logger.info(
            "[SIGNATURE_DETECTION] Stage 1 | File is an image, opening directly | file_id=%s",
            file_id
        )
        try:
            img = Image.open(file_path)
            img.load()
            return [img]
        except Exception as exc:
            logger.error(
                "[SIGNATURE_DETECTION] Stage 1 failed | Cannot open image directly | file_id=%s | error=%s",
                file_id, exc
            )
            raise RuntimeError(f"Image load failed: {exc}") from exc

    # Convert non-PDFs (DOCX etc.) to PDF first
    pdf_path = convert_to_pdf(file_path)

    logger.info(
        "[SIGNATURE_DETECTION] Stage 1 | Converting PDF to images | file_id=%s | dpi=150",
        file_id
    )
    t0 = time.monotonic()
    try:
        images = convert_from_path(
            pdf_path,
            dpi=150,
            fmt="png",
            thread_count=2,
        )
    except Exception as exc:
        logger.error(
            "[SIGNATURE_DETECTION] Stage 1 failed | Cannot convert PDF to images | file_id=%s | error=%s",
            file_id, exc
        )
        raise RuntimeError(f"PDF image conversion failed: {exc}") from exc

    elapsed = time.monotonic() - t0
    logger.info(
        "[SIGNATURE_DETECTION] Stage 1 complete | file_id=%s | pages=%d | elapsed=%.2fs",
        file_id, len(images), elapsed
    )
    return images


# ── Stage 2: Per-page vision model call ────────────────────────────────────────

def _encode_image(image: Image.Image) -> str:
    """Encode PIL Image as base64 PNG data URI."""
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    b64 = base64.b64encode(buffer.getvalue()).decode("utf-8")
    return f"data:image/png;base64,{b64}"


def _get_vision_client() -> AsyncOpenAI:
    logger.debug(
        "[SIGNATURE_DETECTION] Initialising AsyncOpenAI client | base_url=%s",
        settings.signature_detection_vision_base_url
    )
    return AsyncOpenAI(
        base_url=settings.signature_detection_vision_base_url,
        api_key=settings.signature_detection_vision_api_key,
        timeout=120.0,
        max_retries=0,
    )


def _extract_json(text: str) -> dict:
    """Robustly extract JSON object from model response."""
    try:
        return json.loads(text.strip())
    except json.JSONDecodeError:
        pass
    fence = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.DOTALL)
    if fence:
        try:
            return json.loads(fence.group(1))
        except json.JSONDecodeError:
            pass
    brace = re.search(r"\{.*\}", text, re.DOTALL)
    if brace:
        try:
            return json.loads(brace.group(0))
        except json.JSONDecodeError:
            pass
    raise ValueError(f"No valid JSON in vision model response: {text[:200]!r}")


async def _scan_single_page(
    client: AsyncOpenAI,
    image: Image.Image,
    page_number: int,
    prompt: str,
    file_id: int,
) -> Dict[str, Any]:
    """Send one page image to the vision model and return the parsed result dict."""
    logger.info(
        "[SIGNATURE_DETECTION] Stage 2 | Starting page scan | file_id=%s | page=%d",
        file_id, page_number
    )
    t0 = time.monotonic()
    image_url = _encode_image(image)
    try:
        response = await client.chat.completions.create(
            model=settings.signature_detection_vision_model,
            messages=[
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": prompt},
                        {"type": "image_url", "image_url": {"url": image_url}},
                    ],
                }
            ],
            temperature=0.1,
            max_tokens=512,
        )
        raw_text = response.choices[0].message.content or ""
        elapsed = time.monotonic() - t0
        logger.debug(
            "[SIGNATURE_DETECTION] Stage 2 response received | file_id=%s | page=%d | elapsed=%.2fs",
            file_id, page_number, elapsed
        )

        parsed = _extract_json(raw_text)

        result = {
            "page_number": page_number,
            "signature_present": bool(parsed.get("signature_present", False)),
            "signature_type": parsed.get("signature_type") or "none",
            "signer_name": parsed.get("signer_name") or None,
            "signing_date": parsed.get("signing_date") or None,
            "confidence": float(parsed.get("confidence", 0.0)),
            "evidence": parsed.get("evidence") or "",
        }

        # Handle version-specific optional fields (like in sd2)
        if "in_designated_field" in parsed:
            result["in_designated_field"] = bool(parsed["in_designated_field"])
        if "designated_field_label" in parsed:
            result["designated_field_label"] = parsed["designated_field_label"] or None

        logger.info(
            "[SIGNATURE_DETECTION] Stage 2 complete | file_id=%s | page=%d | signature_present=%s | confidence=%.2f | elapsed=%.2fs",
            file_id, page_number, result["signature_present"], result["confidence"], elapsed
        )
        return result

    except Exception as exc:
        logger.error(
            "[SIGNATURE_DETECTION] Stage 2 failed | page=%d | vision call failed: %s",
            page_number, exc
        )
        # Safe fallback: treat as not signed, low confidence
        fallback_result = {
            "page_number": page_number,
            "signature_present": False,
            "signature_type": "none",
            "signer_name": None,
            "signing_date": None,
            "confidence": 0.0,
            "evidence": f"Vision model call failed: [{type(exc).__name__}]",
        }
        if settings.signature_detection_prompt_version == "sd2":
            fallback_result["in_designated_field"] = False
            fallback_result["designated_field_label"] = None
        return fallback_result


async def _scan_all_pages(
    images: List[Image.Image],
    prompt: str,
    file_id: int,
) -> List[Dict[str, Any]]:
    """Scan all pages concurrently, controlled by semaphore."""
    client = _get_vision_client()
    semaphore = asyncio.Semaphore(settings.signature_detection_max_concurrent_pages)
    logger.info(
        "[SIGNATURE_DETECTION] Starting parallel scan of %d pages | concurrency=%d",
        len(images), settings.signature_detection_max_concurrent_pages
    )

    async def _scan_with_semaphore(image: Image.Image, page_number: int):
        async with semaphore:
            return await _scan_single_page(client, image, page_number, prompt, file_id)

    tasks = [
        _scan_with_semaphore(image, page_number=i + 1)
        for i, image in enumerate(images)
    ]
    results = await asyncio.gather(*tasks)
    return list(results)


# ── Entry point ────────────────────────────────────────────────────────────────

def _run_async_safe(coro):
    """
    Run an async coroutine from a synchronous context safely.
    - If no event loop is running: use asyncio.run() directly.
    - If an event loop is already running (e.g. test env, eventlet):
      run in a dedicated thread with its own fresh loop.
    """
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        loop = None

    if loop is None:
        return asyncio.run(coro)
    else:
        with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(asyncio.run, coro)
            return future.result()


def run_signature_detection_pipeline(
    file_path: str,
    file_id: int,
) -> Dict[str, Any]:
    """
    Run the 2-stage signature detection pipeline for a single PDF.

    Stage 1: PDF -> PIL Images (all pages, no limit)
    Stage 2: Each page -> Vision model
    Filter:  Keep only pages where signature_present=True
             AND confidence >= SIGNATURE_DETECTION_MIN_CONFIDENCE

    Returns a result dict consumed by build_signature_detection_merged_data().
    """
    logger.info("[SIGNATURE_DETECTION] Pipeline starting | file_id=%s | path=%s", file_id, file_path)
    t_start = time.monotonic()

    # Stage 1
    images = _pdf_to_images(file_path, file_id)
    total_pages = len(images)

    if total_pages == 0:
        logger.error("[SIGNATURE_DETECTION] PDF converted to 0 pages | file_id=%s", file_id)
        raise ValueError("PDF document has 0 pages.")

    # Apply page limit guard (Fix 6)
    max_pages = settings.signature_detection_max_pages
    if max_pages > 0 and total_pages > max_pages:
        logger.warning(
            "[SIGNATURE_DETECTION] Page cap applied | file_id=%s | total_pages=%d | cap=%d | skipping last %d pages",
            file_id, total_pages, max_pages, total_pages - max_pages
        )
        images = images[:max_pages]
        total_pages = max_pages

    # Resolve versioned prompt
    prompt = SignatureDetectionPromptRegistry.get_prompt(settings.signature_detection_prompt_version)
    logger.info(
        "[SIGNATURE_DETECTION] Resolved prompt version=%s for file_id=%s",
        settings.signature_detection_prompt_version, file_id
    )

    # Stage 2 (run async inside sync Celery task - loop-safe Fix 5)
    all_page_results = _run_async_safe(_scan_all_pages(images, prompt, file_id))

    # Confidence filter — build signed_pages[]
    threshold = settings.signature_detection_min_confidence
    signed_pages = [
        page for page in all_page_results
        if page["signature_present"] and page["confidence"] >= threshold
    ]

    elapsed = round(time.monotonic() - t_start, 2)
    logger.info(
        "[SIGNATURE_DETECTION] Pipeline finished | file_id=%s | total_pages=%d | "
        "signed_pages_filtered=%d (threshold=%.2f) | elapsed=%.2fs",
        file_id, total_pages, len(signed_pages), threshold, elapsed
    )

    return {
        "document_signed": len(signed_pages) > 0,
        "total_pages_scanned": total_pages,
        "total_signed_pages": len(signed_pages),
        "confidence_threshold_used": threshold,
        "prompt_version": settings.signature_detection_prompt_version,
        "signed_pages": signed_pages,
        "processing_time_seconds": elapsed,
    }


# ── Output builder ─────────────────────────────────────────────────────────────

def build_signature_detection_merged_data(
    *,
    file_id: int,
    document_id: Any,
    transaction_id: str,
    template_id: int,
    template_name: str,
    sig_result: Dict[str, Any],
) -> Dict[str, Any]:
    """
    Build the merged_data envelope for a signature_detection run.
    Follows the same structure as build_ocr_only_merged_data() and
    build_doc_classify_merged_data() so the finalize pipeline handles
    it without any changes.
    """
    logger.info(
        "[SIGNATURE_DETECTION] Building merged_data envelope | file_id=%s | template_id=%s",
        file_id, template_id
    )
    return {
        "file_id": file_id,
        "document_id": document_id,
        "transaction_id": transaction_id,
        "template_id": template_id,
        "template_name": template_name,
        "template_type": TEMPLATE_TYPE_SIGNATURE_DETECTION,
        "processing_mode": TEMPLATE_TYPE_SIGNATURE_DETECTION,
        "document_output": {
            "signature_detection": {
                "document_signed": sig_result["document_signed"],
                "total_pages_scanned": sig_result["total_pages_scanned"],
                "total_signed_pages": sig_result["total_signed_pages"],
                "confidence_threshold_used": sig_result["confidence_threshold_used"],
                "prompt_version": sig_result["prompt_version"],
                "signed_pages": sig_result["signed_pages"],
            }
        },
        "document_sources_coordinates": {},   # No highlighting for signature_detection
    }
