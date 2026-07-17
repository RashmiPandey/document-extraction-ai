"""Event-driven AIDA notification service.

This service automatically triggers AIDA API calls when file status changes occur.
All calls are asynchronous and non-blocking with proper error handling and retry logic.
"""

import asyncio
import time
from typing import Optional, Dict, Any
import httpx
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select

from app.core.config import settings
from app.core.logging import get_logger
from app.db.models import FileInfo, FinalResult, TransactionBlock, Transaction, FileTemplateRun, Template, TemplateType
from app.services.aida_client import post_aida_document_status, post_aida_process_report
from app.utils.ocr_only import (
    TEMPLATE_TYPE_DEFAULT,
    aggregate_template_type,
    infer_template_type_from_merged_data,
    normalize_template_type,
)

logger = get_logger(__name__)


async def _build_status_payload(
    file_id: int, 
    db: AsyncSession,
    override_status: Optional[str] = None,
    override_message: Optional[str] = None
) -> Optional[Dict[str, Any]]:
    """
    Build documentStatus payload from database for a given file.
    
    Args:
        file_id: File ID to build payload for
        db: Database session
        override_status: Optional status to override internal DB state
        override_message: Optional message to override internal DB error
        
    Returns:
        Payload dict or None if file not found or missing required data
    """
    try:
        # Get file info with transaction block
        file_result = await db.execute(
            select(FileInfo).where(FileInfo.id == file_id)
        )
        file = file_result.scalar_one_or_none()
        
        if not file or not file.block_id:
            logger.warning(f"File {file_id} not found or missing block_id")
            return None
            
        # Skip UI uploads (should only notify for API/Transaction files)
        if file.source == "UI":
            logger.info(f"[AIDA] Skipping documentStatus payload building for file {file_id} - Source is UI")
            return None
        
        # Get transaction block and transaction
        block_result = await db.execute(
            select(TransactionBlock).where(TransactionBlock.id == file.block_id)
        )
        block = block_result.scalar_one_or_none()
        
        if not block:
            logger.warning(f"Block {file.block_id} not found for file {file_id}")
            return None
        
        transaction_result = await db.execute(
            select(Transaction).where(Transaction.id == block.transaction_fk)
        )
        transaction = transaction_result.scalar_one_or_none()
        
        if not transaction:
            logger.warning(f"Transaction not found for block {file.block_id}")
            return None
        
        transaction_status = override_status or file.upload_status.value
        file_status = override_status or file.upload_status.value
        error_message = override_message or file.error_message

        # Build simplified payload with essential information
        payload = {
            "type": "file",
            "transaction": {
                "transaction_id": transaction.transaction_id,
                "status": transaction_status,
                "total_blocks": transaction.total_blocks,
                "total_files": transaction.total_files
            },
            "file": {
                "file_id": file.id,
                "document_id": file.document_id,
                "block_number": block.block_number,
                "status": file_status,
                "error_message": error_message
            },
            "summary": {
                "document_id": file.document_id,
                "message_type": "Document Process Status"
            }
        }
        
        return payload
        
    except Exception as e:
        logger.error(f"Error building status payload for file {file_id}: {e}", exc_info=True)
        return None


async def _build_process_report_payload(
    file_id: int, 
    db: AsyncSession, 
    success: bool,
    error_message: Optional[str] = None
) -> Optional[Dict[str, Any]]:
    """
    Build processReport payload from database for a given file.
    """
    try:
        # Get file info
        file_result = await db.execute(
            select(FileInfo).where(FileInfo.id == file_id)
        )
        file = file_result.scalar_one_or_none()
        
        if not file:
            logger.warning(f"File {file_id} not found")
            return None
            
        # Skip UI uploads
        if file.source == "UI":
            logger.info(f"[AIDA] Skipping processReport payload building for file {file_id} - Source is UI")
            return None
        
        # Get final result if successful
        merged_data = None
        if success:
            final_result_query = await db.execute(
                select(FinalResult).where(FinalResult.file_id == file_id)
            )
            final_result = final_result_query.scalar_one_or_none()
            
            if final_result:
                merged_data = final_result.merged_data

        template_type, detection_source, type_counts = await _detect_process_report_template_type(
            file=file,
            db=db,
            merged_data=merged_data,
        )
        
        # Build payload
        payload = {
            "file_id": file_id,
            "source": file.source,
            "template_type": template_type,
            "merged_data": merged_data or {},
            "success": success,
            "error_message": error_message
        }
        
        # Add transaction_id and document_id if available
        if merged_data:
            if "transaction_id" in merged_data:
                payload["transaction_id"] = merged_data["transaction_id"]
            if "document_id" in merged_data:
                payload["document_id"] = merged_data["document_id"]

        if not payload.get("document_id") and file.document_id is not None:
            payload["document_id"] = file.document_id

        if not payload.get("transaction_id") and file.block_id:
            transaction_id = await _get_transaction_id_for_block(file.block_id, db)
            if transaction_id:
                payload["transaction_id"] = transaction_id

        logger.info(
            "[AIDA] Built processReport payload for file %s: success=%s, "
            "template_type=%s, detection_source=%s, has_transaction_id=%s, "
            "has_document_id=%s, ocr_only_templates=%s, default_templates=%s",
            file_id,
            success,
            template_type,
            detection_source,
            bool(payload.get("transaction_id")),
            bool(payload.get("document_id")),
            type_counts.get("ocr_only", 0),
            type_counts.get(TEMPLATE_TYPE_DEFAULT, 0),
        )
        
        return payload
        
    except Exception as e:
        logger.error(f"Error building process report payload for file {file_id}: {e}", exc_info=True)
        return None


