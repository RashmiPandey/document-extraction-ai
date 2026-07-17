"""
OCR Service Factory — returns the correct OCR engine based on OCR_PROVIDER setting.

Usage:
    from app.services.ocr_factory import get_ocr_service
    ocr_service = get_ocr_service()
    results = ocr_service.extract_text_from_pdf_parallel(pdf_path)

Both engines return the SAME output format:
{
    'page_number': int,
    'text': str,
    'confidence': float,
    'words': [{'text': str, 'bbox': {'x','y','width','height'}, 'confidence': int}],
    'image_dimensions': {'width': int, 'height': int}
}
"""
import logging

logger = logging.getLogger(__name__)

# Singleton cache
_ocr_service_instance = None


def get_ocr_service():
    """
    Factory function that returns the appropriate OCR service
    based on the OCR_PROVIDER setting.

    Returns a singleton — the pipeline is only initialized once.

    Supported providers:
        - "tesseract" (default): Uses pytesseract
        - "paddle": Uses PaddleX PP-OCRv5
        - "paddle_vl": Uses PaddleOCR VL 1.5 + PP-OCRv5 confidence
        - "paddle_vl_tesseract": Uses PaddleOCR VL 1.5 + Tesseract confidence
    """
    global _ocr_service_instance

    if _ocr_service_instance is not None:
        return _ocr_service_instance

    from app.core.config import settings

    provider = settings.ocr_provider.lower().strip()

    if provider == "paddle":
        logger.info("Initializing PaddleOCR (PP-OCRv5) engine...")
        from app.services.paddle_ocr_service import PaddleOCRService
        _ocr_service_instance = PaddleOCRService()
    elif provider in ("paddle_vl", "paddle_vl_tesseract"):
        logger.info(
            "Initializing PaddleOCR VL 1.5 engine with %s confidence backend...",
            "Tesseract" if provider == "paddle_vl_tesseract" else "PP-OCRv5",
        )
        from app.services.paddle_vl_service import PaddleVLService
        _ocr_service_instance = PaddleVLService()
    else:
        # Default to Tesseract (existing behavior, zero changes)
        logger.info("Initializing Tesseract OCR engine...")
        from app.services.ocr_service import OCRService
        _ocr_service_instance = OCRService()

    return _ocr_service_instance
