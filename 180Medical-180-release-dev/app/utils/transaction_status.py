from collections import Counter
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Session as SyncSession
from sqlalchemy import select, update, func
from sqlalchemy.exc import IntegrityError, OperationalError
import asyncio
import time
from typing import Optional, Dict, List, Tuple, Any
from datetime import datetime, timezone

from app.db.models import Transaction, FileInfo, UploadStatus, TransactionBlock
from app.db.sync_session import SessionLocal
from app.core.logging import get_logger

logger = get_logger(__name__)

COMPLETED_FILE_STATUSES = (UploadStatus.completed, UploadStatus.processed)
FAILED_FILE_STATUSES = (UploadStatus.failed, UploadStatus.ocr_failed, UploadStatus.highlight_failed)
PROCESSING_FILE_STATUSES = (
    UploadStatus.processing,
    UploadStatus.analyzing,
    UploadStatus.uploaded,
    UploadStatus.queued,
)


async def update_transaction_status_by_db_id(session: AsyncSession, transaction_db_id: int, max_retries: int = 3):
    """
    Update transaction.status for a specific transaction row using internal PK `transaction.id`.
    """
    for attempt in range(max_retries):
        try:
            logger.info(
                f"[TRANSACTION_STATUS] Starting status update for transaction db_id={transaction_db_id} "
                f"(attempt {attempt + 1}/{max_retries})"
            )

            # Ensure transaction exists
            tx_result = await session.execute(select(Transaction).where(Transaction.id == transaction_db_id))
            tx = tx_result.scalar_one_or_none()
            if not tx:
                logger.warning(f"[TRANSACTION_STATUS] Transaction db_id={transaction_db_id} not found")
                return

            # Get blocks using transaction_fk (integer foreign key)
            blocks_result = await session.execute(
                select(TransactionBlock.id).where(TransactionBlock.transaction_fk == transaction_db_id)
            )
            block_ids = [row.id for row in blocks_result.fetchall()]

            if not block_ids:
                logger.warning(f"[TRANSACTION_STATUS] No blocks found for transaction db_id={transaction_db_id}")
                return

            files_result = await session.execute(
                select(FileInfo.upload_status).where(FileInfo.block_id.in_(block_ids))
            )
            statuses = [row[0] for row in files_result.fetchall()]
            if not statuses:
                logger.warning(f"[TRANSACTION_STATUS] No files found for transaction db_id={transaction_db_id}")
                return

            total_files = len(statuses)
            completed_files = sum(1 for s in statuses if s in COMPLETED_FILE_STATUSES)
            failed_files = sum(1 for s in statuses if s in FAILED_FILE_STATUSES)
            processing_files = sum(1 for s in statuses if s in PROCESSING_FILE_STATUSES)
            pending_files = sum(1 for s in statuses if s == UploadStatus.pending)

            # Perform comprehensive block and file validation
            validation_result = await _validate_transaction_completeness(
                session, transaction_db_id, tx.total_blocks, tx.total_files
            )

            # Determine new transaction status based on validation and file states
            new_status = _determine_transaction_status(
                completed_files, failed_files, processing_files, pending_files,
                total_files, tx.total_files, validation_result
            )

            update_stmt = (
                update(Transaction)
                .where(Transaction.id == transaction_db_id)
                .values(status=new_status, updated_at=datetime.now(timezone.utc))
            )
            await session.execute(update_stmt)
            logger.info(
                f"[TRANSACTION_STATUS] Transaction db_id={transaction_db_id} set to '{new_status}' "
                f"(completed={completed_files}/{total_files}, failed={failed_files}, processing={processing_files}, pending={pending_files})"
            )
            return

        except (IntegrityError, OperationalError) as db_error:
            await session.rollback()
            logger.warning(
                f"[TRANSACTION_STATUS] Database error on attempt {attempt + 1} for transaction db_id={transaction_db_id}: "
                f"{db_error}"
            )
            if attempt < max_retries - 1:
                await asyncio.sleep(0.1 * (2 ** attempt))
                continue
            raise
        except Exception as e:
            await session.rollback()
            logger.error(f"[TRANSACTION_STATUS] Unexpected error updating transaction status for db_id={transaction_db_id}: {e}")
            raise


