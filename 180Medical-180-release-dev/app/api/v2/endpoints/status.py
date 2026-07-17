"""Status endpoint for v2 API"""
import uuid
from collections import Counter
from fastapi import APIRouter, Depends, HTTPException, status, Query
from sqlalchemy import select, func, and_, or_, desc
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload
from typing import List, Optional, Dict, Any
from datetime import datetime, timezone, timedelta

from app.api.deps import get_current_db_user, get_session
from app.core.logging import get_logger
from app.db.models import FileInfo, Transaction, TransactionBlock, Template, User, UserRole, UploadStatus as DBUploadStatus, Priority as DBPriority
from app.schemas.v2.status import (
    BlockStatusResponse, DocumentStatusResponse, StatusRequestSchema,
    UploadStatus, BlockStatus, TransactionStatus,
    TransactionStatusResponseSchema, TransactionInfoSchema, BlockInfoSchema, FileInfoSchema, TransactionStatusSummarySchema,
    TransactionStatusWithErrorsResponseSchema, ErrorInfoSchema, ErrorCode
)
from app.core.security import get_current_user
from app.utils.transaction_status import _validate_transaction_completeness, _determine_transaction_status
from app.services.observability import trace_endpoint

# Constants
MAX_EXAMPLE_IDS = 10
COMPLETED_FILE_STATUSES = [UploadStatus.completed, UploadStatus.processed]
FAILED_FILE_STATUSES = [UploadStatus.failed, UploadStatus.ocr_failed, UploadStatus.highlight_failed]
PROCESSING_FILE_STATUSES = [UploadStatus.processing, UploadStatus.analyzing, UploadStatus.uploaded, UploadStatus.queued]
DB_COMPLETED_FILE_STATUSES = [DBUploadStatus.completed, DBUploadStatus.processed]
DB_FAILED_FILE_STATUSES = [DBUploadStatus.failed, DBUploadStatus.ocr_failed, DBUploadStatus.highlight_failed]
DB_PROCESSING_FILE_STATUSES = [DBUploadStatus.processing, DBUploadStatus.analyzing, DBUploadStatus.uploaded, DBUploadStatus.queued]

logger = get_logger(__name__)

router = APIRouter(prefix="/status", tags=["status-v2"])


async def _verify_file_access(file_rows, user: User, context: str = "transaction") -> None:
    """Verify user has access to all files"""
    if user.role != UserRole.superuser:
        unauthorized_files = [f.id for f in file_rows if f.user_id != user.id]
        if unauthorized_files:
            logger.warning(f"User {user.id} not authorized to access {len(unauthorized_files)} files in {context}. Examples: {unauthorized_files[:MAX_EXAMPLE_IDS]}")
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Not authorized to access some files in this {context}"
            )


def _convert_file_row_to_dict(file_row, block_number: Optional[int] = None) -> Dict:
    """Convert file row from DB to dictionary schema"""
    processing_time = None
    if file_row.completed_at and file_row.created_at:
        processing_time = (file_row.completed_at - file_row.created_at).total_seconds()
    
    # Use consistent priority conversion
    priority_str = DBPriority.from_int(file_row.priority).value
    
    return {
        "file_id": file_row.id,
        "document_id": file_row.document_id,
        "ordinal": file_row.ordinal,
        "status": UploadStatus(file_row.upload_status.value),
        "template_name": file_row.template_name,
        "created_at": file_row.created_at,
        "completed_at": file_row.completed_at,
        "processing_time": processing_time,
        "priority": priority_str,
        "source": file_row.source,
        "error_message": file_row.error_message,
        "block_number": block_number
    }


def _build_files_query(block_ids: List[int], document_id: Optional[int] = None):
    """Build base query for files with template join"""
    query = (
        select(
            FileInfo.id,
            FileInfo.document_id,
            FileInfo.ordinal,
            FileInfo.upload_status,
            FileInfo.created_at,
            FileInfo.completed_at,
            FileInfo.error_message,
            FileInfo.user_id,
            FileInfo.priority,
            FileInfo.source,
            FileInfo.block_id,
            Template.template_name
        )
        .select_from(
            FileInfo.__table__.outerjoin(Template, FileInfo.template_id == Template.template_id)
        )
        .where(FileInfo.block_id.in_(block_ids))
        .order_by(FileInfo.id)
    )
    
    if document_id is not None:
        query = query.where(FileInfo.document_id == document_id)
    
    return query


