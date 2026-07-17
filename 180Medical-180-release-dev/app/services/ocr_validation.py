import os
from app.services.ocr_factory import get_ocr_service

class ValidationError(Exception):
    pass


def validate_ocr(file) -> None:
    # Allow PDF and common image formats
    allowed_mime_types = {
        "application/pdf",
    }

    if file.mime_type not in allowed_mime_types:
        raise ValidationError(
            f"Unsupported file type. Allowed: PDF. Got: {file.mime_type}"
        )

    if not file.file_path or not os.path.exists(file.file_path):
        raise ValidationError(
            f"Source file missing: {file.file_path}"
        )

    # Use OCR factory to get the correct engine (tesseract or paddle)
    ocr_service = get_ocr_service()
    ocr_results = ocr_service.extract_text_from_pdf(file.file_path)
    
    # ocr_results is a list of dicts with 'text' and 'confidence' per page
    if not ocr_results or len(ocr_results) == 0:
        raise ValidationError("OCR returned no results")
    
    # Check if at least one page has text
    total_text = "".join([page.get("text", "") for page in ocr_results])
    if not total_text.strip():
        raise ValidationError("OCR returned empty text")

    # Calculate average confidence across all pages
    confidences = [page.get("confidence", 0) for page in ocr_results]
    avg_confidence = sum(confidences) / len(confidences) if confidences else 0
    if avg_confidence < 60.0:  # Confidence is 0-100
        raise ValidationError(f"Low OCR confidence: {avg_confidence:.1f}%")


def check_ocr_quality(ocr_pages: list, settings) -> tuple:
    """
    OCR Quality Gate — checks extracted OCR pages for acceptable quality.

    Two-condition gate:
      1. Document average confidence < ocr_quality_confidence_threshold
      2. More than ocr_quality_max_low_page_ratio of pages are below threshold

    Args:
        ocr_pages: List of page dicts from extract_text_from_pdf_parallel()
        settings:  App settings object with ocr_quality_* fields

    Returns:
        (passed: bool, reason: str, avg_confidence: float)
        Does NOT raise — caller decides the action on failure.
    """
    if not ocr_pages:
        return False, "OCR returned no pages", 0.0

    threshold = settings.ocr_quality_confidence_threshold
    max_low_ratio = settings.ocr_quality_max_low_page_ratio

    # Per-page confidence map
    page_confidences = {
        p["page_number"]: p.get("confidence", 0.0)
        for p in ocr_pages
    }
    avg_confidence = sum(page_confidences.values()) / len(page_confidences)

    # Identify pages below threshold
    low_pages = {
        n: c for n, c in page_confidences.items()
        if c < threshold
    }
    low_ratio = len(low_pages) / len(page_confidences)

    # Human-readable per-page breakdown for the error message
    detail = ", ".join(
        f"page {n}: {c:.0f}%"
        for n, c in sorted(low_pages.items())
    )

    # Condition 1: avg confidence too low
    if avg_confidence < threshold:
        reason = (
            f"Avg OCR confidence {avg_confidence:.1f}% is below "
            f"{threshold:.0f}% threshold."
        )
        if detail:
            reason += f" Low-confidence pages: [{detail}]"
        return False, reason, avg_confidence

    # Condition 2: too many low-confidence pages
    if low_ratio > max_low_ratio:
        reason = (
            f"{low_ratio:.0%} of pages are below {threshold:.0f}% threshold "
            f"(max allowed: {max_low_ratio:.0%})."
        )
        if detail:
            reason += f" Low-confidence pages: [{detail}]"
        return False, reason, avg_confidence

    # Both conditions passed
    return True, "", avg_confidence

