"""
Document processing workflow agents
All 4 agents in one file for Celery integration
v2.5: Added scan_agent for temporal page classification
"""
import asyncio
import json
import logging
import os
import time
import hashlib
from typing import Any, Dict
from app.services.ocr_factory import get_ocr_service
from app.utils.file_converter import convert_to_pdf, get_file_type
from app.services.llm.factory import LLMServiceFactory
from app.config.templates import DEFAULT_CATHETER_TEMPLATE, FIELD_DESCRIPTIONS, BATCH_CONFIG
from app.langgraph.state import WorkflowState
from app.db.sync_session import SessionLocal
from app.tasks.file_processing import calculate_pages_per_batch
from app.db.models.ocr_result import OCRResult
from app.db.models.batch_extraction import BatchExtraction
from app.db.models.final_result import FinalResult
from app.utils.output_restructure import restructure_to_template_format
from app.utils.json_response import extract_json_text
from app.services.observability import observability
from app.prompts.scan_prompt import get_scan_prompt
from app.services.runtime_cache import RuntimeLRUCache

logger = logging.getLogger(__name__)

SUPPORTED_PROMPT_VERSIONS = {"v2.7", "dv1"}
PROMPT_SELECTOR_CACHE_MAX_ENTRIES = int(os.getenv("PROMPT_SELECTOR_CACHE_MAX_ENTRIES", "512"))
PROMPT_SELECTOR_CACHE_TTL_SECONDS = int(os.getenv("PROMPT_SELECTOR_CACHE_TTL_SECONDS", "3600"))
_PROMPT_SELECTOR_CACHE: RuntimeLRUCache[str, Dict[str, Any]] = RuntimeLRUCache(
    max_entries=PROMPT_SELECTOR_CACHE_MAX_ENTRIES,
    ttl_seconds=PROMPT_SELECTOR_CACHE_TTL_SECONDS,
)


def get_sync_db():
    """Get synchronous database session"""
    db = SessionLocal()
    return db, OCRResult, BatchExtraction, FinalResult


def _get_env_prompt_fallback() -> str:
    """
    Read .env prompt version as fallback and normalize to supported set.
    """
    env_version = os.getenv("PROMPT_VERSION", "dv1").lower().strip()
    if env_version in SUPPORTED_PROMPT_VERSIONS:
        return env_version
    logger.warning(
        f"[PROMPT_SELECTOR] Unsupported env PROMPT_VERSION='{env_version}'. "
        f"Falling back to 'dv1'. Supported: {sorted(SUPPORTED_PROMPT_VERSIONS)}"
    )
    return "dv1"


def _get_effective_prompt_version(state: WorkflowState) -> str:
    """
    Per-document prompt version from selector with .env fallback.
    """
    selected = str(state.get("selected_prompt_version", "") or "").lower().strip()
    if selected in SUPPORTED_PROMPT_VERSIONS:
        return selected
    return _get_env_prompt_fallback()


def _build_template_selector_payload(original_template: Dict[str, Any]) -> str:
    """
    Build compact deterministic template summary for selector agent.
    """
    if not isinstance(original_template, dict) or not original_template:
        return "No template structure available."

    lines = []
    for category_name, category_list in original_template.items():
        if not isinstance(category_list, list) or not category_list:
            lines.append(f"- Category: {category_name} | context: (none) | parameters: (none)")
            continue

        item = category_list[0] if isinstance(category_list[0], dict) else {}
        category_ctx = str(item.get("category_medical_context", "") or "").strip()
        params = item.get("parameters", [])
        param_names = []
        if isinstance(params, list):
            for p in params:
                if isinstance(p, dict) and p.get("name") and p.get("isActive", True):
                    param_names.append(str(p["name"]))
        preview = ", ".join(param_names[:8])
        if len(param_names) > 8:
            preview += f", ...(+{len(param_names) - 8} more)"
        lines.append(
            f"- Category: {category_name} | context: {category_ctx or '(none)'} | "
            f"parameters: {preview or '(none)'}"
        )
    return "\n".join(lines)


def _build_hash(payload: Dict[str, Any]) -> str:
    normalized = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def _record_agent_timing(state: WorkflowState, key: str, duration_seconds: float) -> None:
    timings = state.get("agent_timings") or {}
    timings[key] = round(float(duration_seconds), 3)
    state["agent_timings"] = timings