def _calculate_file_metrics(files: List[Dict]) -> Dict:
    """Calculate common file metrics"""
    total_files = len(files)
    files_pending = sum(1 for f in files if f["status"] == UploadStatus.pending)
    files_processing = sum(1 for f in files if f["status"] in PROCESSING_FILE_STATUSES)
    files_completed = sum(1 for f in files if f["status"] in COMPLETED_FILE_STATUSES)
    files_failed = sum(1 for f in files if f["status"] in FAILED_FILE_STATUSES)
    
    processing_times = [f["processing_time"] for f in files if f["processing_time"] is not None]
    avg_processing_time = sum(processing_times) / len(processing_times) if processing_times else None
    fastest_file = min(processing_times) if processing_times else None
    slowest_file = max(processing_times) if processing_times else None
    throughput = 60.0 / avg_processing_time if avg_processing_time and avg_processing_time > 0 else None
    
    return {
        "summary": {
            "total_files": total_files,
            "files_pending": files_pending,
            "files_processing": files_processing,
            "files_completed": files_completed,
            "files_failed": files_failed
        },
        "performance": {
            "avg_processing_time": avg_processing_time,
            "fastest_file": fastest_file,
            "slowest_file": slowest_file,
            "throughput_per_minute": throughput
        }
    }


@router.get("", response_model=TransactionStatusWithErrorsResponseSchema)
@trace_endpoint("get_status_v2")
async def get_status_v2(
    transaction_id: str = Query(..., description="Transaction ID to get status for"),
    block_number: Optional[int] = Query(None, description="Block number to get status for"),
    document_id: Optional[int] = Query(None, description="Document ID to filter within the block"),
    current_user: str = Depends(get_current_user),
    current_db_user: User = Depends(get_current_db_user),
    session: AsyncSession = Depends(get_session)
):
    """
    Get status for a transaction, optionally scoped to a block and/or a document.
    
    Required: transaction_id
    Optional: block_number, document_id (for document-level status)
    
    Always returns the same simplified structure:
    { transaction, blocks, files, summary }
    """
    try:
        # Log API request details
        request_id = str(uuid.uuid4())
        logger.info(f"Status v2 API request started - Request ID: {request_id}, Transaction: {transaction_id}, Block: {block_number}, Document: {document_id}")
        
        # First, validate transaction and block exist
        transaction, block = await _validate_transaction_and_block(
            transaction_id, block_number, current_db_user, session
        )
        
        # Propagate session context from the transaction for Langfuse tracking
        if transaction.session_id:
            from app.services.observability import set_session_context
            set_session_context(transaction.session_id)

        # Build the simplified status structure; optionally filter by block_number/document_id
        status_result = await _get_transaction_status_simplified(
            transaction=transaction,
            user=current_db_user,
            session=session,
            block=block,
            block_number=block_number,
            document_id=document_id,
        )

        logger.info(
            f"Status v2 API request completed for transaction {transaction_id} - Request ID: {request_id}"
        )
        
        # Return database data directly (AIDA notifications are triggered automatically on status changes)
        return status_result
            
    except HTTPException as http_exc:
        logger.error(f"HTTP exception in status v2 API: {http_exc.detail}")
        raise
    except Exception as e:
        logger.error(f"Error retrieving status for transaction {transaction_id}, block {block_number}: {str(e)}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to retrieve status information",
        )


