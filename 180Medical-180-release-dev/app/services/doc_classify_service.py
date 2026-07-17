"""
doc_classify_service.py
────────────────────────
Document Classification Service — System 2 pipeline adapted for 180Medical.

Pipeline:
  1. Extract the user-defined classification labels from the template JSON.
  2. Concatenate all OCR page texts into one full-document string.
  3. Send that text in a SINGLE call to the configured classification LLM
     (model and endpoint read from settings).
  4. LLM reads the full document and returns:
       dc1: {"types": [...], "patient_name": "...", "date_of_birth": "..."}
       dc2: {"types": [...], "patients": [{"patient_name": "...", "date_of_birth": "..."}]}
  5. Validate the returned types against the allowed taxonomy.
  6. Build and return the merged_data envelope including patient info.

Design decisions:
  - No images are sent to the LLM — only the OCR-extracted text.
  - PaddleVL OCR is done by the existing _extract_and_persist_ocr_pages()
    helper in file_processing.py — this service receives already-extracted pages.
  - max_tokens: read from DOC_CLASSIFY_MAX_TOKENS env var (default 4000).
    Must be >= 4000 for reasoning models that emit internal chain-of-thought
    tokens before the JSON output — too low causes content=None with
    finish_reason='length'.
  - temperature: read from DOC_CLASSIFY_TEMPERATURE env var (default 0.0).
  - Taxonomy comes from the template JSON (user-defined), NOT from a
    static config file. Category key names = allowed labels.
  - No highlighting: document_sources_coordinates is always {}.
  - Patient name and DOB are extracted in the SAME call as classification —
    no second API round-trip needed.
  - DOB is returned exactly as it appears in the document (no format normalization).
  - If patient name or DOB is not found, the field is null (not empty string).

Self-contained — does NOT import from DocumentClassfication/ project.
"""

import json
import logging
from typing import Any, Dict, List, Optional

from openai import OpenAI

from app.core.config import settings
from app.prompts.doc_classify_registry import DocClassifyPromptRegistry

logger = logging.getLogger(__name__)

TEMPLATE_TYPE_DOC_CLASSIFY = "doc_classify"

# ── LLM call settings — read from config/env, with safe defaults ───────────────
# Set DOC_CLASSIFY_MAX_TOKENS in .env to override (must be >= 4000 for
# reasoning models that emit chain-of-thought tokens before the JSON output).
# Set DOC_CLASSIFY_TEMPERATURE in .env to override (default 0.0 = deterministic).
def _get_max_tokens() -> int:
    return settings.doc_classify_max_tokens

def _get_temperature() -> float:
    return settings.doc_classify_temperature


# ── Prompt templates are managed via DocClassifyPromptRegistry ─────────────────
# Active version is controlled by DOC_CLASSIFY_PROMPT_VERSION env var (default: dc1).
# To add a new prompt variant:
#   1. Create app/prompts/versions/doc_classify_dc<N>.py
#   2. Register it in DocClassifyPromptRegistry._DC_VERSIONS
#   3. Set DOC_CLASSIFY_PROMPT_VERSION=dc<N> in .env


# ── Public helpers ─────────────────────────────────────────────────────────────