async def _get_transaction_id_for_block(block_id: int, db: AsyncSession) -> Optional[str]:
    block_result = await db.execute(
        select(TransactionBlock).where(TransactionBlock.id == block_id)
    )
    block = block_result.scalar_one_or_none()
    if not block:
        return None

    transaction_result = await db.execute(
        select(Transaction).where(Transaction.id == block.transaction_fk)
    )
    transaction = transaction_result.scalar_one_or_none()
    return transaction.transaction_id if transaction else None


async def _detect_process_report_template_type(
    *,
    file: FileInfo,
    db: AsyncSession,
    merged_data: Optional[Dict[str, Any]],
) -> tuple[str, str, Dict[str, int]]:
    """
    Detect processReport template_type and explain where the decision came from.
    """
    if isinstance(merged_data, dict) and merged_data:
        template_type = infer_template_type_from_merged_data(merged_data)
        counts = _count_template_types_from_merged_data(merged_data)
        logger.info(
            "[AIDA] processReport template type detected from merged_data: "
            "file_id=%s, template_type=%s, counts=%s",
            file.id,
            template_type,
            counts,
        )
        return template_type, "merged_data", counts

    try:
        run_result = await db.execute(
            select(TemplateType.code)
            .join(FileTemplateRun, FileTemplateRun.template_type_id == TemplateType.id)
            .where(FileTemplateRun.file_id == file.id)
        )
        run_template_types = [
            normalize_template_type(value)
            for value in run_result.scalars().all()
        ]
    except Exception as query_error:
        logger.warning(
            "[AIDA] Failed to query template runs for processReport type detection: "
            "file_id=%s, error=%s",
            file.id,
            query_error,
        )
        run_template_types = []

    if run_template_types:
        template_type = aggregate_template_type(run_template_types)
        counts = _count_template_type_values(run_template_types)
        logger.info(
            "[AIDA] processReport template type detected from template_runs: "
            "file_id=%s, template_type=%s, template_types=%s, counts=%s",
            file.id,
            template_type,
            run_template_types,
            counts,
        )
        return template_type, "template_runs", counts

    fallback_type = TEMPLATE_TYPE_DEFAULT
    if getattr(file, "template_id", None):
        try:
            template_result = await db.execute(
                select(TemplateType.code)
                .join(Template, Template.template_type_id == TemplateType.id)
                .where(Template.template_id == file.template_id)
            )
            fallback_type = normalize_template_type(template_result.scalar_one_or_none())
        except Exception as query_error:
            logger.warning(
                "[AIDA] Failed to query template fallback type for processReport: "
                "file_id=%s, template_id=%s, error=%s",
                file.id,
                getattr(file, "template_id", None),
                query_error,
            )
    counts = _count_template_type_values([fallback_type])
    logger.info(
        "[AIDA] processReport template type detected from fallback template: "
        "file_id=%s, template_type=%s, template_id=%s",
        file.id,
        fallback_type,
        getattr(file, "template_id", None),
    )
    return fallback_type or TEMPLATE_TYPE_DEFAULT, "fallback", counts


def _count_template_types_from_merged_data(merged_data: Dict[str, Any]) -> Dict[str, int]:
    templates = merged_data.get("templates")
    if isinstance(templates, list):
        return _count_template_type_values([
            infer_template_type_from_merged_data(template)
            for template in templates
            if isinstance(template, dict) and template.get("run_status") != "failed"
        ])
    return _count_template_type_values([infer_template_type_from_merged_data(merged_data)])


def _count_template_type_values(template_types: list[str]) -> Dict[str, int]:
    return {
        "ocr_only": sum(1 for template_type in template_types if template_type == "ocr_only"),
        TEMPLATE_TYPE_DEFAULT: sum(1 for template_type in template_types if template_type == TEMPLATE_TYPE_DEFAULT),
    }


async def _retry_aida_call(
    coro_func,
    *args,
    operation_name: str = "AIDA call",
    **kwargs
) -> bool:
    """
    Execute an async AIDA call with retry logic.
    """
    max_retries = settings.aida_max_retries
    base_delay = settings.aida_retry_delay
    
    for attempt in range(max_retries):
        try:
            await coro_func(*args, **kwargs)
            logger.info(f"{operation_name} succeeded on attempt {attempt + 1}")
            return True
            
        except Exception as e:
            if attempt < max_retries - 1:
                delay = base_delay * (2 ** attempt)  # Exponential backoff
                logger.warning(
                    f"{operation_name} failed (attempt {attempt + 1}/{max_retries}): {e}. "
                    f"Retrying in {delay}s..."
                )
                await asyncio.sleep(delay)
            else:
                logger.error(
                    f"{operation_name} failed after {max_retries} attempts: {e}",
                    exc_info=True
                )
                return False
    
    return False


