"""Celery tasks for Transaction Reconciliation."""

import asyncio
from datetime import datetime, timezone, timedelta
import httpx

from app.core.logging import get_logger
from app.core.celery import celery as celery_app
from app.core.config import settings
from app.db.models import Transaction, TransactionBlock, FileInfo, UploadStatus
from app.db.sync_session import SessionLocal
from app.services.aida_client import post_aida_document_status

logger = get_logger(__name__)


def _reconcile_single_transaction(session, tx: Transaction) -> None:
    logger.info(f"[RECONCILIATION] Processing transaction {tx.transaction_id} (ID: {tx.id})...")

    blocks = (
        session.query(TransactionBlock)
        .filter(TransactionBlock.transaction_fk == tx.id)
        .order_by(TransactionBlock.block_number)
        .all()
    )

    received_blocks = len(blocks)
    received_block_numbers = set(block.block_number for block in blocks)
    expected_block_numbers = set(range(1, tx.total_blocks + 1))
    missing_blocks = sorted(list(expected_block_numbers - received_block_numbers))

    block_ids = [block.id for block in blocks]
    files = []
    if block_ids:
        files = (
            session.query(FileInfo)
            .filter(FileInfo.block_id.in_(block_ids))
            .order_by(FileInfo.id)
            .all()
        )

    received_files = len(files)
    received_file_ids = []
    completed_document_ids = []
    failed_document_ids = []
    in_progress_document_ids = []

    for file in files:
        val = file.document_id if file.document_id is not None else file.id
        received_file_ids.append(val)
        status = file.upload_status
        if status in (UploadStatus.completed, UploadStatus.processed):
            completed_document_ids.append(val)
        elif status in (UploadStatus.failed, UploadStatus.ocr_failed):
            failed_document_ids.append(val)
        else:
            in_progress_document_ids.append(val)

    file_status_counts = {
        "completed": completed_document_ids,
        "failed": failed_document_ids,
        "in_progress": in_progress_document_ids,
    }

    payload = {
        "transaction_id": tx.transaction_id,
        "message_type": "Document Availability Status",
        "total_expected_blocks": tx.total_blocks,
        "received_blocks": received_blocks,
        "missing_blocks": missing_blocks,
        "total_expected_files": tx.total_files,
        "received_files": received_files,
        "file_status_counts": file_status_counts,
        "received_file_ids": received_file_ids,
    }

    logger.info(f"[RECONCILIATION] Sending reconciliation alert payload for {tx.transaction_id}: {payload}")

    async def send_to_aida():
        async with httpx.AsyncClient(verify=settings.aida_verify_ssl) as client:
            await post_aida_document_status(payload, client=client)

    try:
        asyncio.run(send_to_aida())
        logger.info(f"[RECONCILIATION] AIDA reconciliation alert API call completed successfully for transaction {tx.transaction_id}")
    except Exception as aida_api_err:
        logger.error(
            f"[RECONCILIATION] Failed calling AIDA documentStatus for {tx.transaction_id}: {aida_api_err}",
            exc_info=True,
        )

    tx.reconciliation_alerted_at = datetime.now(timezone.utc)
    session.commit()
    logger.info(f"[RECONCILIATION] Successfully recorded reconciliation alert timestamp for transaction {tx.transaction_id}")


@celery_app.task(name="app.tasks.reconciliation_task.process_transaction_reconciliation", queue="process_queue")
def process_transaction_reconciliation(transaction_db_id: int) -> None:
    """Reconcile exactly one transaction once after the configured delay window."""
    session = SessionLocal()
    try:
        tx = session.query(Transaction).filter(Transaction.id == transaction_db_id).first()
        if tx is None:
            logger.warning(f"[RECONCILIATION] Transaction not found for ID: {transaction_db_id}")
            return

        if tx.reconciliation_alerted_at is not None:
            logger.info(f"[RECONCILIATION] Transaction {tx.transaction_id} already alerted, skipping.")
            return

        _reconcile_single_transaction(session, tx)
    except Exception as err:
        session.rollback()
        logger.error(f"[RECONCILIATION] Failed single transaction reconciliation for {transaction_db_id}: {err}", exc_info=True)
    finally:
        session.close()


@celery_app.task(name="app.tasks.reconciliation_task.reconcile_transactions_task", queue="process_queue")
def reconcile_transactions_task() -> None:
    """Legacy periodic scanner retained for manual/compatibility runs."""
    logger.info("[RECONCILIATION] Starting legacy reconciliation scan...")
    session = SessionLocal()
    try:
        now = datetime.now(timezone.utc)
        window = settings.transaction_reconciliation_window_minutes
        cutoff = now - timedelta(minutes=window)
        transactions = (
            session.query(Transaction)
            .filter(Transaction.reconciliation_alerted_at.is_(None))
            .filter(Transaction.created_at <= cutoff)
            .all()
        )
        for tx in transactions:
            try:
                _reconcile_single_transaction(session, tx)
            except Exception as tx_err:
                session.rollback()
                logger.error(f"[RECONCILIATION] Error reconciling transaction {tx.transaction_id}: {tx_err}", exc_info=True)
    except Exception as err:
        logger.error(f"[RECONCILIATION] Legacy reconciliation scan failed: {err}", exc_info=True)
    finally:
        session.close()
