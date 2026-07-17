import logging
import os
import shutil
import asyncio
import time
import json
import hashlib
from datetime import datetime, timezone, timedelta
from typing import Any, Dict, Optional, List, Tuple
from app.core.celery import celery
from celery import shared_task
from celery.exceptions import SoftTimeLimitExceeded, TimeLimitExceeded
from sqlalchemy.orm import Session
from kombu.exceptions import OperationalError as KombuOperationalError

from app.core.config import settings
from app.db.models import (
    FileInfo,
    UploadStatus,
    FileAudit,
    FileSource,
    Template,
    TemplateType,
    User,
    FileTemplateRun,
    TemplateRunResult,
    TemplateRunBatchExtraction,
    BatchExtraction,
    FinalResult,
    OCRResult,
)
from app.db.models.audit import FileAuditStatus
from app.db.sync_session import SessionLocal
from app.db.session import AsyncSessionLocal
from sqlalchemy import select, func
from app.db.models import TransactionBlock
from app.utils.transaction_status import update_transaction_status_by_db_id_sync
from app.tasks.audit_tasks import (
    create_completion_audit_log_task, 
    create_completion_audit_log_sync,
    create_failure_audit_log_task, 
    create_failure_audit_log_sync,
    create_status_update_audit_log_task,
    create_status_update_audit_log_sync
)
from app.utils.template_utils import get_template_name_for_file
from app.utils.template_loader import TemplateNotFoundError
from app.utils.file_converter import is_supported_file
from app.utils.ocr_only import (
    TEMPLATE_TYPE_DEFAULT,
    TEMPLATE_TYPE_EXTRACTION,
    TEMPLATE_TYPE_OCR_ONLY,
    TEMPLATE_TYPE_DOC_CLASSIFY,
    TEMPLATE_TYPE_SIGNATURE_DETECTION,
    aggregate_template_type,
    build_ocr_only_merged_data,
    is_ocr_only_template_type,
    is_doc_classify_template_type,
    is_signature_detection_template_type,
    normalize_template_type,
)
from app.services.doc_classify_service import (
    extract_doc_types_from_template,
    build_full_text,
    classify_document as doc_classify_document,
    build_doc_classify_merged_data,
)
from app.services.signature_detection_service import (
    run_signature_detection_pipeline,
    build_signature_detection_merged_data,
)
from app.services.runtime_cache import RuntimeLRUCache

# Langfuse observability integration
from app.services.observability import observability, trace_celery_task, trace_langgraph_workflow, get_current_trace_id

logger = logging.getLogger(__name__)

TEMPLATE_CACHE_MAX_ENTRIES = int(os.getenv("TEMPLATE_CACHE_MAX_ENTRIES", "256"))
TEMPLATE_CACHE_TTL_SECONDS = int(os.getenv("TEMPLATE_CACHE_TTL_SECONDS", "3600"))
_TEMPLATE_BUNDLE_CACHE: RuntimeLRUCache[str, Dict[str, Any]] = RuntimeLRUCache(
    max_entries=TEMPLATE_CACHE_MAX_ENTRIES,
    ttl_seconds=TEMPLATE_CACHE_TTL_SECONDS,
)


def _format_failure_reason(error: Exception) -> str:
    """Create a concise but explicit failure reason for audit visibility."""
    error_type = type(error).__name__
    error_message = str(error).strip() or "no error message"
    return f"{error_type}: {error_message}"


def _to_utc_iso(dt_obj: Optional[datetime]) -> str:
    if not dt_obj:
        return ""
    if dt_obj.tzinfo is None:
        dt_obj = dt_obj.replace(tzinfo=timezone.utc)
    return dt_obj.astimezone(timezone.utc).isoformat()