async def _run_prompt_selector_agent(state: WorkflowState) -> Dict[str, Any]:
    """
    Agentic prompt selector using the same LLM service/model as mapping agent.
    Returns routing decision with .env fallback on any failure.
    """
    started_at = time.time()
    fallback = _get_env_prompt_fallback()
    template_id = state.get("template_id")
    template_name = str(state.get("template_name", "") or "").strip()
    template_primary_context = str(state.get("template_primary_context", "") or "").strip()
    template_cache_token = str(state.get("template_cache_token", "") or "").strip()
    original_template = state.get("original_template_structure", {}) or {}
    template_payload = _build_template_selector_payload(original_template)
    category_count = len(original_template) if isinstance(original_template, dict) else 0
    selector_payload_hash = _build_hash(
        {
            "template_name": template_name,
            "template_primary_context": template_primary_context,
            "template_payload": template_payload,
            "category_count": category_count,
            "fallback": fallback,
        }
    )
    selector_cache_key = f"{template_id}:{template_cache_token}:{selector_payload_hash}"

    cached_selection = _PROMPT_SELECTOR_CACHE.get(selector_cache_key)
    if cached_selection:
        latency_ms = int((time.time() - started_at) * 1000)
        logger.info(
            f"[CACHE] prompt_selector hit: template_id={template_id}, "
            f"cache_size={_PROMPT_SELECTOR_CACHE.size()}"
        )
        return {
            "selected_prompt_version": cached_selection.get("selected_prompt_version", fallback),
            "prompt_selection_reason": f"cache_hit:{cached_selection.get('prompt_selection_reason', 'cached')}",
            "prompt_selection_confidence": float(cached_selection.get("prompt_selection_confidence", 0.0) or 0.0),
            "prompt_selection_latency_ms": latency_ms,
        }

    logger.info("=" * 60)
    logger.info("[PROMPT_SELECTOR] Starting agentic prompt selection")
    logger.info(f"[PROMPT_SELECTOR] Template ID: {template_id}")
    logger.info(f"[PROMPT_SELECTOR] Template name: {template_name or '(unknown)'}")
    logger.info(
        f"[PROMPT_SELECTOR] Template primary context: "
        f"{'present' if template_primary_context else 'not_provided'}"
    )
    logger.info(f"[PROMPT_SELECTOR] Active categories passed to selector: {category_count}")
    logger.info(f"[PROMPT_SELECTOR] Fallback from .env: {fallback}")
    logger.info("=" * 60)

    selector_prompt = f"""You are a prompt-routing agent for medical extraction.
Select EXACTLY ONE global prompt version for this template from: ["v2.7", "dv1"].

Do not use static keyword triggers or template_id shortcuts.
Infer intent from the full template metadata and choose the best capability fit.

PROMPT CAPABILITY CARDS:
- v2.7:
  Strong current/active-state prioritization, aggressive temporal override behavior,
  strict handling of evolving values, and high precision evidence/page grounding.
  Best when template intent is predominantly active/current-state clinical extraction.
- dv1:
  Fully dynamic, context-driven temporal interpretation per category, broad template
  adaptability, and less domain-specialized assumptions.
  Best when template intent is generalized or includes mixed/explicit historical scopes.

DECISION METHOD (REQUIRED):
1. Infer the template's intended extraction behavior from:
   - template name
   - template primary context
   - category contexts
   - active parameters
2. Determine whether the OVERALL template intent is mostly current-active specialized
   or broader dynamic/mixed-temporal extraction.
3. Choose the single best-fit version for the ENTIRE template.
4. Provide a concise reason tied to metadata evidence.

TEMPLATE METADATA:
- template_id: {template_id}
- template_name: {template_name or "(not provided)"}
- template_primary_context: {template_primary_context or "(not provided)"}
- active_categories_and_parameters:
{template_payload}

Return STRICT JSON ONLY:
{{
  "selected_prompt_version": "v2.7 or dv1",
  "confidence": 0.0,
  "reason": "1-2 sentence evidence-based rationale"
}}"""

    try:
        llm_service = LLMServiceFactory.get_singleton()
        logger.info(f"[PROMPT_SELECTOR] Using model: {getattr(llm_service, 'model', 'unknown')}")

        response_text = await asyncio.wait_for(
            llm_service.generate(
                prompt=selector_prompt,
                temperature=0.0,
                max_tokens=280
            ),
            timeout=20.0
        )
        json_text = extract_json_text(response_text)
        parsed = json.loads(json_text)

        selected = str(parsed.get("selected_prompt_version", "")).lower().strip()
        confidence_raw = parsed.get("confidence", 0.0)
        reason = str(parsed.get("reason", "") or "").strip() or "selector_no_reason"

        try:
            confidence = float(confidence_raw)
        except (TypeError, ValueError):
            confidence = 0.0

        if selected not in SUPPORTED_PROMPT_VERSIONS:
            logger.warning(
                f"[PROMPT_SELECTOR] Invalid selector version '{selected}'. "
                f"Using fallback '{fallback}'."
            )
            selected = fallback
            reason = f"fallback_env_invalid_selector_output:{reason}"

        latency_ms = int((time.time() - started_at) * 1000)
        logger.info(
            f"[PROMPT_SELECTOR] Selected version={selected}, "
            f"confidence={confidence:.3f}, latency={latency_ms}ms, reason={reason}"
        )
        _PROMPT_SELECTOR_CACHE.set(
            selector_cache_key,
            {
                "selected_prompt_version": selected,
                "prompt_selection_reason": reason,
                "prompt_selection_confidence": confidence,
            },
        )
        logger.info(
            f"[CACHE] prompt_selector stored: template_id={template_id}, "
            f"cache_size={_PROMPT_SELECTOR_CACHE.size()}"
        )
        return {
            "selected_prompt_version": selected,
            "prompt_selection_reason": reason,
            "prompt_selection_confidence": confidence,
            "prompt_selection_latency_ms": latency_ms,
        }

    except Exception as e:
        latency_ms = int((time.time() - started_at) * 1000)
        logger.warning(
            f"[PROMPT_SELECTOR] Selector failed ({type(e).__name__}: {e}). "
            f"Using .env fallback '{fallback}'. latency={latency_ms}ms"
        )
        return {
            "selected_prompt_version": fallback,
            "prompt_selection_reason": f"fallback_env_selector_error:{type(e).__name__}",
            "prompt_selection_confidence": 0.0,
            "prompt_selection_latency_ms": latency_ms,
        }