async def _validate_transaction_and_block(
    transaction_id: str, 
    block_number: Optional[int], 
    user: User, 
    session: AsyncSession
) -> tuple[Transaction, Optional[TransactionBlock]]:
    """Validate that transaction and block exist and user has access"""
    # Check if transaction exists - handle non-unique transaction_id by getting most recent
    transaction_result = await session.execute(
        select(Transaction)
        .where(Transaction.transaction_id == transaction_id)
        .order_by(desc(Transaction.created_at))
        .limit(1)
    )
    transaction = transaction_result.scalar_one_or_none()
    
    if not transaction:
        logger.warning(f"Transaction not found: {transaction_id}")
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Transaction with ID {transaction_id} not found"
        )
    
    logger.debug(f"Transaction {transaction_id} found (db_id={transaction.id}), validating access")
    
    # Get all blocks for this transaction using transaction_fk (integer foreign key) instead of transaction_id (varchar)
    # This ensures we get all blocks linked to the specific transaction record
    blocks_result = await session.execute(
        select(TransactionBlock)
        .where(TransactionBlock.transaction_fk == transaction.id)
        .order_by(TransactionBlock.block_number)
    )
    blocks = blocks_result.scalars().all()
    
    # If block_number is provided, check if block exists for this transaction
    block = None
    if block_number is not None:
        block = next((b for b in blocks if b.block_number == block_number), None)
        
        if not block:
            logger.warning(f"Block {block_number} not found for transaction {transaction_id}")
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Block {block_number} not found for transaction {transaction_id}"
            )
        logger.debug(f"Block {block_number} found for transaction {transaction_id}")
    
    # Check if user has access to any files in this transaction
    block_ids = [b.id for b in blocks]
    if not block_ids:
        logger.warning(f"No blocks found for transaction {transaction_id}")
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"No blocks found for transaction {transaction_id}"
        )
    
    file_check_result = await session.execute(
        select(FileInfo.id)
        .where(
            and_(
                FileInfo.block_id.in_(block_ids),
                or_(
                    FileInfo.user_id == user.id,
                    user.role == UserRole.superuser
                )
            )
        )
        .limit(1)
    )
    
    if not file_check_result.scalar_one_or_none():
        logger.warning(f"User {user.id} not authorized to access transaction {transaction_id}")
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Not authorized to access this transaction"
        )
    
    logger.debug(f"User {user.id} authorized to access transaction {transaction_id}")
    return transaction, block


async def _get_block_status(
    transaction: Transaction,
    block: TransactionBlock,
    user: User,
    session: AsyncSession
) -> BlockStatusResponse:
    """Get block status with all files"""
    logger.info(f"Retrieving status for block {block.block_number} in transaction {transaction.transaction_id}")
    
    # Get all files in the block
    files_query = (
        select(
            FileInfo.id,
            FileInfo.document_id,
            FileInfo.ordinal,
            FileInfo.upload_status,
            FileInfo.created_at,
            FileInfo.completed_at,
            FileInfo.error_message,
            FileInfo.user_id,
            FileInfo.priority,
            FileInfo.source,
            Template.template_name
        )
        .select_from(
            FileInfo.__table__
            .outerjoin(Template, FileInfo.template_id == Template.template_id)
        )
        .where(FileInfo.block_id == block.id)
        .order_by(FileInfo.id)
    )
    
    
    files_result = await session.execute(files_query)
    file_rows = files_result.fetchall()
    
    logger.info(f"Found {len(file_rows)} files in block {block.block_number}")
    
    # Check ownership for all files (owner or superuser)
    await _verify_file_access(file_rows, user, f"block {block.block_number}")
    
    # Convert files to schema using helper function
    files = []
    for file_row in file_rows:
        files.append(_convert_file_row_to_dict(file_row, block.block_number))
    
    # Calculate block status and progress
    block_status = _calculate_block_status(files)
    block_progress = _calculate_block_progress(files, block.batch_size)
    
    logger.info(f"Block {block.block_number} status: {block_status}, progress: {block_progress:.1f}%")
    
    # Calculate transaction status and progress
    transaction_status = await _calculate_transaction_status(transaction, session)
    transaction_progress = await _calculate_transaction_progress(transaction, session)
    
    # Calculate aggregation
    aggregation = _calculate_aggregation(files, block, transaction)
    
    logger.info(f"Block {block.block_number} aggregation: {aggregation['summary']}")
    
    return BlockStatusResponse(
        type="block",
        transaction=transaction_status,
        block={
            "block_id": block.id,
            "block_number": block.block_number,
            "batch_size": block.batch_size,
            "status": block_status,
            "progress_percentage": block_progress,
            "started_at": block.created_at,
            "completed_at": None,  # Calculate based on files if needed
            "processing_time": None,  # Calculate based on timing if needed
            "files_count": {
            "total": aggregation["summary"]["total_files"],
            "pending": aggregation["summary"]["files_pending"],
            "processing": aggregation["summary"]["files_processing"],
            "completed": aggregation["summary"]["files_completed"],
            "failed": aggregation["summary"]["files_failed"]
        }
        },
        files=files,
        aggregation=aggregation
    )