async def _validate_transaction_completeness(
    session: AsyncSession, 
    transaction_db_id: int, 
    expected_total_blocks: int, 
    expected_total_files: int
) -> Dict[str, Any]:
    """
    Perform comprehensive validation of transaction completeness.
    """
    validation_result = {
        "is_complete": False,
        "block_validation": {
            "status": "valid",
            "received_blocks": 0,
            "expected_blocks": expected_total_blocks,
            "missing_blocks": [],
            "extra_blocks": [],
            "duplicate_blocks": [],
            "invalid_blocks": []
        },
        "file_validation": {
            "status": "valid", 
            "received_files": 0,
            "expected_files": expected_total_files,
            "missing_files": 0,
            "extra_files": 0
        },
        "block_sequence": {
            "status": "valid",
            "missing_block_numbers": [],
            "highest_block_number": 0
        }
    }

    try:
        # Get all blocks for this transaction
        blocks_result = await session.execute(
            select(TransactionBlock.block_number, TransactionBlock.batch_size)
            .where(TransactionBlock.transaction_fk == transaction_db_id)
            .order_by(TransactionBlock.block_number)
        )
        blocks_data = blocks_result.fetchall()

        if not blocks_data:
            validation_result["block_validation"]["status"] = "no_blocks"
            validation_result["file_validation"]["status"] = "no_files"
            return validation_result

        # Analyze blocks
        block_numbers = [row[0] for row in blocks_data]
        batch_sizes = [row[1] for row in blocks_data]
        
        validation_result["block_validation"]["received_blocks"] = len(block_numbers)
        validation_result["file_validation"]["received_files"] = sum(batch_sizes)
        
        # Check for duplicate block numbers
        block_counts = Counter(block_numbers)
        duplicates = [block_num for block_num, count in block_counts.items() if count > 1]
        validation_result["block_validation"]["duplicate_blocks"] = duplicates
        
        # Check for missing block numbers in sequence
        if block_numbers:
            expected_sequence = list(range(1, max(block_numbers) + 1))
            missing_in_sequence = [num for num in expected_sequence if num not in block_numbers]
            validation_result["block_sequence"]["missing_block_numbers"] = missing_in_sequence
            validation_result["block_sequence"]["highest_block_number"] = max(block_numbers)

        # Validate block count
        received_blocks = len(block_numbers)
        if received_blocks < expected_total_blocks:
            validation_result["block_validation"]["status"] = "missing_blocks"
            validation_result["block_validation"]["missing_blocks"] = list(range(received_blocks + 1, expected_total_blocks + 1))
        elif received_blocks > expected_total_blocks:
            validation_result["block_validation"]["status"] = "extra_blocks"
            validation_result["block_validation"]["extra_blocks"] = block_numbers[expected_total_blocks:]
        else:
            validation_result["block_validation"]["status"] = "valid"
        
        # Validate file count
        received_files = sum(batch_sizes)
        if received_files < expected_total_files:
            validation_result["file_validation"]["status"] = "missing_files"
            validation_result["file_validation"]["missing_files"] = expected_total_files - received_files
        elif received_files > expected_total_files:
            validation_result["file_validation"]["status"] = "extra_files"
            validation_result["file_validation"]["extra_files"] = received_files - expected_total_files

        # Determine overall completeness
        has_issues = (
            validation_result["block_validation"]["status"] != "valid" or
            validation_result["file_validation"]["status"] != "valid" or
            validation_result["block_sequence"]["missing_block_numbers"] or
            validation_result["block_validation"]["duplicate_blocks"]
        )
        
        validation_result["is_complete"] = not has_issues
        return validation_result

    except Exception as e:
        logger.error(f"[VALIDATION] Error validating transaction {transaction_db_id}: {str(e)}")
        validation_result["block_validation"]["status"] = "error"
        validation_result["file_validation"]["status"] = "error"
        return validation_result