@observability.trace_agent_step("ocr_agent", tags=["ocr", "document_processing"])
async def ocr_agent(state: WorkflowState) -> WorkflowState:
    """Agent 1: OCR - Extract text from document (PDF, DOCX, or image)"""
    agent_started_monotonic = time.monotonic()
    logger.info("=" * 60)
    logger.info("AGENT 1: OCR - Starting text extraction")
    logger.info("=" * 60)
    
    file_path = state["file_path"]
    file_id = int(state["file_id"])  # Convert to int for DB operations
    
    try:
        reuse_existing_ocr = bool(state.get("reuse_existing_ocr", False))
        existing_ocr_pages = state.get("existing_ocr_pages") or []

        if reuse_existing_ocr and existing_ocr_pages:
            logger.info("[OCR_AGENT] Reusing existing OCR pages for template run (no re-extraction)")
            selector_result = await _run_prompt_selector_agent(state)
            state["selected_prompt_version"] = selector_result.get("selected_prompt_version", _get_env_prompt_fallback())
            state["prompt_selection_reason"] = selector_result.get("prompt_selection_reason", "unknown")
            state["prompt_selection_confidence"] = float(selector_result.get("prompt_selection_confidence", 0.0) or 0.0)
            state["prompt_selection_latency_ms"] = int(selector_result.get("prompt_selection_latency_ms", 0) or 0)
            state["ocr_pages"] = existing_ocr_pages
            state["total_pages"] = len(existing_ocr_pages)
            from app.core.config import settings
            pages_per_batch = max(1, min(settings.llm_pages_per_batch, len(existing_ocr_pages) or 1))
            state["pages_per_batch"] = pages_per_batch
            total_batches = (len(existing_ocr_pages) + pages_per_batch - 1) // pages_per_batch
            state["total_batches"] = total_batches
            ocr_duration_seconds = time.monotonic() - agent_started_monotonic
            _record_agent_timing(state, "ocr_agent", ocr_duration_seconds)
            logger.info(f"[AGENT_TIMING] ocr_agent duration_seconds={ocr_duration_seconds:.3f}")
            return state

        # Convert non-PDF files (DOCX, images) to PDF for unified pipeline
        file_type = get_file_type(file_path)
        if file_type != 'pdf':
            logger.info(f"Detected {file_type} file, converting to PDF...")
            file_path = convert_to_pdf(file_path)
            logger.info(f"Converted to PDF: {file_path}")
        
        ocr_service = get_ocr_service()

        # Run prompt selector in parallel with OCR to avoid latency increase.
        # OCR is executed in a worker thread so selector LLM call can run concurrently.
        ocr_started_at = time.time()
        ocr_future = asyncio.to_thread(ocr_service.extract_text_from_pdf_parallel, file_path)
        selector_future = _run_prompt_selector_agent(state)
        ocr_pages, selector_result = await asyncio.gather(ocr_future, selector_future)
        ocr_latency_seconds = time.time() - ocr_started_at

        # Persist selector decision in workflow state for all downstream gates.
        state["selected_prompt_version"] = selector_result.get("selected_prompt_version", _get_env_prompt_fallback())
        state["prompt_selection_reason"] = selector_result.get("prompt_selection_reason", "unknown")
        state["prompt_selection_confidence"] = float(selector_result.get("prompt_selection_confidence", 0.0) or 0.0)
        state["prompt_selection_latency_ms"] = int(selector_result.get("prompt_selection_latency_ms", 0) or 0)
        logger.info(
            f"[PROMPT_SELECTOR] Decision persisted in state: "
            f"version={state['selected_prompt_version']}, "
            f"confidence={state['prompt_selection_confidence']:.3f}, "
            f"reason={state['prompt_selection_reason']}, "
            f"selector_latency={state['prompt_selection_latency_ms']}ms, "
            f"ocr_latency_seconds={ocr_latency_seconds:.3f}"
        )
        
        logger.info(f"OCR completed: {len(ocr_pages)} pages extracted")

        # Run quality check BEFORE opening the DB session so we know upfront
        # whether we need to update status to 'analyzing' or just save confidence.
        from app.services.ocr_validation import check_ocr_quality
        from app.core.config import settings as app_settings
        from app.db.models.file import FileInfo

        quality_passed, quality_reason, avg_confidence = check_ocr_quality(
            ocr_pages, app_settings
        )

        # ── Single DB session for all operations ──────────────────────────────
        db, OCRResult, _, _ = get_sync_db()
        try:
            # 1. Save OCR results (always, even on gate failure — useful for debugging)
            for page in ocr_pages:
                ocr_record = OCRResult(
                    file_id=file_id,
                    page_number=page['page_number'],
                    extracted_text=page['text'],
                    confidence=page['confidence'],
                    word_coordinates={
                        'words': page.get('words', []),
                        'image_dimensions': page.get('image_dimensions', {})
                    }
                )
                db.add(ocr_record)
            db.commit()
            logger.info("OCR results saved to database with word coordinates")

            # 2. Update FileInfo — confidence score always; status only on pass
            file_record = db.query(FileInfo).filter(FileInfo.id == file_id).first()
            if file_record:
                file_record.ocr_confidence_score = avg_confidence

                if not quality_passed:
                    # Gate failed — just persist confidence; file_processing.py handles status
                    logger.warning(
                        f"[OCR_QUALITY_GATE] Poor OCR quality for file {file_id}: {quality_reason}"
                    )
                    db.commit()

                    # Structured sentinel: equality check, no string parsing needed
                    state["error"] = "OCR_QUALITY_FAIL"
                    state["ocr_quality_reason"] = quality_reason
                    return state

                # Gate passed — update status to 'analyzing'
                if not reuse_existing_ocr:
                    file_record.upload_status = "analyzing"
                db.commit()
                if not reuse_existing_ocr:
                    logger.info("Status updated to 'analyzing' - AI agents starting work")

                # AIDA: Notify document status change (non-blocking)
                if not reuse_existing_ocr:
                    try:
                        from app.services.aida_service import notify_document_status_change
                        from app.db.session import AsyncSessionLocal
                        async with AsyncSessionLocal() as aida_session:
                            await notify_document_status_change(file_id=file_id, db=aida_session)
                        logger.info(f"[AIDA] Status change notification triggered for file {file_id} (analyzing)")
                    except Exception as aida_error:
                        logger.warning(f"[AIDA] Failed to trigger status change notification for file {file_id}: {aida_error}")

        except Exception as db_error:
            db.rollback()
            logger.error(f"Failed to save OCR results / update file record: {str(db_error)}")
            raise
        finally:
            db.close()
        # ── End single DB session ─────────────────────────────────────────────

        # Update state
        state["ocr_pages"] = ocr_pages
        state["total_pages"] = len(ocr_pages)

        # v2.5: Dynamically calculate pages per batch based on document size
        # Honor LLM_PAGES_PER_BATCH env (capped by total pages so we never page-batch more than exists).
        from app.core.config import settings
        pages_per_batch = max(1, min(settings.llm_pages_per_batch, len(ocr_pages) or 1))
        state["pages_per_batch"] = pages_per_batch
        total_batches = (len(ocr_pages) + pages_per_batch - 1) // pages_per_batch
        state["total_batches"] = total_batches

        logger.info(f"OCR complete: {len(ocr_pages)} pages -> {total_batches} batches ({pages_per_batch} pages/batch)")
        ocr_duration_seconds = time.monotonic() - agent_started_monotonic
        _record_agent_timing(state, "ocr_agent", ocr_duration_seconds)
        logger.info(f"[AGENT_TIMING] ocr_agent duration_seconds={ocr_duration_seconds:.3f}")

        return state


    except Exception as e:
        logger.exception(
            "[OCR_AGENT] Failed for file_id=%s provider flow during extraction: %s",
            file_id,
            str(e),
        )
        state["error"] = f"OCR failed: {type(e).__name__}: {str(e)}"
        ocr_duration_seconds = time.monotonic() - agent_started_monotonic
        _record_agent_timing(state, "ocr_agent", ocr_duration_seconds)
        logger.info(f"[AGENT_TIMING] ocr_agent duration_seconds={ocr_duration_seconds:.3f}")
        raise