def extract_doc_types_from_template(template_json: Any) -> List[str]:
    """
    Read the user-defined classification labels from the template JSON structure.

    For doc_classify templates the structure mirrors the existing template format
    used across the codebase — the CATEGORY KEY NAME is the document type label,
    and isActive on the category entry controls whether it is included.

    No parameters, no category_medical_context are needed or used.

    Expected template structure:
        {
          "Progress Note":        [{"isActive": true}],
          "Laboratory Report":    [{"isActive": true}],
          "Patient Consent Form": [{"isActive": false}],
          "Discharge Summary":    [{"isActive": true}]
        }

    Only categories where isActive=true are included in the taxonomy passed
    to the classification LLM.

    Returns:
        List of active category names, e.g. ["Progress Note", "Laboratory Report"].
        Falls back to [] if the structure is malformed or all inactive.
    """
    try:
        if isinstance(template_json, str):
            template_json = json.loads(template_json)

        if not isinstance(template_json, dict) or not template_json:
            logger.warning(
                "[DOC_CLASSIFY] Template JSON is empty or not a dict — "
                "returning empty taxonomy"
            )
            return []

        doc_types = []
        for category_name, category_list in template_json.items():
            if not category_name or not isinstance(category_name, str):
                continue
            # category_list is always a list with at least one entry
            if not isinstance(category_list, list) or not category_list:
                continue
            # A category is active if its first (or any) entry has isActive=true
            is_active = any(
                cat.get("isActive", True)
                for cat in category_list
                if isinstance(cat, dict)
            )
            if is_active:
                doc_types.append(category_name.strip())

        if not doc_types:
            logger.warning(
                "[DOC_CLASSIFY] No active categories found in template — "
                "returning empty taxonomy"
            )
            return []

        logger.info(
            "[DOC_CLASSIFY] Taxonomy loaded from template: %d types: %s",
            len(doc_types), doc_types,
        )
        return doc_types

    except Exception as exc:
        logger.error("[DOC_CLASSIFY] Failed to parse taxonomy from template: %s", exc)
        return []


def build_full_text(ocr_pages: List[Dict[str, Any]]) -> str:
    """
    Concatenate all OCR page texts into one full-document string with
    === PAGE N === section markers.

    Args:
        ocr_pages: List of page dicts with 'page_number' and 'text' keys.

    Returns:
        Single string with all page texts concatenated.
    """
    parts = []
    for page in sorted(ocr_pages, key=lambda p: int(p.get("page_number") or 0)):
        page_num = page.get("page_number", "?")
        text = (page.get("text") or page.get("extracted_text") or "").strip()
        parts.append(f"=== PAGE {page_num} ===\n{text}")
    full_text = "\n\n".join(parts)
    logger.debug(
        "[DOC_CLASSIFY] Full text assembled: %d pages, %d chars",
        len(ocr_pages), len(full_text),
    )
    return full_text