async def _get_document_status(
    document_id: int,
    transaction: Transaction,
    block: TransactionBlock,
    user: User,
    session: AsyncSession
) -> DocumentStatusResponse:
    """Get specific document status within the block"""
    logger.info(f"Retrieving status for document {document_id} in block {block.block_number}, transaction {transaction.transaction_id}")
    
    # Get the specific file
    file_result = await session.execute(
        select(
            FileInfo.id,
            FileInfo.document_id,
            FileInfo.ordinal,
            FileInfo.upload_status,
            FileInfo.created_at,
            FileInfo.completed_at,
            FileInfo.error_message,
            FileInfo.user_id,
            FileInfo.priority,
            FileInfo.source,
            Template.template_name
        )
        .select_from(
            FileInfo.__table__
            .outerjoin(Template, FileInfo.template_id == Template.template_id)
        )
        .where(
            and_(
                FileInfo.block_id == block.id,
                FileInfo.document_id == document_id
            )
        )
    )
    
    file_row = file_result.fetchone()
    
    if not file_row:
        logger.warning(f"Document {document_id} not found in block {block.block_number}")
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Document {document_id} not found in block {block.block_number}"
        )
    
    logger.info(f"Found document {document_id} with file_id {file_row.id}")
    
    # Check ownership
    if file_row.user_id != user.id and user.role != UserRole.superuser:
        logger.warning(f"User {user.id} not authorized to access document {document_id}")
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Not authorized to access this document"
        )
    
    logger.info(f"User {user.id} authorized to access document {document_id}")
    
    # Convert file to schema using helper function
    document = _convert_file_row_to_dict(file_row, block.block_number)
    
    logger.info(f"Document {document_id} status: {document['status']}, priority: {document['priority']}")
    
    # Get block context
    block_files_count = await _get_block_files_count(block, session)
    
    # Get transaction context
    transaction_status = await _calculate_transaction_status(transaction, session)
    
    context = {
        "transaction_id": transaction.transaction_id,
        "block_number": block.block_number,
        "transaction_status": transaction_status["status"],
        "block_status": _calculate_block_status([]),  # Calculate from block files
        "transaction_progress": transaction_status["progress_percentage"],
        "block_progress": _calculate_block_progress([], block.batch_size),
        "block_files_count": block_files_count
    }
    
    logger.info(f"Document {document_id} context: transaction {transaction.transaction_id}, block {block.block_number}")
    
    return DocumentStatusResponse(
        type="document",
        document=document,
        context=context
    )