def _normalized_template_hash(template_obj: Any) -> str:
    normalized = json.dumps(template_obj or {}, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def calculate_pages_per_batch(total_pages: int) -> int:
    """
    v2.5: Dynamically calculate pages per batch based on document size.
    
    Strategy:
    - Small docs (1-10 pages): 2 pages/batch (thorough extraction)
    - Medium docs (11-30 pages): 3 pages/batch
    - Large docs (31-50 pages): 4 pages/batch
    - Very large docs (51+ pages): 5 pages/batch (max)
    """
    if total_pages <= 10:
        return 2
    elif total_pages <= 30:
        return 3
    elif total_pages <= 50:
        return 4
    else:
        return min(5, max(2, total_pages // 10))


class ValidationError(Exception):
    """Non-retryable validation errors (bad input)"""
    pass


# =====================================================
# DB SESSION
# =====================================================
def get_db() -> Session:
    return SessionLocal()


# =====================================================
# TRANSACTION STATUS UPDATE HELPER
# =====================================================
def update_transaction_status_sync_helper(transaction_db_id: int) -> None:
    """
    Helper to update a transaction's status synchronously.
    Eliminates asyncio.run() from Celery tasks.
    """
    try:
        update_transaction_status_by_db_id_sync(transaction_db_id)
        logger.info(f"[TRANSACTION] Successfully updated status for transaction db_id={transaction_db_id}")
    except Exception as e:
        logger.error(f"[TRANSACTION] Failed to update status for transaction db_id={transaction_db_id}: {e}")


# =====================================================
# FAILURE HANDLER
# =====================================================
def _move_file_to_failed(file: FileInfo, failure_timestamp: datetime) -> str:
    """
    Private helper to move a file to the failed directory and return the new path.
    """
    failed_dir = os.path.join(settings.storage_path, "failed")
    os.makedirs(failed_dir, exist_ok=True)

    # Use unique name for failed directory to avoid collisions
    timestamp_str = failure_timestamp.strftime("%Y%m%d_%H%M%S")
    failed_filename = f"{file.secure_filename}_{timestamp_str}_{file.id}"
    failed_path = os.path.join(failed_dir, failed_filename)

    if file.file_path and os.path.exists(file.file_path):
        try:
            # Clean up orphaned .converted.pdf before moving (for DOCX/image uploads)
            converted_path = file.file_path + '.converted.pdf'
            if os.path.exists(converted_path):
                os.remove(converted_path)
                logger.info(f"[_move_file_to_failed] Cleaned up converted PDF: {converted_path}")
            
            shutil.move(file.file_path, failed_path)
            logger.info(f"[_move_file_to_failed] Successfully moved file {file.id} to {failed_path}")
            return failed_path
        except Exception as move_error:
            logger.exception(f"[_move_file_to_failed] Failed to move file {file.id} to failed directory: {move_error}")
            return file.file_path
    else:
        logger.warning(
            f"[_move_file_to_failed] Source file missing for file {file.id}; path={file.file_path}"
        )
        return file.file_path


def fail_file(db: Session, file: FileInfo, error: str, stage: str, status: UploadStatus = None):
    """
    Enhanced failure handler that moves files to failed folder and updates status.
    
    Args:
        status: Override the failure status. Defaults to UploadStatus.failed.
                Pass UploadStatus.ocr_failed for OCR quality gate failures.
    """
    # Capture consistent timestamp for all failure-related timestamps
    failure_timestamp = datetime.now(timezone.utc)

    logger.error(
        f"[FAIL_FILE] Handling failure for file {file.id} ({file.original_filename}) - "
        f"stage={stage}, previous_status={file.upload_status.value if file.upload_status else None}, error={error}"
    )

    # Move file to failed storage
    file.file_path = _move_file_to_failed(file, failure_timestamp)
    
    # Store old status for audit and transaction updates
    old_status = file.upload_status
    file.upload_status = status if status is not None else UploadStatus.failed
    file.error_message = f"[{stage}] {error}"
    file.completed_at = failure_timestamp
    file.updated_at = failure_timestamp
    
    try:
        db.commit()
    except Exception as db_error:
        logger.error(f"[FAIL_FILE] Failed to commit status for file {file.id}: {db_error}")
        db.rollback()
        raise

    # AIDA: Notify document status change (background task)
    try:
        from app.tasks.aida_notification_task import notify_aida_document_status_task
        notify_aida_document_status_task.delay(file.id)
    except Exception as aida_error:
        logger.warning(f"[AIDA] Failed to queue notification for file {file.id}: {aida_error}")

    # AUDIT: Log failure (SYNC)
    try:
        template_name = get_template_name_for_file(db, file)
        create_failure_audit_log_sync(
            user_id=file.user_id,
            file_id=file.id,
            template_name=template_name,
            old_status=old_status.value if old_status else None,
            failure_reason=error,
            failure_stage=stage,
            trace_id=file.trace_id,
            failed_at=failure_timestamp,
            new_status=file.upload_status.value
        )
    except Exception as audit_error:
        logger.warning(f"[AUDIT] Failed to create failure audit log for file {file.id}: {audit_error}")

    # Update transaction status immediately when file fails (SYNC)
    try:
        if file.block_id:
            raw_tx_id = db.scalar(
                select(TransactionBlock.transaction_fk).where(TransactionBlock.id == file.block_id)
            )
            if raw_tx_id is not None:
                update_transaction_status_sync_helper(int(raw_tx_id))
    except Exception as tx_error:
        logger.error(f"[TRANSACTION] Failed helper update for file {file.id}: {tx_error}")

    # AIDA: Notify process report (background task)
    try:
        from app.tasks.aida_notification_task import notify_aida_process_report_task
        notify_aida_process_report_task.delay(file.id, success=False, error_message=error)
    except Exception as aida_error:
        logger.warning(f"[AIDA] Failed to queue failure process report for file {file.id}: {aida_error}")

    logger.info(f"[FAIL_FILE] Completed failure handling for file {file.id}")


def mark_highlight_failed(db: Session, file: FileInfo, error: str, stage: str) -> None:
    """
    Mark a file whose extraction succeeded but PDF highlighting failed.
    Moves the file to the failed directory to ensure it's tracked as a failure,
    but keeps the status as highlight_failed to indicate the JSON is still valid.
    """
    failure_timestamp = datetime.now(timezone.utc)
    old_status = file.upload_status

    logger.error(
        f"[HIGHLIGHT_FAIL] Marking file {file.id} ({file.original_filename}) as highlight_failed - "
        f"stage={stage}, previous_status={old_status.value if old_status else None}, error={error}"
    )

    # Move all terminal failures, including highlight failures, to failed storage.
    file.file_path = _move_file_to_failed(file, failure_timestamp)

    file.upload_status = UploadStatus.highlight_failed
    file.error_message = f"[{stage}] {error}"
    file.completed_at = failure_timestamp
    file.updated_at = failure_timestamp

    try:
        db.commit()
    except Exception as db_error:
        logger.exception(f"[HIGHLIGHT_FAIL] Failed to commit highlight_failed for file {file.id}: {db_error}")
        db.rollback()
        raise

    try:
        template_name = get_template_name_for_file(db, file)
        create_failure_audit_log_sync(
            user_id=file.user_id,
            file_id=file.id,
            template_name=template_name,
            old_status=old_status.value if old_status else None,
            failure_reason=error,
            failure_stage=stage,
            trace_id=file.trace_id,
            failed_at=failure_timestamp,
            new_status=UploadStatus.highlight_failed.value,
        )
    except Exception as audit_error:
        logger.exception(f"[AUDIT] Failed to create highlight failure audit log for file {file.id}: {audit_error}")

    try:
        if file.block_id:
            raw_tx_id = db.scalar(
                select(TransactionBlock.transaction_fk).where(TransactionBlock.id == file.block_id)
            )
            if raw_tx_id is not None:
                update_transaction_status_sync_helper(int(raw_tx_id))
    except Exception as tx_error:
        logger.error(f"[TRANSACTION] Failed helper update for highlight failure file {file.id}: {tx_error}")

    try:
        from app.tasks.aida_notification_task import notify_aida_document_status_task
        notify_aida_document_status_task.delay(file.id)
    except Exception as aida_error:
        logger.warning(f"[AIDA] Failed to queue highlight_failed notification for file {file.id}: {aida_error}")


# =====================================================
# BROKER CONNECTION HEALTH CHECK
# =====================================================
def check_broker_connection() -> bool:
    try:
        inspect = celery.control.inspect()
        stats = inspect.stats()
        return stats is not None
    except Exception as e:
        logger.warning(f"[BROKER] Connection check failed: {e}")
        return False


# =====================================================
# SAFE TASK ENQUEUE WITH ERROR HANDLING
# =====================================================
def safe_enqueue_task(task_func, args=None, kwargs=None, queue=None, priority=0, max_retries=3):
    args = args or []
    kwargs = kwargs or {}
    
    for attempt in range(max_retries):
        try:
            if not check_broker_connection():
                if attempt < max_retries - 1:
                    time.sleep(2**attempt)
                    continue
                return None
            
            return task_func.apply_async(args=args, kwargs=kwargs, queue=queue, priority=priority)
            
        except KombuOperationalError as e:
            if attempt < max_retries - 1:
                time.sleep(2**attempt)
                continue
            return None
        except Exception:
            return None
    return None


# =====================================================
# ENTRY POINT (CALLED FROM API)
# =====================================================
def process_uploaded_file(file_id: int):
    db = get_db()
    file = None
    try:
        file = db.get(FileInfo, file_id)
        if not file: return
        
        # Granular priority mapping: 0=highest (10), 1=9, ... 10=0, >10=0
        celery_priority = max(0, 10 - (file.priority if file.priority is not None else 0))
        task_result = safe_enqueue_task(
            task_func=validate_file_task,
            args=[file_id],
            kwargs={"session_id": file.session_id},
            queue="upload_queue",
            priority=celery_priority
        )
        
        if task_result is None:
            fail_file(db, file, "Broker connection failed", "routing")
            return None
        return file_id
    except Exception as e:
        if file:
            fail_file(db, file, f"Routing error: {e}", "routing")
        raise
    finally:
        db.close()


# =====================================================
# STAGE 1 — PREPROCESS (VALIDATE FIRST, THEN MOVE)
# =====================================================
@celery.task(name="file.validate_file_task", bind=True, max_retries=3)
@trace_celery_task("validate_file")
def validate_file_task(self, file_id: int):
    db = get_db()
    file = None
    try:
        file = db.get(FileInfo, file_id)
        if not file or file.upload_status not in (UploadStatus.pending, UploadStatus.uploaded): return

        if file.file_size <= 0: raise ValidationError("File size must be > 0")
        if not os.path.exists(file.file_path): raise ValidationError("File not found")
        
        # Validate file type (PDF, DOCX, JPG, PNG, JPEG)
        if not is_supported_file(file.original_filename):
            raise ValidationError(f"Unsupported file type. Supported: PDF, DOCX, JPG, PNG, JPEG")

        # Set status to pending and commit before logging to Audit
        file.upload_status = UploadStatus.pending
        file.updated_at = datetime.now(timezone.utc)
        db.commit()

        # AUDIT: Log pending status (SYNC to ensure it persists before queued)
        try:
            template_name = get_template_name_for_file(db, file)
            create_status_update_audit_log_sync(
                user_id=file.user_id,
                file_id=file.id,
                action='STATUS_CHANGE',
                template_name=template_name,
                new_status='pending',
                trace_id=file.trace_id
            )
        except Exception as e:
            logger.warning(f"[AUDIT] Failed to log pending status: {e}")

        file.upload_status = UploadStatus.queued
        file.updated_at = datetime.now(timezone.utc)
        db.commit()

        # AIDA Notification
        try:
            from app.tasks.aida_notification_task import notify_aida_document_status_task
            notify_aida_document_status_task.delay(file.id)
        except Exception as e:
            logger.warning(f"[AIDA] Failed to queue 'queued' status notification for file {file.id}: {e}")

        # AUDIT: Log queued status
        try:
            template_name = get_template_name_for_file(db, file)
            create_status_update_audit_log_sync(
                user_id=file.user_id,
                file_id=file.id,
                action='STATUS_CHANGE',
                template_name=template_name,
                new_status='queued',
                trace_id=file.trace_id
            )
        except Exception as e:
            logger.warning(f"[AUDIT] Failed to queue 'queued' status update for file {file.id}: {e}")

        # Granular priority mapping: 0=highest (10), 1=9, ... 10=0, >10=0
        celery_priority = max(0, 10 - (file.priority if file.priority is not None else 0))
        process_document_task.apply_async(
            args=[file.id], 
            kwargs={"session_id": file.session_id},
            queue="process_queue", 
            priority=celery_priority
        )
        return file.id

    except ValidationError as e:
        db.rollback()
        if file: fail_file(db, file, e, "preprocess")
        return None
    except (SoftTimeLimitExceeded, TimeLimitExceeded) as e:
        db.rollback()
        if file:
            fail_file(db, file, f"Celery task time limit exceeded: {e}", "preprocess_timeout")
        return None
    except Exception as e:
        db.rollback()
        logger.exception(f"[PREPROCESS] Validation task failed for file {file_id}: {e}")
        raise self.retry(exc=e, countdown=10)
    finally:
        db.close()


def _load_template_bundle(db: Session, template_id: int) -> Dict[str, Any]:
    from app.utils.template_loader import load_template_config

    template_record = db.query(Template).filter(
        Template.template_id == template_id,
        Template.is_deleted == False,
        Template.is_active == True
    ).first()
    if not template_record:
        raise TemplateNotFoundError(
            f"Template with ID {template_id} not found or is inactive. "
            f"Please ensure the template exists and is active."
        )

    template_hash = _normalized_template_hash(template_record.template)
    template_updated_at_iso = _to_utc_iso(template_record.updated_at)
    template_cache_token = (
        f"{template_record.template_id}:{template_record.version}:{template_updated_at_iso}:{template_hash}"
    )
    template_bundle_key = f"template_bundle:{template_cache_token}"

    template_bundle = _TEMPLATE_BUNDLE_CACHE.get(template_bundle_key)
    if template_bundle is None:
        logger.info(f"[CACHE] template_bundle miss: template_id={template_id}")
        template_config, field_descriptions, original_template = load_template_config(template_id)
        template_bundle = {
            "template_config": template_config,
            "field_descriptions": field_descriptions,
            "original_template_structure": original_template,
            "template_name": template_record.template_name or "",
            "template_type_id": template_record.template_type_id,
            "template_type": _template_type_code_from_id(db, template_record.template_type_id),
            "template_primary_context": template_record.primary_medical_context or "",
            "template_context": template_record.primary_medical_context or "",
            "template_cache_token": template_cache_token,
        }
        _TEMPLATE_BUNDLE_CACHE.set(template_bundle_key, template_bundle)
        logger.info(
            f"[CACHE] template_bundle stored: template_id={template_id}, "
            f"cache_size={_TEMPLATE_BUNDLE_CACHE.size()}"
        )
    else:
        logger.info(
            f"[CACHE] template_bundle hit: template_id={template_id}, "
            f"cache_size={_TEMPLATE_BUNDLE_CACHE.size()}"
        )
    return template_bundle


def _default_template_type_id(db: Session) -> int:
    template_type_id = (
        db.query(TemplateType.id)
        .filter(TemplateType.code == TEMPLATE_TYPE_DEFAULT)
        .scalar()
    )
    if template_type_id is None:
        raise RuntimeError("Default template type is not configured. Run scripts/add_template_type.sql.")
    return int(template_type_id)


def _template_type_code_from_id(db: Session, template_type_id: Optional[int]) -> str:
    if not template_type_id:
        return TEMPLATE_TYPE_DEFAULT
    code = (
        db.query(TemplateType.code)
        .filter(TemplateType.id == template_type_id)
        .scalar()
    )
    return normalize_template_type(code)


def _template_type_from_db(db: Session, template_id: Optional[int]) -> str:
    if not template_id:
        return TEMPLATE_TYPE_DEFAULT
    row = (
        db.query(TemplateType.code)
        .join(Template, Template.template_type_id == TemplateType.id)
        .filter(Template.template_id == template_id)
        .scalar()
    )
    return normalize_template_type(row)


def _template_run_type(db: Session, template_run: FileTemplateRun) -> str:
    raw_run_type = getattr(getattr(template_run, "template_type", None), "code", None)
    if raw_run_type:
        return normalize_template_type(raw_run_type)
    if getattr(template_run, "template_type_id", None):
        return _template_type_code_from_id(db, template_run.template_type_id)
    return _template_type_from_db(db, template_run.template_id)


def _build_initial_state(
    file: FileInfo,
    processing_path: str,
    template_id: int,
    template_bundle: Dict[str, Any],
    user_id: Optional[int],
    reuse_existing_ocr: bool,
    existing_ocr_pages: Optional[List[Dict[str, Any]]],
) -> Dict[str, Any]:
    initial_state = {
        "file_id": str(file.id),
        "template_id": template_id,
        "file_path": processing_path,
        "template_config": template_bundle["template_config"],
        "field_descriptions": template_bundle["field_descriptions"],
        "original_template_structure": template_bundle["original_template_structure"],
        "template_name": template_bundle["template_name"],
        "template_primary_context": template_bundle["template_primary_context"],
        "template_context": template_bundle["template_context"],
        "template_cache_token": template_bundle["template_cache_token"],
        "ocr_pages": [],
        "total_pages": 0,
        "current_batch_index": 0,
        "total_batches": 0,
        "pages_per_batch": settings.llm_pages_per_batch,
        "cumulative_json": template_bundle["template_config"].copy(),
        "cumulative_context": "",
        "field_source_notes": {},
        "validation_passed": False,
        "validation_errors": [],
        "confidence_score": 0.0,
        "processing_time": 0.0,
        "error": "",
        "current_pages": [],
        "scan_result": {},
        "cumulative_evidence": {},
        "selected_prompt_version": os.getenv("PROMPT_VERSION", "dv1").lower(),
        "prompt_selection_reason": "initial_env_default",
        "prompt_selection_confidence": 0.0,
        "prompt_selection_latency_ms": 0,
        "agent_timings": {},
        "reuse_existing_ocr": reuse_existing_ocr,
        "existing_ocr_pages": existing_ocr_pages or [],
    }
    initial_state["user_id"] = user_id or file.user_id
    return initial_state


def _average_ocr_confidence(ocr_pages: List[Dict[str, Any]]) -> Optional[float]:
    confidence_values = [
        float(page.get("confidence"))
        for page in ocr_pages or []
        if page.get("confidence") is not None
    ]
    if not confidence_values:
        return None
    return sum(confidence_values) / len(confidence_values)


def _extract_and_persist_ocr_pages(
    db: Session,
    file: FileInfo,
    processing_path: str,
) -> Tuple[List[Dict[str, Any]], bool, str, Optional[float]]:
    """
    Run OCR without invoking the mapping/validation workflow and persist OCR rows.
    Returns (ocr_pages, quality_passed, quality_reason, avg_confidence).
    """
    from app.services.ocr_factory import get_ocr_service
    from app.services.ocr_validation import check_ocr_quality
    from app.utils.file_converter import convert_to_pdf
    from app.core.config import settings as app_settings

    pdf_path = convert_to_pdf(processing_path)
    ocr_service = get_ocr_service()
    ocr_pages = ocr_service.extract_text_from_pdf_parallel(pdf_path)
    quality_passed, quality_reason, avg_confidence = check_ocr_quality(
        ocr_pages,
        app_settings,
    )

    db.query(OCRResult).filter(OCRResult.file_id == file.id).delete(synchronize_session=False)
    for page in ocr_pages:
        db.add(
            OCRResult(
                file_id=file.id,
                page_number=page["page_number"],
                extracted_text=page["text"],
                confidence=page.get("confidence"),
                word_coordinates={
                    "words": page.get("words", []),
                    "image_dimensions": page.get("image_dimensions", {}),
                },
            )
        )

    file.ocr_confidence_score = avg_confidence
    db.commit()
    logger.info(
        "[OCR_ONLY] OCR results saved for file %s: pages=%s, avg_confidence=%s",
        file.id,
        len(ocr_pages or []),
        avg_confidence,
    )
    return ocr_pages, quality_passed, quality_reason, avg_confidence


def _ensure_template_runs(db: Session, file: FileInfo) -> List[FileTemplateRun]:
    runs = db.query(FileTemplateRun).filter(FileTemplateRun.file_id == file.id).order_by(FileTemplateRun.selection_order.asc()).all()
    if runs:
        if not settings.enable_multi_template_combined_output:
            primary_runs = [run for run in runs if run.is_primary]
            return primary_runs[:1] if primary_runs else runs[:1]
        return runs

    template = db.query(Template).filter(Template.template_id == file.template_id).first()
    template_name = template.template_name if template else "Unknown Template"
    template_type_id = template.template_type_id if template else _default_template_type_id(db)
    run = FileTemplateRun(
        file_id=file.id,
        template_id=file.template_id,
        template_name=template_name,
        template_type_id=template_type_id,
        selection_order=1,
        is_primary=True,
        status="pending",
    )
    db.add(run)
    db.commit()
    return [run]


def _copy_run_batches(db: Session, file_id: int, template_run_id: int, min_batch_row_id: int) -> None:
    db.query(TemplateRunBatchExtraction).filter(
        TemplateRunBatchExtraction.template_run_id == template_run_id
    ).delete(synchronize_session=False)
    db.commit()

    new_batches = db.query(BatchExtraction).filter(
        BatchExtraction.file_id == file_id,
        BatchExtraction.id > min_batch_row_id
    ).order_by(BatchExtraction.id.asc()).all()

    for batch in new_batches:
        db.add(
            TemplateRunBatchExtraction(
                template_run_id=template_run_id,
                batch_number=batch.batch_number,
                page_range=batch.page_range,
                batch_data=batch.batch_data,
                confidence=batch.confidence,
                processing_time_ms=batch.processing_time_ms,
            )
        )
    db.commit()


def _to_category_coordinates(collected_coordinates: Dict[str, List[Dict[str, Any]]], colors_by_category: Dict[str, str]) -> Dict[str, Any]:
    document_sources_coordinates: Dict[str, Any] = {}
    for category, coord_list in collected_coordinates.items():
        evidence_map: Dict[Tuple[str, str, int, str], Dict[str, Any]] = {}
        for coord in coord_list:
            key = (
                coord.get("value", ""),
                coord.get("evidence_text", ""),
                coord.get("page", 0),
                coord.get("section", ""),
            )
            if key not in evidence_map:
                evidence_map[key] = {
                    "value": coord.get("value", ""),
                    "page": coord.get("page", 0),
                    "section": coord.get("section", ""),
                    "evidence_text": coord.get("evidence_text", ""),
                    "highlights": [],
                    "_seen_bboxes": set(),
                }
            bbox = coord.get("bbox", [])
            bbox_key = tuple(bbox) if bbox else ()
            if bbox_key and bbox_key not in evidence_map[key]["_seen_bboxes"]:
                evidence_map[key]["_seen_bboxes"].add(bbox_key)
                evidence_map[key]["highlights"].append({"bbox": bbox})

        for item in evidence_map.values():
            item.pop("_seen_bboxes", None)

        document_sources_coordinates[category] = {
            "color": colors_by_category.get(category, ""),
            "evidence": list(evidence_map.values())
        }
    return document_sources_coordinates


# =====================================================
# STAGE 2 — OCR VALIDATION AND FINALIZE (MOVE → COMPLETED)
# =====================================================
@celery.task(name="file.process_document_task", bind=True, max_retries=3)
@trace_celery_task("process_document")
def process_document_task(self, file_id: int, user_id: Optional[int] = None, session_id: Optional[str] = None):
    db = get_db()
    file = None
    try:
        file = db.get(FileInfo, file_id)
        if not file or file.upload_status not in (UploadStatus.queued, UploadStatus.processing): return

        file.upload_status = UploadStatus.processing
        file.updated_at = datetime.now(timezone.utc)
        db.commit()

        # Set status to analyzing and commit before logging to Audit
        file.upload_status = UploadStatus.analyzing
        file.updated_at = datetime.now(timezone.utc)
        db.commit()

        # AUDIT: Log analyzing status (start of workflow - SYNC)
        try:
            template_name = get_template_name_for_file(db, file)
            create_status_update_audit_log_sync(
                user_id=file.user_id,
                file_id=file.id,
                action='STATUS_CHANGE',
                template_name=template_name,
                new_status='analyzing',
                trace_id=file.trace_id
            )
        except Exception as e:
            logger.warning(f"[AUDIT] Failed to log analyzing status: {e}")

        # AIDA Notification
        try:
            from app.tasks.aida_notification_task import notify_aida_document_status_task
            notify_aida_document_status_task.delay(file.id)
        except Exception as e:
            logger.warning(f"[AIDA] Failed to queue 'analyzing' status notification for file {file.id}: {e}")

        # AUDIT: Log processing status (REMOVED - Redundant with 'analyzing')
        # AIDA Notification already sent above

        # Move to processing/
        processing_dir = os.path.join(settings.storage_path, "processing")
        os.makedirs(processing_dir, exist_ok=True)
        processing_path = os.path.join(processing_dir, f"{file.secure_filename}_{file.id}")
        if os.path.exists(file.file_path):
            shutil.move(file.file_path, processing_path)
            file.file_path = processing_path
            db.commit()

        from app.langgraph.graph import enhanced_document_workflow

        template_runs = _ensure_template_runs(db, file)
        template_runs = sorted(template_runs, key=lambda r: (r.selection_order or 0, r.id))

        combined_results: List[Dict[str, Any]] = []
        template_runs_metadata: List[Dict[str, Any]] = []
        failed_templates: List[Dict[str, Any]] = []
        existing_ocr_pages: List[Dict[str, Any]] = []
        has_ocr_pages = False
        is_review_required = False


        for index, template_run in enumerate(template_runs):
            template_run.status = "processing"
            template_run.error_stage = None
            template_run.error_message = None
            db.commit()

            run_template_type = _template_run_type(db, template_run)
            if not getattr(template_run, "template_type_id", None):
                template = db.query(Template).filter(Template.template_id == template_run.template_id).first()
                template_run.template_type_id = template.template_type_id if template else _default_template_type_id(db)
                db.commit()

            if is_ocr_only_template_type(run_template_type):
                try:
                    template_bundle = _load_template_bundle(db, template_run.template_id)
                    template_run.template_name = template_bundle["template_name"]
                    db.commit()

                    if has_ocr_pages:
                        ocr_pages_for_run = existing_ocr_pages
                        quality_passed = True
                        quality_reason = ""
                        avg_confidence = _average_ocr_confidence(ocr_pages_for_run)
                        logger.info(
                            "[OCR_ONLY] Reusing OCR pages for file %s template_id=%s",
                            file.id,
                            template_run.template_id,
                        )
                    else:
                        (
                            ocr_pages_for_run,
                            quality_passed,
                            quality_reason,
                            avg_confidence,
                        ) = _extract_and_persist_ocr_pages(db, file, processing_path)

                    if not quality_passed:
                        template_run.status = "failed"
                        template_run.error_stage = "ocr_quality"
                        template_run.error_message = quality_reason
                        db.commit()
                        logger.warning(
                            "[OCR_QUALITY_GATE] File %s failed OCR-only quality gate: %s",
                            file_id,
                            quality_reason,
                        )
                        fail_file(
                            db,
                            file,
                            f"Poor OCR quality — {quality_reason}",
                            "ocr_quality",
                            status=UploadStatus.ocr_failed,
                        )
                        return file_id

                    existing_ocr_pages = ocr_pages_for_run or []
                    has_ocr_pages = bool(existing_ocr_pages)

                    transaction_id = ""
                    if file.block_id:
                        block = db.query(TransactionBlock).filter(TransactionBlock.id == file.block_id).first()
                        if block and block.transaction_id:
                            transaction_id = block.transaction_id
                    document_id = file.document_id if file.document_id is not None else ""

                    run_merged_data = build_ocr_only_merged_data(
                        file_id=file.id,
                        document_id=document_id,
                        transaction_id=transaction_id,
                        template_id=template_run.template_id,
                        template_name=template_run.template_name or "",
                        ocr_pages=existing_ocr_pages,
                    )
                    run_extraction_metadata = {
                        "processing_mode": "ocr_only",
                        "template_type": TEMPLATE_TYPE_OCR_ONLY,
                        "ocr_pages_count": len(existing_ocr_pages),
                        "ocr_confidence_score": avg_confidence,
                    }

                    existing_run_result = db.query(TemplateRunResult).filter(
                        TemplateRunResult.template_run_id == template_run.id
                    ).first()
                    if existing_run_result:
                        existing_run_result.merged_data = run_merged_data
                        existing_run_result.extraction_metadata = run_extraction_metadata
                        existing_run_result.validation_passed = True
                        existing_run_result.validation_errors = None
                        existing_run_result.confidence_score = avg_confidence
                    else:
                        db.add(
                            TemplateRunResult(
                                template_run_id=template_run.id,
                                merged_data=run_merged_data,
                                extraction_metadata=run_extraction_metadata,
                                validation_passed=True,
                                validation_errors=None,
                                confidence_score=avg_confidence,
                            )
                        )

                    combined_results.append(
                        {
                            "run_status": "completed",
                            "template_id": template_run.template_id,
                            "template_name": template_run.template_name or "",
                            "template_type": TEMPLATE_TYPE_OCR_ONLY,
                            "processing_mode": "ocr_only",
                            "document_output": run_merged_data["document_output"],
                            "document_sources_coordinates": {},
                        }
                    )
                    template_runs_metadata.append(
                        {
                            "template_id": template_run.template_id,
                            "template_name": template_run.template_name or "",
                            "run_status": "completed",
                            "template_type": TEMPLATE_TYPE_OCR_ONLY,
                            "processing_mode": "ocr_only",
                            "extraction_metadata": run_extraction_metadata,
                        }
                    )
                    template_run.status = "completed"
                    db.commit()
                    continue
                except Exception as run_err:
                    err_msg = _format_failure_reason(run_err)
                    template_run.status = "failed"
                    template_run.error_stage = "ocr_only_extraction"
                    template_run.error_message = err_msg
                    db.commit()
                    failed_templates.append(
                        {
                            "template_id": template_run.template_id,
                            "template_name": template_run.template_name or "",
                            "template_type": TEMPLATE_TYPE_OCR_ONLY,
                            "processing_mode": "ocr_only",
                            "error": err_msg,
                        }
                    )
                    template_runs_metadata.append(
                        {
                            "template_id": template_run.template_id,
                            "template_name": template_run.template_name or "",
                            "run_status": "failed",
                            "template_type": TEMPLATE_TYPE_OCR_ONLY,
                            "processing_mode": "ocr_only",
                            "error": err_msg,
                            "extraction_metadata": {},
                        }
                    )
                    continue

            # ── doc_classify: PaddleVL OCR → GPT-OSS 120B single-shot classification ──
            elif is_doc_classify_template_type(run_template_type):
                try:
                    template_bundle = _load_template_bundle(db, template_run.template_id)
                    template_run.template_name = template_bundle["template_name"]
                    db.commit()

                    # Step 1: OCR — reuse pages from a prior run if available
                    if has_ocr_pages:
                        ocr_pages_for_run = existing_ocr_pages
                        avg_confidence = _average_ocr_confidence(ocr_pages_for_run)
                        logger.info(
                            "[DOC_CLASSIFY] Reusing OCR pages for file %s template_id=%s",
                            file.id, template_run.template_id,
                        )
                    else:
                        (
                            ocr_pages_for_run,
                            quality_passed,
                            quality_reason,
                            avg_confidence,
                        ) = _extract_and_persist_ocr_pages(db, file, processing_path)

                        if not quality_passed:
                            template_run.status = "failed"
                            template_run.error_stage = "ocr_quality"
                            template_run.error_message = quality_reason
                            db.commit()
                            logger.warning(
                                "[DOC_CLASSIFY_OCR_QUALITY_GATE] File %s failed OCR quality gate: %s",
                                file_id, quality_reason,
                            )
                            fail_file(
                                db,
                                file,
                                f"Poor OCR quality — {quality_reason}",
                                "ocr_quality",
                                status=UploadStatus.ocr_failed,
                            )
                            return file_id

                        existing_ocr_pages = ocr_pages_for_run or []
                        has_ocr_pages = bool(existing_ocr_pages)

                    # Step 2: Extract user-defined taxonomy from template JSON
                    doc_types = extract_doc_types_from_template(
                        template_bundle.get("original_template_structure", {})
                    )
                    logger.info(
                        "[DOC_CLASSIFY] Taxonomy: %d types for file %s: %s",
                        len(doc_types), file.id, doc_types,
                    )

                    # Step 3: Build full document text from OCR pages
                    full_text = build_full_text(ocr_pages_for_run)
                    ocr_chars = len(full_text)
                    logger.info(
                        "[DOC_CLASSIFY] Full text: %d pages, %d chars for file %s",
                        len(ocr_pages_for_run), ocr_chars, file.id,
                    )

                    # Step 4: One-shot GPT-OSS 120B classification + patient info extraction
                    classify_result = doc_classify_document(
                        full_text=full_text,
                        total_pages=len(ocr_pages_for_run),
                        doc_types=doc_types,
                        base_url=settings.llm_base_url,
                        model=settings.llm_model,
                        api_key=settings.llm_api_key,
                    )
                    classified_types = classify_result["classified_types"]
                    patients         = classify_result["patients"]
                    patient_info     = {"patients": patients}

                    logger.info(
                        "[DOC_CLASSIFY] Classification result for file %s: "
                        "types=%s, patients_found=%d",
                        file.id,
                        classified_types,
                        len(patients),
                    )

                    # Step 5: Resolve transaction_id and document_id
                    transaction_id = ""
                    if file.block_id:
                        block = db.query(TransactionBlock).filter(
                            TransactionBlock.id == file.block_id
                        ).first()
                        if block and block.transaction_id:
                            transaction_id = block.transaction_id
                    document_id = file.document_id if file.document_id is not None else ""

                    # Step 6: Build output envelope
                    run_merged_data = build_doc_classify_merged_data(
                        file_id=file.id,
                        document_id=document_id,
                        transaction_id=transaction_id,
                        template_id=template_run.template_id,
                        template_name=template_run.template_name or "",
                        classified_types=classified_types,
                        patient_info=patient_info,
                        total_pages=len(ocr_pages_for_run),
                        ocr_chars=ocr_chars,
                    )
                    run_extraction_metadata = {
                        "processing_mode": TEMPLATE_TYPE_DOC_CLASSIFY,
                        "template_type": TEMPLATE_TYPE_DOC_CLASSIFY,
                        "ocr_pages_count": len(ocr_pages_for_run),
                        "ocr_confidence_score": avg_confidence,
                        "classified_types": classified_types,
                        "patients": patients,
                    }

                    # Step 7: Persist TemplateRunResult
                    existing_run_result = db.query(TemplateRunResult).filter(
                        TemplateRunResult.template_run_id == template_run.id
                    ).first()
                    if existing_run_result:
                        existing_run_result.merged_data = run_merged_data
                        existing_run_result.extraction_metadata = run_extraction_metadata
                        existing_run_result.validation_passed = True
                        existing_run_result.validation_errors = None
                        existing_run_result.confidence_score = avg_confidence
                    else:
                        db.add(
                            TemplateRunResult(
                                template_run_id=template_run.id,
                                merged_data=run_merged_data,
                                extraction_metadata=run_extraction_metadata,
                                validation_passed=True,
                                validation_errors=None,
                                confidence_score=avg_confidence,
                            )
                        )

                    combined_results.append(
                        {
                            "run_status": "completed",
                            "template_id": template_run.template_id,
                            "template_name": template_run.template_name or "",
                            "template_type": TEMPLATE_TYPE_DOC_CLASSIFY,
                            "processing_mode": TEMPLATE_TYPE_DOC_CLASSIFY,
                            "document_output": run_merged_data["document_output"],
                            "document_sources_coordinates": {},
                        }
                    )
                    template_runs_metadata.append(
                        {
                            "template_id": template_run.template_id,
                            "template_name": template_run.template_name or "",
                            "run_status": "completed",
                            "template_type": TEMPLATE_TYPE_DOC_CLASSIFY,
                            "processing_mode": TEMPLATE_TYPE_DOC_CLASSIFY,
                            "extraction_metadata": run_extraction_metadata,
                        }
                    )
                    template_run.status = "completed"
                    db.commit()
                    continue

                except Exception as run_err:
                    err_msg = _format_failure_reason(run_err)
                    template_run.status = "failed"
                    template_run.error_stage = "doc_classify"
                    template_run.error_message = err_msg
                    db.commit()
                    logger.error(
                        "[DOC_CLASSIFY] Failed for file %s template_id=%s: %s",
                        file.id, template_run.template_id, err_msg,
                    )
                    failed_templates.append(
                        {
                            "template_id": template_run.template_id,
                            "template_name": template_run.template_name or "",
                            "template_type": TEMPLATE_TYPE_DOC_CLASSIFY,
                            "processing_mode": TEMPLATE_TYPE_DOC_CLASSIFY,
                            "error": err_msg,
                        }
                    )
                    template_runs_metadata.append(
                        {
                            "template_id": template_run.template_id,
                            "template_name": template_run.template_name or "",
                            "run_status": "failed",
                            "template_type": TEMPLATE_TYPE_DOC_CLASSIFY,
                            "processing_mode": TEMPLATE_TYPE_DOC_CLASSIFY,
                            "error": err_msg,
                            "extraction_metadata": {},
                        }
                    )
                    continue

            elif is_signature_detection_template_type(run_template_type):
                try:
                    template_bundle = _load_template_bundle(db, template_run.template_id)
                    template_run.template_name = template_bundle["template_name"]
                    db.commit()

                    logger.info(
                        "[SIGNATURE_DETECTION] Starting 2-stage signature detection for file %s, template_id=%s",
                        file.id, template_run.template_id,
                    )

                    # Run 2-stage signature detection (works directly on raw page images)
                    sig_result = run_signature_detection_pipeline(
                        file_path=processing_path,
                        file_id=file.id,
                    )

                    # Resolve transaction_id and document_id
                    transaction_id = ""
                    if file.block_id:
                        block = db.query(TransactionBlock).filter(
                            TransactionBlock.id == file.block_id
                        ).first()
                        if block and block.transaction_id:
                            transaction_id = block.transaction_id
                    document_id = file.document_id if file.document_id is not None else ""

                    # Build output envelope
                    run_merged_data = build_signature_detection_merged_data(
                        file_id=file.id,
                        document_id=document_id,
                        transaction_id=transaction_id,
                        template_id=template_run.template_id,
                        template_name=template_run.template_name or "",
                        sig_result=sig_result,
                    )
                    # Check if signature was found outside designated field
                    review_pages = []
                    for page in sig_result.get("signed_pages", []):
                        if page.get("in_designated_field") is False:
                            review_pages.append(page["page_number"])

                    run_extraction_metadata = {
                        "processing_mode": TEMPLATE_TYPE_SIGNATURE_DETECTION,
                        "template_type": TEMPLATE_TYPE_SIGNATURE_DETECTION,
                        "document_signed": sig_result["document_signed"],
                        "total_pages_scanned": sig_result["total_pages_scanned"],
                        "total_signed_pages": sig_result["total_signed_pages"],
                        "confidence_threshold_used": sig_result["confidence_threshold_used"],
                        "prompt_version": sig_result["prompt_version"],
                    }

                    if review_pages:
                        run_extraction_metadata["review_required"] = True
                        run_extraction_metadata["review_pages"] = review_pages
                        is_review_required = True
                        logger.info(
                            "[SIGNATURE_DETECTION] File %s requires manual review. "
                            "Signature found outside designated field on pages: %s",
                            file.id, review_pages
                        )

                    # Persist TemplateRunResult
                    existing_run_result = (
                        db.query(TemplateRunResult)
                        .filter(TemplateRunResult.template_run_id == template_run.id)
                        .first()
                    )
                    if existing_run_result:
                        existing_run_result.merged_data = run_merged_data
                        existing_run_result.extraction_metadata = run_extraction_metadata
                        existing_run_result.validation_passed = True
                        existing_run_result.validation_errors = None
                        existing_run_result.confidence_score = (
                            max(p["confidence"] for p in sig_result["signed_pages"])
                            if sig_result["signed_pages"] else 0.0
                        )
                    else:
                        db.add(TemplateRunResult(
                            template_run_id=template_run.id,
                            merged_data=run_merged_data,
                            extraction_metadata=run_extraction_metadata,
                            validation_passed=True,
                            validation_errors=None,
                            confidence_score=(
                                max(p["confidence"] for p in sig_result["signed_pages"])
                                if sig_result["signed_pages"] else 0.0
                            ),
                        ))

                    combined_results.append({
                        "run_status": "completed",
                        "template_id": template_run.template_id,
                        "template_name": template_run.template_name or "",
                        "template_type": TEMPLATE_TYPE_SIGNATURE_DETECTION,
                        "processing_mode": TEMPLATE_TYPE_SIGNATURE_DETECTION,
                        "document_output": run_merged_data["document_output"],
                        "document_sources_coordinates": {},
                    })
                    template_runs_metadata.append({
                        "template_id": template_run.template_id,
                        "template_name": template_run.template_name or "",
                        "run_status": "completed",
                        "template_type": TEMPLATE_TYPE_SIGNATURE_DETECTION,
                        "processing_mode": TEMPLATE_TYPE_SIGNATURE_DETECTION,
                        "extraction_metadata": run_extraction_metadata,
                    })
                    template_run.status = "completed"
                    db.commit()
                    logger.info(
                        "[SIGNATURE_DETECTION] Completed successfully | file=%s | document_signed=%s | "
                        "pages_scanned=%d | signed_pages=%d",
                        file.id,
                        sig_result["document_signed"],
                        sig_result["total_pages_scanned"],
                        sig_result["total_signed_pages"],
                    )
                    continue

                except Exception as run_err:
                    err_msg = _format_failure_reason(run_err)
                    template_run.status = "failed"
                    template_run.error_stage = "sig_detect"
                    template_run.error_message = err_msg
                    db.commit()
                    logger.error(
                        "[SIGNATURE_DETECTION] Failed | file=%s | template_id=%s | error=%s",
                        file.id, template_run.template_id, err_msg,
                    )
                    failed_templates.append({
                        "template_id": template_run.template_id,
                        "template_name": template_run.template_name or "",
                        "template_type": TEMPLATE_TYPE_SIGNATURE_DETECTION,
                        "processing_mode": TEMPLATE_TYPE_SIGNATURE_DETECTION,
                        "error": err_msg,
                    })
                    template_runs_metadata.append({
                        "template_id": template_run.template_id,
                        "template_name": template_run.template_name or "",
                        "run_status": "failed",
                        "template_type": TEMPLATE_TYPE_SIGNATURE_DETECTION,
                        "processing_mode": TEMPLATE_TYPE_SIGNATURE_DETECTION,
                        "error": err_msg,
                        "extraction_metadata": {},
                    })
                    continue

            try:
                template_bundle = _load_template_bundle(db, template_run.template_id)
                template_run.template_name = template_bundle["template_name"]
                db.commit()

                max_batch_row_id = db.query(func.max(BatchExtraction.id)).filter(BatchExtraction.file_id == file.id).scalar() or 0
                logger.info(
                    "[DIAGNOSTIC] Default template: file_id=%s, has_ocr_pages=%s, existing_ocr_pages_count=%d",
                    file.id, has_ocr_pages, len(existing_ocr_pages)
                )
                initial_state = _build_initial_state(
                    file=file,
                    processing_path=processing_path,
                    template_id=template_run.template_id,
                    template_bundle=template_bundle,
                    user_id=user_id,
                    reuse_existing_ocr=has_ocr_pages,
                    existing_ocr_pages=existing_ocr_pages if has_ocr_pages else [],
                )

                with trace_langgraph_workflow(
                    "document_processing",
                    initial_state,
                    user_id=initial_state["user_id"],
                    session_id=file.session_id,
                ) as tracer:
                    result = asyncio.run(enhanced_document_workflow(initial_state))
                    tracer(result)
            except Exception as run_err:
                err_msg = _format_failure_reason(run_err)
                template_run.status = "failed"
                template_run.error_stage = "template_load_or_workflow"
                template_run.error_message = err_msg
                db.commit()
                failed_templates.append(
                    {
                        "template_id": template_run.template_id,
                        "template_name": template_run.template_name or "",
                        "error": err_msg,
                    }
                )
                template_runs_metadata.append(
                    {
                        "template_id": template_run.template_id,
                        "template_name": template_run.template_name or "",
                        "template_type": TEMPLATE_TYPE_EXTRACTION,
                        "run_status": "failed",
                        "error": err_msg,
                        "extraction_metadata": {},
                    }
                )
                continue

            if result.get("error"):
                error_value = result["error"]
                template_run.status = "failed"
                template_run.error_stage = "workflow"
                template_run.error_message = error_value
                db.commit()

                if error_value == "OCR_QUALITY_FAIL":
                    human_reason = result.get("ocr_quality_reason", "OCR quality check failed")
                    logger.warning(
                        f"[OCR_QUALITY_GATE] File {file_id} failed quality gate: {human_reason}"
                    )
                    fail_file(db, file, f"Poor OCR quality — {human_reason}", "ocr_quality", status=UploadStatus.ocr_failed)
                    return file_id

                failed_templates.append(
                    {
                        "template_id": template_run.template_id,
                        "template_name": template_run.template_name,
                        "template_type": TEMPLATE_TYPE_EXTRACTION,
                        "error": error_value,
                    }
                )
                template_runs_metadata.append(
                    {
                        "template_id": template_run.template_id,
                        "template_name": template_run.template_name or "",
                        "template_type": TEMPLATE_TYPE_EXTRACTION,
                        "run_status": "failed",
                        "error": error_value,
                        "extraction_metadata": {},
                    }
                )
                continue

            if not has_ocr_pages:
                existing_ocr_pages = result.get("ocr_pages") or []
                has_ocr_pages = bool(existing_ocr_pages)
                if not has_ocr_pages:
                    # Fall back to DB OCR rows if workflow state omitted them.
                    ocr_records = db.query(OCRResult).filter(OCRResult.file_id == file.id).order_by(OCRResult.page_number.asc()).all()
                    for r in ocr_records:
                        existing_ocr_pages.append(
                            {
                                "page_number": r.page_number,
                                "text": r.extracted_text,
                                "confidence": r.confidence,
                                "words": (r.word_coordinates or {}).get("words", []),
                                "image_dimensions": (r.word_coordinates or {}).get("image_dimensions", {}),
                            }
                        )
                    has_ocr_pages = bool(existing_ocr_pages)

            latest_final_result = db.query(FinalResult).filter(FinalResult.file_id == file.id).first()
            run_merged_data = latest_final_result.merged_data if latest_final_result else {}
            run_extraction_metadata = latest_final_result.extraction_metadata if latest_final_result else {}
            if isinstance(run_merged_data, dict):
                run_merged_data = {
                    **run_merged_data,
                    "template_type": normalize_template_type(run_merged_data.get("template_type")),
                }
            if isinstance(run_extraction_metadata, dict):
                run_extraction_metadata = {
                    **run_extraction_metadata,
                    "template_type": normalize_template_type(run_extraction_metadata.get("template_type")),
                }
            run_validation_passed = bool(latest_final_result.validation_passed) if latest_final_result else False
            run_validation_errors = latest_final_result.validation_errors if latest_final_result else None
            run_confidence_score = latest_final_result.confidence_score if latest_final_result else None

            existing_run_result = db.query(TemplateRunResult).filter(TemplateRunResult.template_run_id == template_run.id).first()
            if existing_run_result:
                existing_run_result.merged_data = run_merged_data
                existing_run_result.extraction_metadata = run_extraction_metadata
                existing_run_result.validation_passed = run_validation_passed
                existing_run_result.validation_errors = run_validation_errors
                existing_run_result.confidence_score = run_confidence_score
            else:
                db.add(
                    TemplateRunResult(
                        template_run_id=template_run.id,
                        merged_data=run_merged_data,
                        extraction_metadata=run_extraction_metadata,
                        validation_passed=run_validation_passed,
                        validation_errors=run_validation_errors,
                        confidence_score=run_confidence_score,
                    )
                )
            db.commit()

            _copy_run_batches(db, file.id, template_run.id, max_batch_row_id)

            if isinstance(run_merged_data, dict) and "document_output" in run_merged_data:
                combined_results.append(
                    {
                        "run_status": "completed",
                        "template_id": template_run.template_id,
                        "template_name": template_run.template_name or "",
                        "template_type": TEMPLATE_TYPE_EXTRACTION,
                        "document_output": run_merged_data.get("document_output", {}),
                        "document_sources_coordinates": run_merged_data.get("document_sources_coordinates", {}),
                    }
                )
                template_runs_metadata.append(
                    {
                        "template_id": template_run.template_id,
                        "template_name": template_run.template_name or "",
                        "run_status": "completed",
                        "template_type": TEMPLATE_TYPE_EXTRACTION,
                        "extraction_metadata": run_extraction_metadata or {},
                    }
                )
                template_run.status = "completed"
            else:
                failed_templates.append(
                    {
                        "template_id": template_run.template_id,
                        "template_name": template_run.template_name,
                        "template_type": TEMPLATE_TYPE_EXTRACTION,
                        "error": "Invalid merged output",
                    }
                )
                template_runs_metadata.append(
                    {
                        "template_id": template_run.template_id,
                        "template_name": template_run.template_name or "",
                        "run_status": "failed",
                        "template_type": TEMPLATE_TYPE_EXTRACTION,
                        "error": "Invalid merged output",
                        "extraction_metadata": {},
                    }
                )
                template_run.status = "failed"
                template_run.error_stage = "merge"
                template_run.error_message = "Invalid merged output"
            db.commit()

        if not combined_results:
            if len(template_runs) == 1 and failed_templates:
                single_failed_reason = failed_templates[0].get("error") or "Template run failed"
                raise Exception(f"Template run failed: {single_failed_reason}")

            failed_count = len(failed_templates)
            total_templates = len(template_runs)
            raise Exception(f"All template runs failed ({failed_count}/{total_templates})")

        transaction_id = ""
        if file.block_id:
            block = db.query(TransactionBlock).filter(TransactionBlock.id == file.block_id).first()
            if block and block.transaction_id:
                transaction_id = block.transaction_id
        document_id = file.document_id if file.document_id is not None else ""

        if len(combined_results) == 1:
            single = combined_results[0]
            single_template_type = normalize_template_type(single.get("template_type"))
            combined_payload: Dict[str, Any] = {
                "file_id": file.id,
                "document_id": document_id,
                "template_id": single["template_id"],
                "template_name": single["template_name"],
                "template_type": single_template_type,
                "transaction_id": transaction_id,
                "document_output": single["document_output"],
                "document_sources_coordinates": single.get("document_sources_coordinates", {}),
            }
            if single.get("processing_mode"):
                combined_payload["processing_mode"] = single["processing_mode"]
            if failed_templates:
                combined_payload["failed_templates"] = failed_templates
            matching_run_meta = next(
                (
                    run_meta.get("extraction_metadata", {})
                    for run_meta in template_runs_metadata
                    if run_meta.get("template_id") == single["template_id"]
                ),
                {},
            )
            combined_extraction_metadata = matching_run_meta
        else:
            combined_template_type = aggregate_template_type([
                normalize_template_type(result.get("template_type"))
                for result in combined_results
            ])
            combined_payload = {
                "file_id": file.id,
                "document_id": document_id,
                "transaction_id": transaction_id,
                "template_type": combined_template_type,
                "templates": combined_results,
                "failed_templates": failed_templates,
            }
            combined_extraction_metadata = {
                "template_runs": template_runs_metadata
            }

        if is_review_required:
            combined_extraction_metadata["review_required"] = True
            all_review_pages = []
            for run_meta in template_runs_metadata:
                ext_meta = run_meta.get("extraction_metadata", {}) or {}
                if ext_meta.get("review_required"):
                    all_review_pages.extend(ext_meta.get("review_pages", []))
            combined_extraction_metadata["review_pages"] = sorted(list(set(all_review_pages)))

        final_result_row = db.query(FinalResult).filter(FinalResult.file_id == file.id).first()
        if final_result_row:
            final_result_row.merged_data = combined_payload
            final_result_row.extraction_metadata = combined_extraction_metadata
            final_result_row.validation_passed = True
            final_result_row.validation_errors = None
        else:
            final_result_row = FinalResult(
                file_id=file.id,
                merged_data=combined_payload,
                extraction_metadata=combined_extraction_metadata,
                validation_passed=True,
                validation_errors=None,
            )
            db.add(final_result_row)
        db.commit()

        # Move to completed/
        completed_dir = os.path.join(settings.storage_path, "completed")
        date_folder = os.path.join(completed_dir, datetime.now(timezone.utc).strftime("%Y-%m-%d"))
        os.makedirs(date_folder, exist_ok=True)
        completed_path = os.path.join(date_folder, f"{file.secure_filename}_{file.id}")
        
        # For DOCX/image uploads: replace the original with the converted PDF
        # so only one file ends up in completed/ (same as PDF flow)
        converted_processing = processing_path + '.converted.pdf'
        if os.path.exists(converted_processing):
            os.replace(converted_processing, processing_path)
            logger.info(f"Replaced original with converted PDF for clean storage")
        else:
            # If the converted PDF does not exist yet (e.g., in sig_detect direct image flow),
            # convert it now so the frontend PDF viewer can render it successfully.
            from app.utils.file_converter import get_file_type, convert_to_pdf
            try:
                file_type = get_file_type(processing_path)
                if file_type in ('image', 'docx'):
                    pdf_path = convert_to_pdf(processing_path)
                    if os.path.exists(pdf_path) and pdf_path != processing_path:
                        os.replace(pdf_path, processing_path)
                        logger.info(f"Generated and replaced original with converted PDF for clean completed storage")
            except Exception as e:
                logger.error(f"[CLEANUP] Failed to generate completed PDF conversion: {e}")
        
        shutil.move(processing_path, completed_path)

        file.file_path = completed_path
        file.upload_status = UploadStatus.review_required if is_review_required else UploadStatus.processed
        file.updated_at = datetime.now(timezone.utc)
        db.commit()

        # AIDA Notification
        try:
            from app.tasks.aida_notification_task import notify_aida_document_status_task
            notify_aida_document_status_task.delay(file.id)
        except Exception as e:
            logger.warning(f"[AIDA] Failed to queue 'processed' status notification for file {file.id}: {e}")

        # AUDIT: Log processed status
        try:
            template_name = get_template_name_for_file(db, file)
            create_status_update_audit_log_sync(
                user_id=file.user_id,
                file_id=file.id,
                action='STATUS_CHANGE',
                template_name=template_name,
                new_status=file.upload_status.value,
                trace_id=file.trace_id
            )
        except Exception as e:
            logger.warning(f"[AUDIT] Failed to queue 'processed' status update for file {file.id}: {e}")

        # Update transaction status (SYNC)
        try:
            if file.block_id:
                raw_tx_id = db.scalar(select(TransactionBlock.transaction_fk).where(TransactionBlock.id == file.block_id))
                if raw_tx_id is not None:
                    update_transaction_status_sync_helper(int(raw_tx_id))
        except Exception as e: logger.error(f"TX update fail: {e}")

        # Templates that produce no highlight coordinates — skip the highlight task entirely.
        # Both ocr_only (raw text output) and doc_classify (classification output) fall here.
        _NO_HIGHLIGHT_TYPES = {TEMPLATE_TYPE_OCR_ONLY, TEMPLATE_TYPE_DOC_CLASSIFY, TEMPLATE_TYPE_SIGNATURE_DETECTION}
        all_successful_runs_no_highlight = all(
            result.get("template_type") in _NO_HIGHLIGHT_TYPES
            for result in combined_results
        )
        if all_successful_runs_no_highlight:
            old_status = file.upload_status
            completed_at = datetime.now(timezone.utc)
            file.upload_status = UploadStatus.review_required if is_review_required else UploadStatus.completed
            file.completed_at = completed_at
            file.updated_at = completed_at
            db.commit()

            try:
                if file.block_id:
                    raw_tx_id = db.scalar(select(TransactionBlock.transaction_fk).where(TransactionBlock.id == file.block_id))
                    if raw_tx_id is not None:
                        update_transaction_status_sync_helper(int(raw_tx_id))
            except Exception as e:
                logger.error(f"TX update fail after OCR-only completion: {e}")

            try:
                from app.tasks.aida_notification_task import notify_aida_document_status_task
                notify_aida_document_status_task.delay(file.id)
            except Exception as e:
                logger.warning(f"[AIDA] Failed to queue OCR-only 'completed' notification for file {file.id}: {e}")

            try:
                from app.tasks.aida_notification_task import notify_aida_process_report_task
                notify_aida_process_report_task.delay(file.id, success=True)
            except Exception as e:
                logger.warning(f"[AIDA] Failed to queue OCR-only process report for file {file.id}: {e}")

            try:
                template_name = get_template_name_for_file(db, file)
                create_completion_audit_log_sync(
                    user_id=file.user_id,
                    file_id=file.id,
                    action="REVIEW_REQUIRED" if is_review_required else "COMPLETED",
                    template_name=template_name,
                    old_status=old_status.value if old_status else None,
                    new_status=file.upload_status.value,
                    completed_at=completed_at,
                    trace_id=file.trace_id,
                )
            except Exception as e:
                logger.warning(f"[AUDIT] Failed to create OCR-only completion audit for file {file.id}: {e}")

            logger.info(
                "[NO_HIGHLIGHT] File %s completed without highlighting (template_type has no coordinates); successful_templates=%s",
                file.id,
                len(combined_results),
            )
            return file_id

        try:
            from app.tasks.highlight_task import generate_highlighted_pdf_task
            highlight_priority = max(0, 10 - (file.priority if file.priority is not None else 0))
            processed_at = file.updated_at
            enqueued_at_iso = datetime.now(timezone.utc).isoformat()
            generate_highlighted_pdf_task.apply_async(
                args=[file_id], 
                kwargs={"session_id": file.session_id, "enqueued_at_iso": enqueued_at_iso},
                queue="highlight_queue",
                priority=highlight_priority
            )
            logger.info(
                f"[HIGHLIGHT] Queued highlight task for file {file.id} "
                f"(queue=highlight_queue, priority={highlight_priority}, processed_at={processed_at}, enqueued_at={enqueued_at_iso})"
            )
        except Exception as e:
            logger.warning(f"[HIGHLIGHT] Failed to queue highlight task for file {file.id}: {e}")

        return file_id

    except (SoftTimeLimitExceeded, TimeLimitExceeded) as e:
        db.rollback()
        if file:
            fail_file(db, file, f"Celery task time limit exceeded: {e}", "processing_timeout")
        return file_id
    except Exception as e:
        db.rollback()
        logger.exception(
            "[PROCESS_DOCUMENT] Finalize failure for file_id=%s (template_id=%s, session_id=%s): %s",
            file_id,
            file.template_id if file else None,
            session_id or (file.session_id if file else None),
            str(e),
        )
        if file:
            fail_file(db, file, _format_failure_reason(e), "finalize")
        raise self.retry(exc=e, countdown=settings.process_document_retry_countdown_seconds)
    finally:
        db.close()