@observability.trace_agent_step("scan_agent", tags=["scan", "temporal", "document_processing"])
async def scan_agent(state: WorkflowState) -> WorkflowState:
    """
    v2.5 Scan Agent: Pass 1 of two-pass architecture.
    Reads the full document and classifies each page as current or historical.
    Identifies the latest encounter date for multi-document PDFs.
    
    If scan fails or returns invalid data, defaults to all pages as current.
    This agent is only active when effective prompt version is v2.5.
    """
    agent_started_monotonic = time.monotonic()
    prompt_version = _get_effective_prompt_version(state)
    
    # Skip scan agent for non-v2.5 versions (v2.6 processes all pages without scan)
    if prompt_version not in ("v2.5",):
        logger.info(f"[SCAN_AGENT] Skipping scan agent - not v2.5 mode (version: {prompt_version})")
        all_pages = list(range(1, state["total_pages"] + 1))
        state["current_pages"] = all_pages
        state["scan_result"] = {"document_type": "single_encounter", "skipped": True}
        state["cumulative_evidence"] = {}
        scan_duration_seconds = time.monotonic() - agent_started_monotonic
        _record_agent_timing(state, "scan_agent", scan_duration_seconds)
        logger.info(f"[AGENT_TIMING] scan_agent duration_seconds={scan_duration_seconds:.3f}")
        return state
    
    logger.info("=" * 60)
    logger.info("SCAN AGENT (v2.5): Pass 1 - Document Classification")
    logger.info("=" * 60)
    
    total_pages = state["total_pages"]
    ocr_pages = state["ocr_pages"]
    all_page_numbers = list(range(1, total_pages + 1))
    
    try:
        # Build full document text with page markers
        full_text_parts = []
        for page in ocr_pages:
            full_text_parts.append(f"--- PAGE {page['page_number']} ---\n{page['text']}")
        full_text = "\n\n".join(full_text_parts)
        
        logger.info(f"[SCAN_AGENT] Sending {total_pages} pages ({len(full_text)} characters) to LLM for classification")
        
        # Call LLM with scan prompt — NO system_prompt (model returns None with system role)
        # Match mapping agent format: user-only message, temperature 0.1
        scan_prompt = get_scan_prompt(full_text, total_pages)
        start_time = time.time()
        
        llm_service = LLMServiceFactory.get_singleton()
        
        # Retry up to 3 times — safety net for transient failures
        response_text = None
        max_retries = 3
        for attempt in range(1, max_retries + 1):
            try:
                response_text = await llm_service.generate(
                    prompt=scan_prompt,
                    temperature=0.1,
                    max_tokens=4096
                )
                if response_text:
                    break
                logger.warning(f"[SCAN_AGENT] Attempt {attempt}/{max_retries}: vLLM returned empty response, retrying...")
            except Exception as retry_err:
                logger.warning(f"[SCAN_AGENT] Attempt {attempt}/{max_retries} failed: {retry_err}")
            
            if attempt < max_retries:
                await asyncio.sleep(2)
        
        processing_time_ms = int((time.time() - start_time) * 1000)
        
        if not response_text:
            raise Exception(f"vLLM returned None content after {max_retries} attempts")
        
        logger.info(f"[SCAN_AGENT] LLM response received in {processing_time_ms}ms")
        logger.info(f"[SCAN_AGENT] Raw response length: {len(response_text)} characters")
        
        # Parse JSON response
        try:
            cleaned = extract_json_text(response_text)
            scan_result = json.loads(cleaned)
        except json.JSONDecodeError as json_err:
            logger.error(f"[SCAN_AGENT] Failed to parse scan response as JSON: {json_err}")
            logger.error(f"[SCAN_AGENT] Response content: {response_text[:500]}")
            logger.info(f"[SCAN_AGENT] Defaulting to all pages as current due to JSON parse failure")
            state["current_pages"] = all_page_numbers
            state["scan_result"] = {"error": "json_parse_failure", "raw_response": response_text[:500]}
            state["cumulative_evidence"] = {}
            return state
        
        # Structural validation of scan result
        current_pages = scan_result.get("current_pages", [])
        
        # Validate current_pages is a list of valid integers
        if not isinstance(current_pages, list):
            logger.error(f"[SCAN_AGENT] current_pages is not a list: {type(current_pages)}. Defaulting to all pages.")
            current_pages = all_page_numbers
        else:
            # Filter to valid page numbers only
            valid_pages = []
            for p in current_pages:
                if isinstance(p, int) and 1 <= p <= total_pages:
                    valid_pages.append(p)
                else:
                    logger.warning(f"[SCAN_AGENT] Invalid page number in scan result: {p} (total pages: {total_pages}). Skipping.")
            current_pages = valid_pages
        
        # Safety check: if scan returned 0 current pages, default to all
        if len(current_pages) == 0:
            logger.warning(f"[SCAN_AGENT] Scan returned 0 current pages. This is likely a hallucination. Defaulting to all {total_pages} pages.")
            current_pages = all_page_numbers
        
        # Log results
        historical_pages = scan_result.get("historical_pages", [])
        latest_date = scan_result.get("latest_encounter_date", None)
        doc_type = scan_result.get("document_type", "unknown")
        summary = scan_result.get("summary", "")
        
        logger.info(f"[SCAN_AGENT] Classification complete:")
        logger.info(f"[SCAN_AGENT]   Document type: {doc_type}")
        logger.info(f"[SCAN_AGENT]   Latest encounter date: {latest_date}")
        logger.info(f"[SCAN_AGENT]   Current pages: {current_pages} ({len(current_pages)} pages)")
        logger.info(f"[SCAN_AGENT]   Historical pages: {historical_pages} ({len(historical_pages)} pages)")
        logger.info(f"[SCAN_AGENT]   Summary: {summary}")
        logger.info(f"[SCAN_AGENT]   Processing time: {processing_time_ms}ms")
        
        # Recalculate batches based on current pages only
        pages_per_batch = state["pages_per_batch"]
        total_batches = (len(current_pages) + pages_per_batch - 1) // pages_per_batch
        
        logger.info(f"[SCAN_AGENT] Recalculated batches: {len(current_pages)} current pages / {pages_per_batch} per batch = {total_batches} batches")
        
        # Update state
        state["current_pages"] = sorted(current_pages)
        state["scan_result"] = scan_result
        state["cumulative_evidence"] = {}
        state["total_batches"] = total_batches
        state["current_batch_index"] = 0  # Reset batch index for extraction pass
        scan_duration_seconds = time.monotonic() - agent_started_monotonic
        _record_agent_timing(state, "scan_agent", scan_duration_seconds)
        logger.info(f"[AGENT_TIMING] scan_agent duration_seconds={scan_duration_seconds:.3f}")
        return state
        
    except Exception as e:
        logger.error(f"[SCAN_AGENT] Scan agent failed with error: {str(e)}")
        logger.error(f"[SCAN_AGENT] Error type: {type(e).__name__}")
        logger.info(f"[SCAN_AGENT] Defaulting to all {total_pages} pages as current due to scan failure")
        
        state["current_pages"] = all_page_numbers
        state["scan_result"] = {"error": str(e), "error_type": type(e).__name__}
        state["cumulative_evidence"] = {}
        scan_duration_seconds = time.monotonic() - agent_started_monotonic
        _record_agent_timing(state, "scan_agent", scan_duration_seconds)
        logger.info(f"[AGENT_TIMING] scan_agent duration_seconds={scan_duration_seconds:.3f}")
        return state