async def _get_transaction_status(
    transaction: Transaction,
    user: User,
    session: AsyncSession
) -> BlockStatusResponse:
    """Get transaction status with all blocks and files"""
    logger.info(f"Retrieving status for transaction {transaction.transaction_id} (db_id={transaction.id})")
    
    # Use the already-loaded blocks from the transaction (if available)
    # If blocks are not loaded, query them
    if hasattr(transaction, 'blocks') and transaction.blocks:
        blocks = transaction.blocks
        logger.debug(f"Using {len(blocks)} pre-loaded blocks from transaction {transaction.transaction_id}")
    else:
        # Get all blocks for transaction using transaction_fk (integer foreign key)
        blocks_result = await session.execute(
            select(TransactionBlock)
            .where(TransactionBlock.transaction_fk == transaction.id)  # Use integer foreign key
            .order_by(TransactionBlock.block_number)
        )
        blocks = blocks_result.scalars().all()
        logger.debug(f"Queried {len(blocks)} blocks for transaction {transaction.transaction_id}")
    
    if not blocks:
        logger.warning(f"No blocks found for transaction {transaction.transaction_id}")
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"No blocks found for transaction {transaction.transaction_id}"
        )
    
    logger.debug(f"Found {len(blocks)} blocks in transaction {transaction.transaction_id}")
    
    # Get all files in transaction with eager loading for Template to avoid N+1 queries
    files_query = (
        select(
            FileInfo.id,
            FileInfo.document_id,
            FileInfo.ordinal,
            FileInfo.upload_status,
            FileInfo.created_at,
            FileInfo.completed_at,
            FileInfo.error_message,
            FileInfo.user_id,
            FileInfo.priority,
            FileInfo.source,
            FileInfo.block_id,
            Template.template_name
        )
        .select_from(
            FileInfo.__table__
            .outerjoin(Template, FileInfo.template_id == Template.template_id)
        )
        .where(FileInfo.block_id.in_([block.id for block in blocks]))
        .order_by(FileInfo.id)
    )
    
    files_result = await session.execute(files_query)
    file_rows = files_result.fetchall()
    
    logger.debug(f"Found {len(file_rows)} files in transaction {transaction.transaction_id}")
    
    # Check ownership for all files (owner or superuser)
    await _verify_file_access(file_rows, user, f"transaction {transaction.transaction_id}")
    
    # Create block lookup dictionary for O(1) access (fixes N+1 query problem)
    block_lookup = {block.id: block.block_number for block in blocks}
    
    # Convert files to schema using helper function
    files = []
    for file_row in file_rows:
        block_number = block_lookup.get(file_row.block_id)
        files.append(_convert_file_row_to_dict(file_row, block_number))
    
    logger.debug(f"Converted {len(files)} files to schema for transaction {transaction.transaction_id}")
    
    # Calculate transaction status and progress
    transaction_status = await _calculate_transaction_status(transaction, session)
    transaction_progress = await _calculate_transaction_progress(transaction, session)
    
    logger.info(f"Transaction {transaction.transaction_id} status: {transaction_status['status']}, progress: {transaction_progress:.1f}%")
    
    # Calculate aggregation
    aggregation = _calculate_transaction_aggregation(files, blocks, transaction)
    
    logger.debug(f"Transaction {transaction.transaction_id} aggregation: {aggregation['summary']}")
    
    return BlockStatusResponse(
        type="transaction",
        transaction=transaction_status,
        block={
            "block_id": None,  # No specific block
            "block_number": None,  # No specific block
            "batch_size": transaction.total_files,  # Total files in transaction
            "status": transaction_status["status"],
            "progress_percentage": transaction_progress,
            "started_at": transaction.started_at,
            "completed_at": None,  # Calculate based on files if needed
            "processing_time": None,  # Calculate based on timing if needed
            "files_count": {
                "total": aggregation["summary"]["total_files"],
                "pending": aggregation["summary"]["files_pending"],
                "processing": aggregation["summary"]["files_processing"],
                "completed": aggregation["summary"]["files_completed"],
                "failed": aggregation["summary"]["files_failed"]
            }
        },
        files=files,
        aggregation=aggregation
    )


def _calculate_block_status(files: List[Dict]) -> BlockStatus:
    """Calculate block status based on file statuses"""
    if not files:
        return BlockStatus.pending
    
    # Use status enum values for comparison
    completed_count = sum(1 for f in files if f["status"] in COMPLETED_FILE_STATUSES)
    failed_count = sum(1 for f in files if f["status"] in FAILED_FILE_STATUSES)
    processing_count = sum(1 for f in files if f["status"] in PROCESSING_FILE_STATUSES)
    
    if failed_count > 0:
        return BlockStatus.failed
    elif completed_count == len(files):
        return BlockStatus.completed
    elif processing_count > 0:
        return BlockStatus.processing
    else:
        return BlockStatus.pending


def _calculate_status_from_file_statuses(file_statuses: List[DBUploadStatus]) -> BlockStatus:
    """Calculate status from a list of file statuses - eliminates duplicate logic"""
    if not file_statuses:
        return BlockStatus.pending
    
    completed_count = sum(1 for s in file_statuses if s in DB_COMPLETED_FILE_STATUSES)
    failed_count = sum(1 for s in file_statuses if s in DB_FAILED_FILE_STATUSES)
    processing_count = sum(1 for s in file_statuses if s in DB_PROCESSING_FILE_STATUSES)
    
    if failed_count > 0:
        return BlockStatus.failed
    elif completed_count == len(file_statuses):
        return BlockStatus.completed
    elif processing_count > 0:
        return BlockStatus.processing
    else:
        return BlockStatus.pending


def _calculate_block_progress(files: List[Dict], batch_size: int) -> float:
    """Calculate block progress percentage"""
    if not files or batch_size == 0:
        return 0.0
    
    completed_count = sum(1 for f in files if f["status"] in COMPLETED_FILE_STATUSES)
    return min((completed_count / batch_size) * 100, 100.0)


