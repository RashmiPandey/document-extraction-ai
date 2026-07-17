"""Celery task for AIDA notifications.

This task handles AIDA API notifications asynchronously without blocking
the main Celery workers.
"""

import asyncio
from typing import Optional
import httpx

from app.core.logging import get_logger
from app.core.celery import celery as celery_app
from app.core.config import settings

logger = get_logger(__name__)


@celery_app.task(name="notify_aida_document_status", bind=True, max_retries=3, queue="process_queue")
def notify_aida_document_status_task(
    self, 
    file_id: int,
    override_status: Optional[str] = None,
    override_message: Optional[str] = None
) -> None:
    """
    Celery task to notify AIDA of document status change.
    """
    try:
        from app.services.aida_service import notify_document_status_change
        from app.db.session import AsyncSessionLocal

        async def notify_aida():
            # Use a shared client for login + post to avoid loop issues and improve performance
            async with httpx.AsyncClient(verify=settings.aida_verify_ssl) as client:
                async with AsyncSessionLocal() as aida_session:
                    await notify_document_status_change(
                        file_id=file_id, 
                        db=aida_session, 
                        client=client,
                        override_status=override_status,
                        override_message=override_message
                    )

        # Run the async notification
        asyncio.run(notify_aida())
        logger.info(f"[AIDA] Status change notification completed for file {file_id}")
        
    except Exception as aida_error:
        logger.error(
            f"[AIDA] Failed to notify status change for file {file_id}: {aida_error}",
            exc_info=True
        )
        # Retry with exponential backoff
        raise self.retry(exc=aida_error, countdown=2 ** self.request.retries)


@celery_app.task(name="notify_aida_process_report", bind=True, max_retries=3, queue="process_queue")
def notify_aida_process_report_task(
    self,
    file_id: int,
    success: bool,
    error_message: Optional[str] = None
) -> None:
    """
    Celery task to notify AIDA of process completion or failure.
    """
    try:
        from app.services.aida_service import notify_process_report
        from app.db.session import AsyncSessionLocal

        async def notify_aida():
            # Use a shared client for login + post
            async with httpx.AsyncClient(verify=settings.aida_verify_ssl) as client:
                async with AsyncSessionLocal() as aida_session:
                    await notify_process_report(
                        file_id=file_id,
                        db=aida_session,
                        success=success,
                        error_message=error_message,
                        client=client
                    )

        # Run the async notification
        asyncio.run(notify_aida())
        status_str = "success" if success else "failure"
        logger.info(f"[AIDA] Process report notification ({status_str}) completed for file {file_id}")
        
    except Exception as aida_error:
        logger.error(
            f"[AIDA] Failed to notify process report for file {file_id}: {aida_error}",
            exc_info=True
        )
        # Retry with exponential backoff
        raise self.retry(exc=aida_error, countdown=2 ** self.request.retries)

@celery_app.task(name="notify_aida_validation_error_stateless", bind=True, max_retries=3, queue="process_queue")
def notify_aida_validation_error_stateless_task(
    self,
    transaction_id: str,
    document_id: int,
    block_number: int,
    total_blocks: int,
    total_files: int,
    error_message: str
) -> None:
    """
    Celery task to notify AIDA of a validation error statelessly.
    """
    try:
        from app.services.aida_service import notify_aida_validation_error_stateless
        
        async def notify():
            async with httpx.AsyncClient(verify=settings.aida_verify_ssl) as client:
                await notify_aida_validation_error_stateless(
                    transaction_id=transaction_id,
                    document_id=document_id,
                    block_number=block_number,
                    total_blocks=total_blocks,
                    total_files=total_files,
                    error_message=error_message,
                    client=client
                )

        asyncio.run(notify())
        logger.info(f"[AIDA] Stateless validation error notification completed for doc {document_id}")
        
    except Exception as aida_error:
        logger.error(
            f"[AIDA] Failed to notify stateless validation error for doc {document_id}: {aida_error}",
            exc_info=True
        )
        raise self.retry(exc=aida_error, countdown=2 ** self.request.retries)