@observability.trace_agent_step("mapping_agent", tags=["mapping", "extraction", "document_processing"])
async def mapping_agent(state: WorkflowState) -> WorkflowState:
    """
    Agent 2 (Phase 1): Intelligent Mapping with Context Carryforward
    Processes ONE batch per call, gets called in a loop until all batches done
    """
    logger.info("=" * 60)
    logger.info("AGENT 2: MAPPING (Phase 1) - Context-Aware Extraction")
    logger.info("=" * 60)
    batch_started_monotonic = time.monotonic()
    
    file_id = int(state["file_id"])
    ocr_pages = state["ocr_pages"]
    current_batch_index = state["current_batch_index"]
    pages_per_batch = state["pages_per_batch"]
    total_pages = state["total_pages"]
    
    # v2.5: Use current_pages filter if available (from scan agent)
    current_pages_filter = state.get("current_pages", None)
    prompt_version = _get_effective_prompt_version(state)
    logger.info(
        f"[MAPPING_AGENT] Effective prompt version: {prompt_version} "
        f"(reason={state.get('prompt_selection_reason', 'n/a')}, "
        f"confidence={state.get('prompt_selection_confidence', 0.0)})"
    )
    
    if prompt_version in ("v2.5", "v2.6", "v2.7", "dv1") and current_pages_filter:
        # Filter OCR pages to only current pages (v2.5: scan-filtered, v2.6: all pages = no-op)
        filtered_pages = [p for p in ocr_pages if p['page_number'] in current_pages_filter]
        logger.info(f"[MAPPING_AGENT] {prompt_version} mode: Filtered to {len(filtered_pages)} current pages out of {len(ocr_pages)} total")
    else:
        filtered_pages = ocr_pages
    
    # Get current batch from filtered pages
    start_idx = current_batch_index * pages_per_batch
    end_idx = min(start_idx + pages_per_batch, len(filtered_pages))
    current_batch = filtered_pages[start_idx:end_idx]
    
    logger.info(f"Processing batch {current_batch_index + 1}/{state['total_batches']}")
    logger.info(f"Pages in this batch: {[p['page_number'] for p in current_batch]}")
    
    # Defensive check: Ensure batch is not empty
    if not current_batch:
        logger.error(f"[MAPPING_AGENT] Empty batch encountered at index {current_batch_index}. Skipping.")
        # Increment to prevent infinite loop
        state["current_batch_index"] += 1
        return state
    try:
        # Prepare clean batch text (no coordinates to save tokens/context)
        batch_text_parts = []
        for page in current_batch:
            # Send clean text for better extraction accuracy and 80% smaller prompt
            page_content = f"--- Page {page['page_number']} ---\n{page['text']}"
            batch_text_parts.append(page_content)
        
        batch_text = "\n\n".join(batch_text_parts)
        
        logger.info(f"Batch text length (with coordinates): {len(batch_text)} characters")
        
        # Get page range string (safe now - we know batch is not empty)
        first_page = current_batch[0]['page_number']
        last_page = current_batch[-1]['page_number']
        page_range = f"{first_page}-{last_page}"
        
        # NEW v2.2: Use template context from workflow state (loaded once upstream)
        template_context = state.get("template_context", "") or ""
        original_template = state.get("original_template_structure", {})
        if template_context:
            logger.info("[MAPPING_AGENT] Template context found in workflow state")
        else:
            logger.info("[MAPPING_AGENT] No template context provided - using category names and parameters")
        
        # Call LLM with context
        start_time = time.time()
        llm_service = LLMServiceFactory.get_singleton()
        result = await llm_service.extract_with_context(
            template=state["template_config"],
            new_pages_text=batch_text,
            current_json=state["cumulative_json"],
            cumulative_context=state["cumulative_context"],
            current_page_range=page_range,
            total_pages=total_pages,
            original_template=original_template,  # NEW v2.2: Full category structure
            template_context=template_context,  # NEW v2.2: Template-level context
            prompt_version=prompt_version,
        )
        processing_time_ms = int((time.time() - start_time) * 1000)

        logger.info(f"Batch {page_range} processed in {processing_time_ms / 1000:.3f}s")
        logger.info(f"Updated JSON: {result['updated_json']}")
        
        # Save to database (audit trail)
        db, _, BatchExtraction, _ = get_sync_db()
        try:
            batch_record = BatchExtraction(
                file_id=file_id,
                batch_number=current_batch_index,
                page_range=page_range,
                batch_data=result['updated_json'],  # Save updated JSON
                processing_time_ms=processing_time_ms
            )
            db.add(batch_record)
            db.commit()
            logger.info(f"Batch {page_range} saved to database")
        except Exception as db_error:
            logger.error(f"Failed to save batch: {str(db_error)}")
            db.rollback()
        finally:
            db.close()
        
        # Update state with new cumulative values
        # Smart Persistence Merge: prevent accidental clearing of previously found values
        new_json = result.get("updated_json", {})
        if not state.get("cumulative_json"):
            state["cumulative_json"] = {}
            
        for field, new_value in new_json.items():
            # Check if new value is empty
            is_empty = (
                new_value is None
                or (isinstance(new_value, list) and not new_value)
                or (isinstance(new_value, str) and not new_value.strip())
            )
                
            if not is_empty:
                # Accept new non-empty value (Update/Replace)
                state["cumulative_json"][field] = new_value
            else:
                # LLM returned empty - preserve old value if it exists
                old_value = state["cumulative_json"].get(field)
                if old_value:
                    logger.info(f"Persistence: Preserving existing value for '{field}' (LLM returned empty)")
                else:
                    state["cumulative_json"][field] = ""
                    
        state["cumulative_context"] = result.get("context", "")
        
        # v2.5/v2.6: Collect evidence from extraction response
        if prompt_version in ("v2.5", "v2.6", "v2.7", "dv1") and "evidence" in result:
            if not state.get("cumulative_evidence"):
                state["cumulative_evidence"] = {}
            
            batch_evidence = result.get("evidence", {})
            if isinstance(batch_evidence, dict):
                for category, evidence_items in batch_evidence.items():
                    if not isinstance(evidence_items, list):
                        logger.warning(f"[MAPPING_AGENT] Evidence for category '{category}' is not a list: {type(evidence_items)}. Skipping.")
                        continue
                    if category not in state["cumulative_evidence"]:
                        state["cumulative_evidence"][category] = []
                    state["cumulative_evidence"][category].extend(evidence_items)
                
                logger.info(f"[MAPPING_AGENT] Evidence collected for {len(batch_evidence)} categories from batch {current_batch_index + 1}")
            else:
                logger.warning(f"[MAPPING_AGENT] Evidence field is not a dict: {type(batch_evidence)}. Skipping evidence collection for this batch.")
        
        # Legacy: Store source notes for non-v2.5 versions
        if "source_notes" in result:
            if "field_source_notes" not in state:
                state["field_source_notes"] = {}
            state["field_source_notes"].update(result["source_notes"])
        
        state["current_batch_index"] += 1
        
        # Also update legacy fields for compatibility
        if "batch_results" not in state or state["batch_results"] is None:
            state["batch_results"] = []
        state["batch_results"].append(result["updated_json"])

        batch_duration_seconds = time.monotonic() - batch_started_monotonic
        mapping_total_seconds = float((state.get("agent_timings") or {}).get("mapping_agent_total", 0.0))
        mapping_total_seconds += batch_duration_seconds
        _record_agent_timing(state, "mapping_agent_total", mapping_total_seconds)
        logger.info(f"[AGENT_TIMING] mapping_agent batch={current_batch_index + 1} duration_seconds={batch_duration_seconds:.3f}")
        logger.info(f"[AGENT_TIMING] mapping_agent total_duration_seconds={mapping_total_seconds:.3f}")

        logger.info(f"[MAPPING_AGENT] Batch {current_batch_index + 1} complete. Moving to next batch...")
        
        return state
        
    except Exception as e:
        logger.exception(
            "[MAPPING_AGENT] Failed for file_id=%s batch=%s page_range=%s prompt_version=%s: %s",
            file_id,
            current_batch_index + 1,
            page_range if 'page_range' in locals() else "unknown",
            prompt_version,
            str(e),
        )
        state["error"] = f"Mapping failed: {type(e).__name__}: {str(e)}"
        batch_duration_seconds = time.monotonic() - batch_started_monotonic
        mapping_total_seconds = float((state.get("agent_timings") or {}).get("mapping_agent_total", 0.0))
        mapping_total_seconds += batch_duration_seconds
        _record_agent_timing(state, "mapping_agent_total", mapping_total_seconds)
        logger.info(f"[AGENT_TIMING] mapping_agent batch={current_batch_index + 1} duration_seconds={batch_duration_seconds:.3f}")
        logger.info(f"[AGENT_TIMING] mapping_agent total_duration_seconds={mapping_total_seconds:.3f}")
        raise