async def _calculate_transaction_status(transaction: Transaction, session: AsyncSession) -> Dict:
    """Calculate transaction status with block validation"""
    # Get all blocks for transaction using transaction_fk (integer foreign key)
    blocks_result = await session.execute(
        select(TransactionBlock.id).where(TransactionBlock.transaction_fk == transaction.id)  # Use integer foreign key
    )
    block_ids = [row.id for row in blocks_result.fetchall()]
    
    if not block_ids:
        return {
            "transaction_id": transaction.transaction_id,
            "started_at": transaction.started_at,
            "total_blocks": transaction.total_blocks,
            "total_files": transaction.total_files,
            "status": TransactionStatus.pending,
            "progress_percentage": 0.0,
            "files_in_progress": 0,
            "files_completed": 0,
            "files_failed": 0,
            "estimated_completion": None,
            "processing_time": None
        }
    
    # Get all files in transaction
    files_result = await session.execute(
        select(FileInfo.upload_status).where(FileInfo.block_id.in_(block_ids))
    )
    file_statuses = [row.upload_status for row in files_result.fetchall()]
    
    completed_count = sum(1 for s in file_statuses if s in DB_COMPLETED_FILE_STATUSES)
    failed_count = sum(1 for s in file_statuses if s in DB_FAILED_FILE_STATUSES)
    processing_count = sum(1 for s in file_statuses if s in DB_PROCESSING_FILE_STATUSES)
    
    # Perform comprehensive validation
    validation_result = await _validate_transaction_completeness(
        session, transaction.id, transaction.total_blocks, transaction.total_files
    )
    
    # Determine status using validation logic
    status = _determine_transaction_status(
        completed_count, failed_count, processing_count, 0,  # pending_count
        len(file_statuses), transaction.total_files, validation_result
    )
    
    progress = min((completed_count / len(file_statuses)) * 100, 100.0) if file_statuses else 0.0
    
    return {
        "transaction_id": transaction.transaction_id,
        "started_at": transaction.started_at,
        "total_blocks": transaction.total_blocks,
        "total_files": transaction.total_files,
        "status": status,
        "progress_percentage": progress,
        "files_in_progress": processing_count,
        "files_completed": completed_count,
        "files_failed": failed_count,
        "estimated_completion": None,
        "processing_time": None
    }


async def _calculate_transaction_progress(transaction: Transaction, session: AsyncSession) -> float:
    """Calculate transaction progress percentage"""
    transaction_status = await _calculate_transaction_status(transaction, session)
    return transaction_status["progress_percentage"]


def _calculate_aggregation(files: List[Dict], block: TransactionBlock, transaction: Transaction) -> Dict:
    """Calculate aggregation metrics"""
    # Files summary
    total_files = len(files)
    files_pending = sum(1 for f in files if f["status"] == UploadStatus.pending)
    files_processing = sum(1 for f in files if f["status"] in PROCESSING_FILE_STATUSES)
    files_completed = sum(1 for f in files if f["status"] in COMPLETED_FILE_STATUSES)
    files_failed = sum(1 for f in files if f["status"] in FAILED_FILE_STATUSES)
    
    # Performance metrics
    processing_times = [f["processing_time"] for f in files if f["processing_time"] is not None]
    avg_processing_time = sum(processing_times) / len(processing_times) if processing_times else None
    fastest_file = min(processing_times) if processing_times else None
    slowest_file = max(processing_times) if processing_times else None
    
    # Calculate throughput (files per minute)
    throughput = None
    if avg_processing_time and avg_processing_time > 0:
        throughput = 60.0 / avg_processing_time
    
    return {
        "summary": {
            "total_files": total_files,
            "files_pending": files_pending,
            "files_processing": files_processing,
            "files_completed": files_completed,
            "files_failed": files_failed
        },
        "block_summary": {
            "total_blocks": 1,  # This is for a single block
            "blocks_pending": 0,
            "blocks_processing": 1 if files_processing > 0 else 0,
            "blocks_completed": 1 if files_completed == total_files and total_files > 0 else 0,
            "blocks_failed": 1 if files_failed > 0 else 0
        },
        "performance": {
            "avg_processing_time": avg_processing_time,
            "fastest_file": fastest_file,
            "slowest_file": slowest_file,
            "throughput_per_minute": throughput
        }
    }