def _determine_transaction_status(
    completed_files: int,
    failed_files: int, 
    processing_files: int,
    pending_files: int,
    total_files: int,
    expected_total_files: int,
    validation_result: Dict[str, Any]
) -> str:
    """
    Determine transaction status based on file states and validation results.
    """
    if failed_files > 0:
        return "failed"
    
    if processing_files > 0:
        return "processing"
    
    # Rule 4: If all files are completed, transaction is completed
    if total_files > 0 and completed_files == total_files:
        return "completed"
    
    # Rule 5: If all files are pending, transaction is pending
    if total_files > 0 and pending_files == total_files:
        return "pending"
    
    # Rule 6: Mixed states (some completed, some pending) - still processing
    if total_files > 0:
        return "processing"
        
    return "pending"


async def update_transaction_status(session: AsyncSession, transaction_id: str, max_retries: int = 3):
    """
    Update transaction.status based on its files (Async).
    """
    for attempt in range(max_retries):
        try:
            logger.info(f"[TRANSACTION_STATUS] Starting status update for transaction {transaction_id}")
            
            blocks_result = await session.execute(
                select(TransactionBlock.id, TransactionBlock.transaction_fk)
                .join(Transaction, TransactionBlock.transaction_fk == Transaction.id)
                .where(Transaction.transaction_id == transaction_id)
            )
            blocks_data = blocks_result.fetchall()

            if not blocks_data:
                try:
                    return await update_transaction_status_by_db_id(session, int(transaction_id), max_retries=max_retries)
                except ValueError:
                    logger.warning(f"[TRANSACTION_STATUS] No blocks found for transaction {transaction_id}")
                    return

            tx_result = await session.execute(
                select(Transaction.total_blocks, Transaction.total_files)
                .where(Transaction.transaction_id == transaction_id)
            )
            tx_data = tx_result.fetchone()
            if not tx_data: return
                
            expected_total_blocks, expected_total_files = tx_data
            block_ids = [row[0] for row in blocks_data]
            transaction_db_id = blocks_data[0][1] if blocks_data else None

            files_result = await session.execute(
                select(FileInfo.upload_status).where(FileInfo.block_id.in_(block_ids))
            )
            statuses = [row[0] for row in files_result.fetchall()]

            if not statuses: return

            total_files = len(statuses)
            completed_files = sum(1 for s in statuses if s in COMPLETED_FILE_STATUSES)
            failed_files = sum(1 for s in statuses if s in FAILED_FILE_STATUSES)
            processing_files = sum(1 for s in statuses if s in PROCESSING_FILE_STATUSES)
            pending_files = sum(1 for s in statuses if s == UploadStatus.pending)

            validation_result = await _validate_transaction_completeness(
                session, transaction_db_id, expected_total_blocks, expected_total_files
            )

            new_status = _determine_transaction_status(
                completed_files, failed_files, processing_files, pending_files,
                total_files, expected_total_files, validation_result
            )

            update_stmt = (
                update(Transaction)
                .where(Transaction.transaction_id == transaction_id)
                .values(status=new_status, updated_at=datetime.now(timezone.utc))
            )
            await session.execute(update_stmt)
            return

        except (IntegrityError, OperationalError):
            await session.rollback()
            if attempt < max_retries - 1:
                await asyncio.sleep(0.1 * (2 ** attempt))
                continue
            raise
        except Exception as e:
            await session.rollback()
            logger.error(f"[TRANSACTION_STATUS] Error: {e}")
            raise


# ============================================================================
# SYNCHRONOUS WRAPPERS (FOR CELERY TASKS)
# ============================================================================

