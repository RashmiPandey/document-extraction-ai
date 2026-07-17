"""Utilities for templates that control OCR and classification processing modes."""
from typing import Any, Dict, List, Optional

TEMPLATE_TYPE_OCR_ONLY = "ocr_only"
TEMPLATE_TYPE_DEFAULT = "default"
TEMPLATE_TYPE_EXTRACTION = TEMPLATE_TYPE_DEFAULT
TEMPLATE_TYPE_MIXED = "mixed"
TEMPLATE_TYPE_DOC_CLASSIFY = "doc_classify"  # PaddleVL OCR + GPT-OSS 120B single-shot classification
TEMPLATE_TYPE_SIGNATURE_DETECTION = "sig_detect"  # Stage 2 vision model per-page scan (no Stage 3 reasoning LLM call)
TEMPLATE_PROCESSING_TYPES = {TEMPLATE_TYPE_OCR_ONLY, TEMPLATE_TYPE_DEFAULT, TEMPLATE_TYPE_DOC_CLASSIFY, TEMPLATE_TYPE_SIGNATURE_DETECTION}
TEMPLATE_RESULT_TYPES = {TEMPLATE_TYPE_OCR_ONLY, TEMPLATE_TYPE_DEFAULT, TEMPLATE_TYPE_MIXED, TEMPLATE_TYPE_DOC_CLASSIFY, TEMPLATE_TYPE_SIGNATURE_DETECTION}


def normalize_template_type(value: Optional[Any]) -> str:
    """Normalize persisted template type codes, defaulting safely to default."""
    if not isinstance(value, str):
        return TEMPLATE_TYPE_DEFAULT
    normalised = value.strip().lower()
    if normalised == TEMPLATE_TYPE_OCR_ONLY:
        return TEMPLATE_TYPE_OCR_ONLY
    if normalised == TEMPLATE_TYPE_DOC_CLASSIFY:
        return TEMPLATE_TYPE_DOC_CLASSIFY
    if normalised == TEMPLATE_TYPE_SIGNATURE_DETECTION:
        return TEMPLATE_TYPE_SIGNATURE_DETECTION
    return TEMPLATE_TYPE_DEFAULT


def is_ocr_only_template_type(value: Optional[Any]) -> bool:
    return normalize_template_type(value) == TEMPLATE_TYPE_OCR_ONLY


def is_doc_classify_template_type(value: Optional[Any]) -> bool:
    """Return True if this template type should run the doc_classify pipeline."""
    return normalize_template_type(value) == TEMPLATE_TYPE_DOC_CLASSIFY


def is_signature_detection_template_type(value: Optional[Any]) -> bool:
    """Return True if this template type should run the signature_detection pipeline."""
    return normalize_template_type(value) == TEMPLATE_TYPE_SIGNATURE_DETECTION


def template_type_for_template_result(template_result: Dict[str, Any]) -> str:
    if not isinstance(template_result, dict):
        return TEMPLATE_TYPE_DEFAULT
    if template_result.get("template_type") in TEMPLATE_RESULT_TYPES:
        return str(template_result["template_type"])
    if template_result.get("processing_mode") == TEMPLATE_TYPE_OCR_ONLY:
        return TEMPLATE_TYPE_OCR_ONLY
    return TEMPLATE_TYPE_DEFAULT


def aggregate_template_type(template_types: List[str]) -> str:
    normalized = {
        template_type
        for template_type in template_types
        if template_type in {TEMPLATE_TYPE_OCR_ONLY, TEMPLATE_TYPE_DEFAULT}
    }
    if not normalized:
        return TEMPLATE_TYPE_DEFAULT
    if len(normalized) > 1:
        return TEMPLATE_TYPE_MIXED
    return next(iter(normalized))


def infer_template_type_from_merged_data(merged_data: Optional[Dict[str, Any]]) -> str:
    if not isinstance(merged_data, dict) or not merged_data:
        return TEMPLATE_TYPE_DEFAULT

    explicit_type = merged_data.get("template_type")
    if explicit_type in TEMPLATE_RESULT_TYPES:
        return str(explicit_type)

    if merged_data.get("processing_mode") == TEMPLATE_TYPE_OCR_ONLY:
        return TEMPLATE_TYPE_OCR_ONLY

    templates = merged_data.get("templates")
    if isinstance(templates, list):
        return aggregate_template_type([
            template_type_for_template_result(template)
            for template in templates
            if isinstance(template, dict) and template.get("run_status") != "failed"
        ])

    return TEMPLATE_TYPE_DEFAULT


def build_ocr_only_document_output(ocr_pages: List[Dict[str, Any]]) -> Dict[str, Any]:
    pages = []
    for page in sorted(ocr_pages or [], key=lambda p: int(p.get("page_number") or 0)):
        pages.append(
            {
                "page_number": int(page.get("page_number") or 0),
                "text": page.get("text") or page.get("extracted_text") or "",
                "confidence": page.get("confidence"),
            }
        )
    return {"ocr_content": pages}


def build_ocr_only_merged_data(
    *,
    file_id: int,
    document_id: Any,
    transaction_id: str,
    template_id: int,
    template_name: str,
    ocr_pages: List[Dict[str, Any]],
) -> Dict[str, Any]:
    return {
        "file_id": file_id,
        "document_id": document_id,
        "transaction_id": transaction_id,
        "template_id": template_id,
        "template_name": template_name,
        "template_type": TEMPLATE_TYPE_OCR_ONLY,
        "processing_mode": "ocr_only",
        "document_output": build_ocr_only_document_output(ocr_pages),
        "document_sources_coordinates": {},
    }