def _calculate_transaction_aggregation(files: List[Dict], blocks: List[TransactionBlock], transaction: Transaction) -> Dict:
    """Calculate transaction-level aggregation metrics"""
    # Files summary
    total_files = len(files)
    files_pending = sum(1 for f in files if f["status"] == UploadStatus.pending)
    files_processing = sum(1 for f in files if f["status"] in PROCESSING_FILE_STATUSES)
    files_completed = sum(1 for f in files if f["status"] in COMPLETED_FILE_STATUSES)
    files_failed = sum(1 for f in files if f["status"] in FAILED_FILE_STATUSES)
    
    # Block summary
    total_blocks = len(blocks)
    blocks_pending = sum(1 for block in blocks if _calculate_block_status([f for f in files if f["block_number"] == block.block_number]) == BlockStatus.pending)
    blocks_processing = sum(1 for block in blocks if _calculate_block_status([f for f in files if f["block_number"] == block.block_number]) == BlockStatus.processing)
    blocks_completed = sum(1 for block in blocks if _calculate_block_status([f for f in files if f["block_number"] == block.block_number]) == BlockStatus.completed)
    blocks_failed = sum(1 for block in blocks if _calculate_block_status([f for f in files if f["block_number"] == block.block_number]) == BlockStatus.failed)
    
    # Performance metrics
    processing_times = [f["processing_time"] for f in files if f["processing_time"] is not None]
    avg_processing_time = sum(processing_times) / len(processing_times) if processing_times else None
    fastest_file = min(processing_times) if processing_times else None
    slowest_file = max(processing_times) if processing_times else None
    
    # Calculate throughput (files per minute)
    throughput = None
    if avg_processing_time and avg_processing_time > 0:
        throughput = 60.0 / avg_processing_time
    
    return {
        "summary": {
            "total_files": total_files,
            "files_pending": files_pending,
            "files_processing": files_processing,
            "files_completed": files_completed,
            "files_failed": files_failed
        },
        "block_summary": {
            "total_blocks": total_blocks,
            "blocks_pending": blocks_pending,
            "blocks_processing": blocks_processing,
            "blocks_completed": blocks_completed,
            "blocks_failed": blocks_failed
        },
        "performance": {
            "avg_processing_time": avg_processing_time,
            "fastest_file": fastest_file,
            "slowest_file": slowest_file,
            "throughput_per_minute": throughput
        }
    }


async def _get_block_files_count(block: TransactionBlock, session: AsyncSession) -> Dict:
    """Get file counts for a block"""
    files_result = await session.execute(
        select(FileInfo.upload_status).where(FileInfo.block_id == block.id)
    )
    file_statuses = [row.upload_status for row in files_result.fetchall()]
    
    return {
        "total": len(file_statuses),
        "pending": sum(1 for s in file_statuses if s == DBUploadStatus.pending),
        "processing": sum(1 for s in file_statuses if s in DB_PROCESSING_FILE_STATUSES),
        "completed": sum(1 for s in file_statuses if s in DB_COMPLETED_FILE_STATUSES),
        "failed": sum(1 for s in file_statuses if s in DB_FAILED_FILE_STATUSES)
    }


def _map_file_status_to_simplified(upload_status: DBUploadStatus) -> str:
    """Map database upload status to simplified file status string"""
    status_mapping = {
        DBUploadStatus.completed: "processed",
        DBUploadStatus.processed: "processed",
        DBUploadStatus.processing: "processing",
        DBUploadStatus.analyzing: "processing",
        DBUploadStatus.pending: "pending",
        DBUploadStatus.queued: "pending",
        DBUploadStatus.uploaded: "pending",
        DBUploadStatus.failed: "failed",
        DBUploadStatus.ocr_failed: "failed",
        DBUploadStatus.highlight_failed: "failed",
    }
    return status_mapping.get(upload_status, "pending")