def update_transaction_status_by_db_id_sync(transaction_db_id: int, max_retries: int = 3):
    """
    Synchronous version of transaction status update to avoid 'Event loop is closed' in Celery.
    """
    for attempt in range(max_retries):
        session = SessionLocal()
        try:
            logger.info(f"[TRANSACTION_STATUS_SYNC] Updating transaction db_id={transaction_db_id}")

            # Ensure transaction exists
            tx = session.execute(select(Transaction).where(Transaction.id == transaction_db_id)).scalar_one_or_none()
            if not tx:
                logger.warning(f"[TRANSACTION_STATUS_SYNC] Transaction db_id={transaction_db_id} not found")
                return

            # Get blocks
            blocks_result = session.execute(
                select(TransactionBlock.id).where(TransactionBlock.transaction_fk == transaction_db_id)
            )
            block_ids = [row[0] for row in blocks_result.fetchall()]

            if not block_ids:
                logger.warning(f"[TRANSACTION_STATUS_SYNC] No blocks found for tx {transaction_db_id}")
                return

            # Get file statuses
            files_result = session.execute(
                select(FileInfo.upload_status).where(FileInfo.block_id.in_(block_ids))
            )
            statuses = [row[0] for row in files_result.fetchall()]
            if not statuses: return

            total_files = len(statuses)
            completed_files = sum(1 for s in statuses if s in COMPLETED_FILE_STATUSES)
            failed_files = sum(1 for s in statuses if s in FAILED_FILE_STATUSES)
            processing_files = sum(1 for s in statuses if s in PROCESSING_FILE_STATUSES)
            pending_files = sum(1 for s in statuses if s == UploadStatus.pending)

            # Validation (Sync version of completeness check)
            validation_result = _validate_transaction_completeness_sync(
                session, transaction_db_id, tx.total_blocks, tx.total_files
            )

            new_status = _determine_transaction_status(
                completed_files, failed_files, processing_files, pending_files,
                total_files, tx.total_files, validation_result
            )

            # Standard SQL update for sync session
            tx.status = new_status
            tx.updated_at = datetime.now(timezone.utc)
            session.commit()
            logger.info(f"[TRANSACTION_STATUS_SYNC] Transaction {transaction_db_id} set to '{new_status}'")
            return

        except (IntegrityError, OperationalError) as db_error:
            session.rollback()
            if attempt < max_retries - 1:
                time.sleep(0.1 * (2 ** attempt))
                continue
            raise
        except Exception as e:
            session.rollback()
            logger.error(f"[TRANSACTION_STATUS_SYNC] Error: {e}")
            raise
        finally:
            session.close()


def _validate_transaction_completeness_sync(
    session: SyncSession, 
    transaction_db_id: int, 
    expected_total_blocks: int, 
    expected_total_files: int
) -> Dict[str, Any]:
    """Sync version of _validate_transaction_completeness."""
    validation_result = {
        "is_complete": False,
        "block_validation": {"status": "valid", "received_blocks": 0, "duplicate_blocks": [], "missing_blocks": []},
        "file_validation": {"status": "valid", "received_files": 0},
        "block_sequence": {"status": "valid", "missing_block_numbers": []}
    }

    try:
        blocks_data = session.execute(
            select(TransactionBlock.block_number, TransactionBlock.batch_size)
            .where(TransactionBlock.transaction_fk == transaction_db_id)
            .order_by(TransactionBlock.block_number)
        ).fetchall()

        if not blocks_data: return validation_result

        block_numbers = [row[0] for row in blocks_data]
        batch_sizes = [row[1] for row in blocks_data]
        
        validation_result["block_validation"]["received_blocks"] = len(block_numbers)
        validation_result["file_validation"]["received_files"] = sum(batch_sizes)
        
        block_counts = Counter(block_numbers)
        validation_result["block_validation"]["duplicate_blocks"] = [b for b, c in block_counts.items() if c > 1]
        
        if block_numbers:
            expected_sequence = list(range(1, max(block_numbers) + 1))
            validation_result["block_sequence"]["missing_block_numbers"] = [n for n in expected_sequence if n not in block_numbers]

        if len(block_numbers) < expected_total_blocks:
            validation_result["block_validation"]["status"] = "missing_blocks"
        elif len(block_numbers) > expected_total_blocks:
            validation_result["block_validation"]["status"] = "extra_blocks"
        
        if sum(batch_sizes) < expected_total_files:
            validation_result["file_validation"]["status"] = "missing_files"
        elif sum(batch_sizes) > expected_total_files:
            validation_result["file_validation"]["status"] = "extra_files"

        has_issues = (
            validation_result["block_validation"]["status"] != "valid" or
            validation_result["file_validation"]["status"] != "valid" or
            validation_result["block_sequence"]["missing_block_numbers"] or
            validation_result["block_validation"]["duplicate_blocks"]
        )
        validation_result["is_complete"] = not has_issues
        return validation_result
    except Exception as e:
        logger.error(f"[VALIDATION_SYNC] Error: {e}")
        return validation_result