async def notify_document_status_change(
    file_id: int, 
    db: AsyncSession,
    client: Optional[httpx.AsyncClient] = None,
    override_status: Optional[str] = None,
    override_message: Optional[str] = None
) -> None:
    """
    Notify AIDA of document status change.
    """
    try:
        logger.info(f"[AIDA] Notifying document status change for file {file_id}")
        
        # Build payload from database
        payload = await _build_status_payload(
            file_id, 
            db, 
            override_status=override_status, 
            override_message=override_message
        )
        
        if not payload:
            return
        
        # Call AIDA with retry logic
        success = await _retry_aida_call(
            post_aida_document_status,
            payload,
            operation_name=f"AIDA documentStatus for file {file_id}",
            client=client
        )
        
        if success:
            logger.info(f"[AIDA] Successfully notified documentStatus for file {file_id}")
        else:
            logger.error(f"[AIDA] Failed to notify documentStatus for file {file_id}")
            
    except Exception as e:
        logger.error(
            f"[AIDA] Unexpected error notifying documentStatus for file {file_id}: {e}",
            exc_info=True
        )


async def notify_process_report(
    file_id: int,
    db: AsyncSession,
    success: bool,
    error_message: Optional[str] = None,
    client: Optional[httpx.AsyncClient] = None
) -> None:
    """
    Notify AIDA of process completion or failure.
    """
    try:
        status_str = "success" if success else "failure"
        logger.info(f"[AIDA] Notifying process report ({status_str}) for file {file_id}")
        
        # Build payload from database
        payload = await _build_process_report_payload(file_id, db, success, error_message)
        
        if not payload:
            return
        
        # Only send to AIDA if we have transaction_id and document_id
        if not payload.get("transaction_id") or not payload.get("document_id"):
            logger.debug(
                f"[AIDA] Skipping processReport for file {file_id} - missing transaction_id or document_id"
            )
            return
        
        # Call AIDA with retry logic
        success_flag = await _retry_aida_call(
            post_aida_process_report,
            payload,
            operation_name=f"AIDA processReport for file {file_id}",
            client=client
        )
        
        if success_flag:
            logger.info(f"[AIDA] Successfully notified processReport for file {file_id}")
        else:
            logger.error(f"[AIDA] Failed to notify processReport for file {file_id}")
            
    except Exception as e:
        logger.error(
            f"[AIDA] Unexpected error notifying processReport for file {file_id}: {e}",
            exc_info=True
        )


async def notify_aida_validation_error_stateless(
    transaction_id: str,
    document_id: int,
    block_number: int,
    total_blocks: int,
    total_files: int,
    error_message: str,
    client: Optional[httpx.AsyncClient] = None
) -> None:
    """
    Notify AIDA of a validation error without requiring database records.
    Used when a transaction block fails pre-validation and we choose not to create DB records.
    """
    try:
        logger.info(f"[AIDA] Notifying validation error statelessly for transaction {transaction_id}, doc {document_id}")
        
        # Build status payload manually
        status_payload = {
            "type": "file",
            "transaction": {
                "transaction_id": transaction_id,
                "status": "failed",
                "total_blocks": total_blocks,
                "total_files": total_files
            },
            "file": {
                "file_id": 0, # Dummy ID as no record exists
                "document_id": document_id,
                "block_number": block_number,
                "status": "failed",
                "error_message": error_message
            },
            "summary": {
                "document_id": document_id,
                "message_type": "Document Process Status"
            }
        }
        
        # Build process report payload manually
        report_payload = {
            "file_id": 0,
            "transaction_id": transaction_id,
            "document_id": document_id,
            "source": "API",
            "merged_data": {},
            "success": False,
            "error_message": error_message
        }
        
        # Call AIDA with retry logic
        await _retry_aida_call(
            post_aida_document_status,
            status_payload,
            operation_name=f"AIDA stateless documentStatus for doc {document_id}",
            client=client
        )
        
        await _retry_aida_call(
            post_aida_process_report,
            report_payload,
            operation_name=f"AIDA stateless processReport for doc {document_id}",
            client=client
        )
            
    except Exception as e:
        logger.error(
            f"[AIDA] Unexpected error in stateless notification for doc {document_id}: {e}",
            exc_info=True
        )


def trigger_aida_notification_background(coro):
    """
    Trigger an AIDA notification in the background without blocking.
    """
    try:
        # Try to get the current event loop
        try:
            loop = asyncio.get_event_loop()
        except RuntimeError:
            loop = None

        if loop and loop.is_running():
            # Create a task in the running loop
            asyncio.ensure_future(coro)
        else:
            # If no loop is running, run it with asyncio.run
            asyncio.run(coro)
    except Exception as e:
        logger.error(f"Error triggering background AIDA notification: {e}", exc_info=True)