async def _get_transaction_status_simplified(
    transaction: Transaction,
    user: User,
    session: AsyncSession,
    block: Optional[TransactionBlock] = None,
    block_number: Optional[int] = None,
    document_id: Optional[int] = None,
) -> TransactionStatusWithErrorsResponseSchema:
    """Get simplified transaction status with all blocks and files, optionally scoped to a block/document."""
    logger.info(
        f"Retrieving simplified status for transaction {transaction.transaction_id} "
        f"(db_id={transaction.id}, block_number={block_number}, document_id={document_id})"
    )
    
    # Determine which blocks to include in response
    if block is not None:
        blocks = [block]
    else:
        # Query blocks by transaction_fk (integer foreign key) instead of transaction_id (varchar)
        # to get all blocks linked to the specific transaction record
        blocks_result = await session.execute(
            select(TransactionBlock)
            .where(TransactionBlock.transaction_fk == transaction.id)
            .order_by(TransactionBlock.block_number)
        )
        blocks = blocks_result.scalars().all()
        logger.debug(f"Queried {len(blocks)} blocks for transaction {transaction.transaction_id}")
    
    if not blocks:
        logger.warning(f"No blocks found for transaction {transaction.transaction_id}")
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"No blocks found for transaction {transaction.transaction_id}"
        )
    
    logger.debug(f"Found {len(blocks)} blocks in transaction {transaction.transaction_id}")
    
    # Get all files for selected blocks with eager loading for Template to avoid N+1 queries
    files_query = (
        select(
            FileInfo.id,
            FileInfo.document_id,
            FileInfo.upload_status,
            FileInfo.block_id,
            FileInfo.user_id,
            FileInfo.error_message,
            Template.template_name
        )
        .select_from(
            FileInfo.__table__
            .outerjoin(Template, FileInfo.template_id == Template.template_id)
        )
        .where(FileInfo.block_id.in_([block.id for block in blocks]))
        .order_by(FileInfo.id)
    )
    
    files_result = await session.execute(files_query)
    file_rows = files_result.fetchall()
    
    logger.debug(f"Found {len(file_rows)} files in transaction {transaction.transaction_id}")
    
    # Check ownership for all files (owner or superuser)
    await _verify_file_access(file_rows, user, f"transaction {transaction.transaction_id}")
    
    # Group files by block for block status calculation (optimized for efficiency)
    files_by_block = {}
    for file_row in file_rows:
        if file_row.block_id not in files_by_block:
            files_by_block[file_row.block_id] = []
        files_by_block[file_row.block_id].append(file_row)
    
    # Build blocks list with statuses using the unified status calculation
    blocks_list = []
    all_files_list = []
    
    # Pre-calculate block statuses once per block to avoid O(blocks * files * 4) complexity
    block_statuses = {}
    for block in blocks:
        block_files = files_by_block.get(block.id, [])
        if not block_files:
            block_statuses[block.id] = BlockStatus.pending
        else:
            file_statuses = [f.upload_status for f in block_files]
            block_statuses[block.id] = _calculate_status_from_file_statuses(file_statuses)
    
    # Build blocks list
    for block in blocks:
        block_status = block_statuses[block.id]
        blocks_list.append(BlockInfoSchema(
            block_id=block.id,
            block_status=block_status
        ))
        
        # Add files for this block
        block_files = files_by_block.get(block.id, [])
        for file_row in block_files:
            if document_id is not None and file_row.document_id != document_id:
                continue
            if file_row.document_id:  # Only include files with document_id
                all_files_list.append(FileInfoSchema(
                    document_id=file_row.document_id,
                    file_status=_map_file_status_to_simplified(file_row.upload_status),
                    error_message=file_row.error_message
                ))

    # If document_id was requested, ensure it exists within the scoped blocks
    if document_id is not None and not all_files_list:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Document {document_id} not found for transaction {transaction.transaction_id}"
        )
    
    # Calculate transaction status
    transaction_status = await _calculate_transaction_status(transaction, session)
    
    # Calculate summary - count processed blocks and files
    total_blocks_processed = sum(1 for b in blocks_list if b.block_status == BlockStatus.completed)
    total_files_processed = sum(1 for f in all_files_list if f.file_status == "processed")
    
    logger.info(f"Transaction {transaction.transaction_id} summary: {total_blocks_processed} blocks processed, {total_files_processed} files processed")
    
    return TransactionStatusWithErrorsResponseSchema(
        transaction=TransactionInfoSchema(
            transaction_id=transaction.transaction_id,
            status=transaction_status["status"]
        ),
        blocks=blocks_list,
        files=all_files_list,
        summary=TransactionStatusSummarySchema(
            total_blocks_processed=total_blocks_processed,
            total_files_processed=total_files_processed
        ),
        errors=[]  # No multi-block error detection as requested
    )