def classify_document(
    full_text: str,
    total_pages: int,
    doc_types: List[str],
    *,
    base_url: str,
    model: str,
    api_key: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Send the full document text to the configured classification LLM in a
    single call.

    The model performs two tasks in one pass:
      1. Classifies the document type(s) from the user-defined taxonomy.
      2. Extracts patient name and date of birth as they appear in the document.

    The LLM endpoint, model name, and API key are all read from application
    settings (LLM_BASE_URL, LLM_MODEL, LLM_API_KEY)
    Max tokens and temperature are read from DOC_CLASSIFY_MAX_TOKENS and
    DOC_CLASSIFY_TEMPERATURE env vars with safe defaults.

    Args:
        full_text:   Complete OCR text of all pages concatenated.
        total_pages: Page count (used in the user prompt for context).
        doc_types:   Allowed classification labels (from user's template).
        base_url:    LLM API base URL (settings.llm_base_url).
        model:       Model name (settings.llm_model).
        api_key:     API key (settings.llm_api_key, optional for internal vLLM).

    Returns:
        Dict with keys:
          - "classified_types": List[str] — validated against doc_types taxonomy
          - "patients":         List[Dict] — each entry has {"patient_name": str|None,
                                             "date_of_birth": str|None}.
                                             dc1 responses are normalised into this shape
                                             (single-entry list or empty list).
    """
    # ── Resolve versioned prompt ────────────────────────────────────────────────
    prompt_version = settings.doc_classify_prompt_version
    prompt_cls     = DocClassifyPromptRegistry.get(prompt_version)

    type_list     = "\n".join(f"  - {t}" for t in doc_types)
    system_prompt = prompt_cls.SYSTEM_PROMPT_TEMPLATE.format(type_list=type_list)
    user_prompt   = prompt_cls.USER_PROMPT_TEMPLATE.format(
        total_pages=total_pages,
        full_text=full_text,
    )

    max_tokens  = _get_max_tokens()
    temperature = _get_temperature()

    logger.info(
        "[DOC_CLASSIFY] Calling classification LLM — "
        "prompt_version=%s, model=%s, types=%d, "
        "text_chars=%d, max_tokens=%d, temperature=%s",
        prompt_version, model, len(doc_types), len(full_text), max_tokens, temperature,
    )

    client = OpenAI(
        base_url=base_url,
        api_key=api_key or "dummy",
        timeout=120.0,
    )

    try:
        response = client.chat.completions.create(
            model=model,
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user",   "content": user_prompt},
            ],
            temperature=temperature,
            max_tokens=max_tokens,
        )
    except Exception as exc:
        logger.error("[DOC_CLASSIFY] GPT-OSS 120B API call failed: %s", exc)
        raise

    finish_reason = response.choices[0].finish_reason
    raw_content = response.choices[0].message.content

    logger.info(
        "[DOC_CLASSIFY] GPT-OSS 120B response — finish_reason=%s, content_len=%d",
        finish_reason,
        len(raw_content) if raw_content else 0,
    )

    if not raw_content:
        logger.warning(
            "[DOC_CLASSIFY] GPT-OSS 120B returned empty content "
            "(finish_reason=%s) — likely hit max_tokens.",
            finish_reason,
        )
        return {"classified_types": [], "patients": []}

    return _parse_and_validate(raw_content, doc_types)


def _parse_and_validate(raw_content: str, doc_types: List[str]) -> Dict[str, Any]:
    """
    Parse the JSON response from GPT-OSS 120B and validate/extract all fields.

    Handles two response shapes transparently:

    dc1 shape (flat single patient):
        {"types": [...], "patient_name": "John", "date_of_birth": "01/01/1990"}
        → normalised internally to patients=[{"patient_name": "John", "date_of_birth": "01/01/1990"}]

    dc2 shape (multi-patient array):
        {"types": [...], "patients": [{"patient_name": "...", "date_of_birth": "..."}]}
        → used as-is after per-entry validation

    Args:
        raw_content: Raw string returned by the model.
        doc_types:   The allowed labels the model was instructed to use.

    Returns:
        Dict with:
          - "classified_types": list of validated type strings (empty list on failure)
          - "patients":         list of {"patient_name": str|None, "date_of_birth": str|None}
                                Always a list — empty list when nothing found.

    Never raises — always returns a safe dict.
    """
    _empty: Dict[str, Any] = {"classified_types": [], "patients": []}

    # Strip markdown code fences if model added them despite instructions
    cleaned = raw_content.strip()
    if cleaned.startswith("```"):
        lines = cleaned.splitlines()
        cleaned = "\n".join(
            line for line in lines if not line.strip().startswith("```")
        ).strip()

    try:
        parsed = json.loads(cleaned)
    except json.JSONDecodeError as exc:
        logger.warning(
            "[DOC_CLASSIFY] JSON parse failed: %s — raw: %.200s",
            exc, raw_content,
        )
        return _empty

    if not isinstance(parsed, dict) or "types" not in parsed:
        logger.warning(
            "[DOC_CLASSIFY] Unexpected JSON structure (missing 'types' key): %s",
            parsed,
        )
        return _empty

    # ── 1. Validate classified types against allowed taxonomy ──────────────────
    raw_types = parsed.get("types", [])
    if not isinstance(raw_types, list):
        logger.warning("[DOC_CLASSIFY] 'types' field is not a list: %s", raw_types)
        validated_types = []
    else:
        allowed_lower = {t.lower(): t for t in doc_types}
        validated_types = []
        for t in raw_types:
            if not isinstance(t, str) or not t.strip():
                continue
            canonical = allowed_lower.get(t.strip().lower())
            if canonical:
                validated_types.append(canonical)
            else:
                logger.warning(
                    "[DOC_CLASSIFY] Model returned type '%s' not in taxonomy — skipping", t
                )
                # Do NOT append unknown types — strict closed-vocabulary

    logger.info("[DOC_CLASSIFY] Classification result: %s", validated_types)

    # ── 2. Extract patient info ────────────────────────────────────────────────
    #
    # dc2 shape: "patients" key present → list of {patient_name, date_of_birth} objects
    # dc1 shape: flat "patient_name" / "date_of_birth" keys → wrap into a one-element list
    # This keeps the return contract uniform regardless of which prompt version was used.

    patients: List[Dict[str, Any]] = []

    if "patients" in parsed:
        # ── dc2 path ────────────────────────────────────────────────────────
        raw_patients = parsed["patients"]
        if not isinstance(raw_patients, list):
            logger.warning(
                "[DOC_CLASSIFY] 'patients' field is not a list: %s", raw_patients
            )
        else:
            for idx, entry in enumerate(raw_patients):
                if not isinstance(entry, dict):
                    logger.warning(
                        "[DOC_CLASSIFY] patients[%d] is not a dict — skipping: %s",
                        idx, entry,
                    )
                    continue
                raw_name = entry.get("patient_name")
                raw_dob  = entry.get("date_of_birth")
                patient_name  = (
                    raw_name.strip() if isinstance(raw_name, str) and raw_name.strip()
                    else None
                )
                date_of_birth = (
                    raw_dob.strip() if isinstance(raw_dob, str) and raw_dob.strip()
                    else None
                )
                patients.append(
                    {"patient_name": patient_name, "date_of_birth": date_of_birth}
                )
    else:
        # ── dc1 path (backward compat) ───────────────────────────────────────
        raw_name = parsed.get("patient_name")
        raw_dob  = parsed.get("date_of_birth")
        patient_name  = (
            raw_name.strip() if isinstance(raw_name, str) and raw_name.strip()
            else None
        )
        date_of_birth = (
            raw_dob.strip() if isinstance(raw_dob, str) and raw_dob.strip()
            else None
        )
        if patient_name or date_of_birth:
            patients.append(
                {"patient_name": patient_name, "date_of_birth": date_of_birth}
            )

    logger.info(
        "[DOC_CLASSIFY] Patient info — %d patient(s) found",
        len(patients),
    )

    return {
        "classified_types": validated_types,
        "patients":         patients,
    }


def build_doc_classify_merged_data(
    *,
    file_id: int,
    document_id: Any,
    transaction_id: str,
    template_id: int,
    template_name: str,
    classified_types: List[str],
    patient_info: Dict[str, Any],
    total_pages: int,
    ocr_chars: int,
) -> Dict[str, Any]:
    """
    Build the merged_data envelope for a doc_classify run.

    This follows the same structure as build_ocr_only_merged_data() so the
    existing finalize pipeline can handle it without any changes.

    patient_info shape (dc2+):
        {
          "patients": [
            {"patient_name": "John Doe",   "date_of_birth": "03/15/1985"},
            {"patient_name": "Jane Smith", "date_of_birth": null}
          ]
        }

    Final document_output shape:
        {
          "document_classification": {
            "classified_types": ["Progress Note", "Lab Report"],
            "patient_info": {
              "patients": [
                {"patient_name": "John Doe", "date_of_birth": "03/15/1985"}
              ]
            },
            "total_pages": 4,
            "ocr_chars_extracted": 11465
          }
        }
    """
    return {
        "file_id": file_id,
        "document_id": document_id,
        "transaction_id": transaction_id,
        "template_id": template_id,
        "template_name": template_name,
        "template_type": TEMPLATE_TYPE_DOC_CLASSIFY,
        "processing_mode": TEMPLATE_TYPE_DOC_CLASSIFY,
        "document_output": {
            "document_classification": {
                "classified_types": classified_types,
                "patient_info": patient_info,
                "total_pages": total_pages,
                "ocr_chars_extracted": ocr_chars,
            }
        },
        "document_sources_coordinates": {},  # No highlighting for doc_classify
    }