@observability.trace_agent_step("merge_agent", tags=["merge", "batch_processing", "document_processing"])
async def merge_agent(state: WorkflowState) -> WorkflowState:
    """Agent 3: Intelligent Merge - Combine batch results using llama3"""
    logger.info("=" * 60)
    logger.info("AGENT 3: MERGE - Combining batch results")
    logger.info("=" * 60)
    
    file_id = int(state["file_id"])  # Convert to int for DB operations
    batch_results = state["batch_results"]
    
    try:
        # If only one batch, use it directly
        if len(batch_results) == 1:
            merged_result = batch_results[0]
            logger.info("Only 1 batch, using it directly")
        else:
            # Use LLM to intelligently merge multiple batches
            logger.info(f"Merging {len(batch_results)} batches using llama3...")
            
            merged_result = await LLMServiceFactory.get_singleton().merge_batch_results(
                batch_results=batch_results,
                template=state["template_config"]  # ← Use dynamic template from state
            )
            
            logger.info("Batches merged successfully")
        
        logger.info(f"Merged result: {merged_result}")
        
        # Save to database
        db, _, _, FinalResult = get_sync_db()
        try:
            final_record = FinalResult(
                file_id=file_id,
                merged_data=merged_result,
                validation_passed=False  # Will be updated by validation agent
            )
            db.add(final_record)
            db.commit()
            logger.info("Merged result saved to database")
            
        except Exception as db_error:
            db.rollback()
            logger.error(f"Failed to save merged result: {str(db_error)}")
            raise
        finally:
            db.close()
        
        # Update state
        state["merged_result"] = merged_result
        
        return state
        
    except Exception as e:
        logger.error(f"Merge Agent failed: {str(e)}")
        state["error"] = f"Merge failed: {str(e)}"
        raise


@observability.trace_agent_step("validation_agent", tags=["validation", "format_check", "document_processing"])
async def validation_agent(state: WorkflowState) -> WorkflowState:
    """
    Agent 3 (Phase 1): Format Validation + Dynamic Restructuring
    1. Validates flat extraction has all required fields
    2. Restructures output to match original template format (Type 1 or Type 2)
    3. Saves structured output to database
    """
    logger.info("=" * 60)
    logger.info("AGENT 3: VALIDATION (Phase 1) - Format Check + Restructure")
    logger.info("=" * 60)
    agent_started_monotonic = time.monotonic()
    
    file_id = int(state["file_id"])
    cumulative_json = state["cumulative_json"]
    template_config = state["template_config"]
    original_template = state["original_template_structure"]
    
    try:
        logger.info("Validating final JSON format...")
        
        # Format validation only
        validation_passed = True
        validation_errors = []
        
        # NEW v2.2+: Detect if output is category-level (not parameter-level)
        prompt_version = _get_effective_prompt_version(state)
        is_category_output = prompt_version in ["v2.2", "v2.3", "v2.4", "v2.5", "v2.6", "v2.7", "dv1"]
        logger.info(
            f"[VALIDATION_AGENT] Effective prompt version: {prompt_version} "
            f"(reason={state.get('prompt_selection_reason', 'n/a')}, "
            f"confidence={state.get('prompt_selection_confidence', 0.0)})"
        )
        
        # Check if cumulative_json contains category names (not parameters)
        if not is_category_output:
            # Try to auto-detect based on output structure
            if original_template:
                category_names = set(original_template.keys())
                output_keys = set(cumulative_json.keys())
                # If most keys match category names, it's category output
                matches = len(category_names & output_keys)
                if matches > len(output_keys) * 0.5:  # More than 50% match
                    is_category_output = True
                    logger.info(f"Auto-detected category-level output ({matches} category matches)")
        
        if is_category_output:
            # V2.2: Category-level output - validate against categories
            logger.info("V2.2 mode: Validating category-level output")
            
            # For v2.2, we expect category names as keys
            if original_template:
                expected_categories = set(original_template.keys())
                actual_keys = set(cumulative_json.keys())
                
                # CRITICAL: Remove ALL non-category fields (parameters)
                # Keep ONLY fields that match category names
                category_only_output = {key: value for key, value in cumulative_json.items() if key in expected_categories}
                
                # Replace cumulative_json with category-only output
                removed_fields = actual_keys - expected_categories
                if removed_fields:
                    logger.info(f"V2.2: Removed {len(removed_fields)} parameter fields, keeping only {len(category_only_output)} categories")
                    logger.debug(f"Removed fields: {removed_fields}")
                
                cumulative_json.clear()
                cumulative_json.update(category_only_output)
                
                # Check if we have category names
                missing_categories = expected_categories - set(cumulative_json.keys())
                
                if missing_categories:
                    logger.info(f"Categories not extracted: {missing_categories}")
                    # Add missing categories as empty strings
                    for cat in missing_categories:
                        cumulative_json[cat] = ""
                
                # Calculate confidence based on categories filled
                filled_categories = sum(1 for v in cumulative_json.values() 
                                      if v and (isinstance(v, list) or str(v).strip()))
                total_categories = len(expected_categories)
                confidence_score = (filled_categories / total_categories * 100) if total_categories > 0 else 0
                
                logger.info(f"Categories filled: {filled_categories}/{total_categories}")
                logger.info(f"Confidence: {confidence_score:.1f}%")
            else:
                # No original template - just check for filled values
                filled_fields = sum(1 for v in cumulative_json.values() 
                                  if v and (isinstance(v, list) or str(v).strip()))
                confidence_score = (filled_fields / len(cumulative_json) * 100) if cumulative_json else 0
                logger.info(f"Fields filled: {filled_fields}/{len(cumulative_json)}")
                logger.info(f"Confidence: {confidence_score:.1f}%")
        
        else:
            # OLD BEHAVIOR: Parameter-level output - validate against flattened template
            logger.info("V2/V2.1 mode: Validating parameter-level output")
            
            # Check 1: All template fields present
            for field_name in template_config.keys():
                if field_name not in cumulative_json:
                    validation_passed = False
                    validation_errors.append(f"Missing field: {field_name}")
                    logger.error(f"Missing field: {field_name}")
                else:
                    logger.info(f"Field '{field_name}' present")
            
            # Check 2: No extra fields
            extra_fields = [field_name for field_name in cumulative_json.keys() 
                           if field_name not in template_config]
            
            for field_name in extra_fields:
                logger.warning(f"Extra field '{field_name}' will be removed")
                del cumulative_json[field_name]
            
            # Calculate simple confidence (% of fields filled)
            filled_fields = sum(1 for v in cumulative_json.values() if v and str(v).strip())
            total_fields = len(cumulative_json)
            confidence_score = (filled_fields / total_fields * 100) if total_fields > 0 else 0
            
            logger.info(f"Fields filled: {filled_fields}/{total_fields}")
            logger.info(f"Confidence: {confidence_score:.1f}%")
        
        # NEW: Restructure output to match original template format (only for non-v2.2)
        if not is_category_output:
            logger.info("Restructuring output to match template format...")
            restructured_output = restructure_to_template_format(
                flat_extraction=cumulative_json,
                original_template=original_template
            )
            logger.info(f"Restructuring complete - output type: {type(restructured_output)}")
        else:
            # V2.2: Already in category format, no restructuring needed
            logger.info("V2.2: Output already in category format, skipping restructure")
            # Set to cumulative_json as fallback in case document_output creation fails
            restructured_output = cumulative_json

        
        # NEW v2.2: Create document_output format for intelligent agents
        logger.info("Creating document_output format (v2.2)...")
        
        # Import models for metadata extraction
        from app.db.models.file import FileInfo
        from app.db.models.template import Template
        from app.db.models.transaction import TransactionBlock
        from app.utils.output_restructure import restructure_to_document_output
        
        # Get file info to extract document_id and transaction relationship
        db_meta, _, _, _ = get_sync_db()
        try:
            file_info = db_meta.query(FileInfo).filter(FileInfo.id == file_id).first()
            if not file_info:
                logger.error(f"File info not found for file_id={file_id}")
                raise ValueError(f"File info not found for file_id={file_id}")
            
            # Extract document_id
            document_id = file_info.document_id if file_info.document_id else ""
            
            # Extract transaction_id from block relationship
            transaction_id = ""
            if file_info.block_id:
                block = db_meta.query(TransactionBlock).filter(TransactionBlock.id == file_info.block_id).first()
                if block and block.transaction_id:
                    transaction_id = block.transaction_id
            
            # Get template_id from state
            template_id = state.get("template_id", 0)
            
            logger.info(f"Metadata extracted - file_id={file_id}, document_id={document_id}, transaction_id={transaction_id}, template_id={template_id}")
            
            # Create document_output format
            if is_category_output:
                # V2.2: Use category data directly
                logger.info(f"Restructuring to document_output format for file_id={file_id}, template_id={template_id}")
                final_output = {
                    "file_id": file_id,
                    "document_id": document_id,
                    "transaction_id": transaction_id,
                    "template_id": template_id,
                    "template_name": state.get("template_name", ""),
                    "document_output": cumulative_json  # Use categories directly!
                }
                logger.info(f"Document output created with {len(cumulative_json)} categories")
            else:
                # Old format: Use restructure function
                final_output = restructure_to_document_output(
                    flat_extraction=cumulative_json,
                    file_id=file_id,
                    document_id=document_id,
                    transaction_id=transaction_id,
                    template_id=template_id
                )
                if isinstance(final_output, dict):
                    final_output["template_name"] = state.get("template_name", "")
            
            logger.info("Document output format created successfully")
            
        except Exception as meta_error:
            logger.error(f"Failed to create document_output format: {meta_error}")
            # Fallback to restructured_output if document_output creation fails
            final_output = restructured_output
        finally:
            db_meta.close()
        

        # Validate and clean source_notes / evidence before saving
        field_source_notes = state.get("field_source_notes", {})
        cleaned_source_notes = {}
        
        if field_source_notes:
            logger.info(f"[VALIDATION_AGENT] Validating source_notes ({len(field_source_notes)} entries)")
            
            if not isinstance(field_source_notes, dict):
                logger.warning(f"[VALIDATION_AGENT] Invalid source_notes format: {type(field_source_notes)} - expected dict")
                field_source_notes = {}
            else:
                for key, value in field_source_notes.items():
                    if "page" in key.lower() and key not in template_config.keys():
                        logger.warning(f"[VALIDATION_AGENT] Malformed source_note key: '{key}' - discarding (should be field name, not source)")
                        continue
                    elif key in template_config.keys():
                        cleaned_source_notes[key] = value
                    else:
                        logger.warning(f"[VALIDATION_AGENT] source_note key '{key}' not in template - keeping as-is")
                        cleaned_source_notes[key] = value
            
            logger.info(f"[VALIDATION_AGENT] Source notes validated ({len(cleaned_source_notes)} valid entries)")
        
        # Prepare final result with document_output format
        state["merged_result"] = final_output
        state["validation_passed"] = validation_passed
        state["validation_errors"] = validation_errors
        state["confidence_score"] = confidence_score
        
        # Save to database
        db, _, _, FinalResult = get_sync_db()
        try:
            # Check if record exists
            final_result = db.query(FinalResult).filter(FinalResult.file_id == file_id).first()
            
            # Build extraction_metadata with evidence (v2.5) or source_notes (older versions)
            extraction_metadata = {
                "source_notes": cleaned_source_notes,
                "prompt_version": prompt_version,
                "prompt_selection_reason": state.get("prompt_selection_reason", ""),
                "prompt_selection_confidence": state.get("prompt_selection_confidence", 0.0),
                "prompt_selection_latency_ms": state.get("prompt_selection_latency_ms", 0),
            }
            
            # v2.5/v2.6: Include evidence and current_pages in extraction_metadata
            if prompt_version in ("v2.5", "v2.6", "v2.7", "dv1"):
                cumulative_evidence = state.get("cumulative_evidence", {})
                current_pages_list = state.get("current_pages", [])
                scan_result_data = state.get("scan_result", {})
                
                # v2.7: Clean up stale evidence - only keep entries for values in final output
                if prompt_version in ("v2.7", "dv1"):
                    logger.info(f"[VALIDATION_AGENT][v2.7] Starting stale evidence cleanup")
                    total_before = sum(len(items) for items in cumulative_evidence.values())
                    
                    # Build set of all final values from cumulative_json
                    final_values = set()
                    for category, value in cumulative_json.items():
                        if isinstance(value, list):
                            for v in value:
                                if v:
                                    final_values.add((category, v))
                        elif isinstance(value, str) and value.strip():
                            final_values.add((category, value))
                    
                    logger.info(f"[VALIDATION_AGENT][v2.7] Final output has {len(final_values)} values across all categories")
                    
                    # Filter evidence to only keep entries matching final values
                    cleaned_evidence = {}
                    for category, items in cumulative_evidence.items():
                        kept = []
                        for item in items:
                            evidence_value = item.get("value", "")
                            if (category, evidence_value) in final_values:
                                kept.append(item)
                            else:
                                logger.info(f"[VALIDATION_AGENT][v2.7] Removing stale evidence for category '{category}' - not in final output")
                        if kept:
                            cleaned_evidence[category] = kept
                    
                    total_after = sum(len(items) for items in cleaned_evidence.values())
                    removed = total_before - total_after
                    logger.info(f"[VALIDATION_AGENT][v2.7] Evidence cleanup complete: {total_before} entries before, {total_after} after, {removed} stale entries removed")
                    
                    cumulative_evidence = cleaned_evidence
                
                extraction_metadata["evidence"] = cumulative_evidence
                extraction_metadata["current_pages"] = current_pages_list
                extraction_metadata["scan_result"] = scan_result_data
                # Log evidence summary
                total_evidence_items = sum(len(items) for items in cumulative_evidence.values())
                logger.info(f"[VALIDATION_AGENT] v2.5 extraction_metadata:")
                logger.info(f"[VALIDATION_AGENT]   Evidence categories: {len(cumulative_evidence)}")
                logger.info(f"[VALIDATION_AGENT]   Total evidence items: {total_evidence_items}")
                logger.info(f"[VALIDATION_AGENT]   Current pages: {current_pages_list}")
                logger.info(f"[VALIDATION_AGENT]   Scan document type: {scan_result_data.get('document_type', 'unknown')}")
                logger.info(
                    f"[VALIDATION_AGENT]   Prompt selected: {prompt_version} "
                    f"(reason={state.get('prompt_selection_reason', 'n/a')}, "
                    f"confidence={state.get('prompt_selection_confidence', 0.0)}, "
                    f"selector_latency_ms={state.get('prompt_selection_latency_ms', 0)})"
                )

            if final_result:
                # Update existing with document_output format (v2.2)
                final_result.merged_data = final_output
                final_result.validation_passed = validation_passed
                final_result.validation_errors = validation_errors if validation_errors else None
                final_result.confidence_score = confidence_score
                final_result.extraction_metadata = extraction_metadata
            else:
                # Create new with document_output format (v2.2)
                final_result = FinalResult(
                    file_id=file_id,
                    merged_data=final_output,
                    validation_passed=validation_passed,
                    validation_errors=validation_errors if validation_errors else None,
                    confidence_score=confidence_score,
                    extraction_metadata=extraction_metadata
                )
                db.add(final_result)
            
            db.commit()
            logger.info("Final result saved to database")
        
        except Exception as db_error:
            db.rollback()
            logger.error(f"Failed to save final result: {str(db_error)}")
            raise
        finally:
            db.close()
        
        if validation_passed:
            logger.info("VALIDATION PASSED - Format is correct")
        else:
            logger.warning(f"VALIDATION ISSUES: {', '.join(validation_errors)}")
        validation_duration_seconds = time.monotonic() - agent_started_monotonic
        _record_agent_timing(state, "validation_agent", validation_duration_seconds)
        logger.info(f"[AGENT_TIMING] validation_agent duration_seconds={validation_duration_seconds:.3f}")
        return state
        
    except Exception as e:
        logger.error(f"Validation Agent failed: {str(e)}")
        state["error"] = f"Validation failed: {str(e)}"
        validation_duration_seconds = time.monotonic() - agent_started_monotonic
        _record_agent_timing(state, "validation_agent", validation_duration_seconds)
        logger.info(f"[AGENT_TIMING] validation_agent duration_seconds={validation_duration_seconds:.3f}")
        raise
