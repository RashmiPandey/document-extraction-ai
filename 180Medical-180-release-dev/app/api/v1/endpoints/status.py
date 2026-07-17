"""Status endpoint"""
from fastapi import APIRouter, Depends, HTTPException, status, Query
from sqlalchemy import select, and_, or_
from sqlalchemy.ext.asyncio import AsyncSession
from typing import List, Optional, Union

from app.api.deps import get_current_db_user, get_session
from app.core.logging import get_logger
from app.db.models import FileInfo, Transaction, TransactionBlock, Template, User, UserRole
from app.schemas import FileStatusResponse, TransactionStatusResponse
from app.services.observability import trace_endpoint

logger = get_logger(__name__)

router = APIRouter(prefix="/status", tags=["Status"])


@router.get("", response_model=Union[FileStatusResponse, TransactionStatusResponse])
@trace_endpoint("get_file_status")
async def get_file_status(
    file_id: Optional[int] = Query(None, description="File ID to check status"),
    transaction_id: Optional[str] = Query(None, description="Transaction ID to check all file statuses"),
    user: User = Depends(get_current_db_user),
    session: AsyncSession = Depends(get_session)
):
    """
    Get file processing status by file_id or transaction_id.
    
    Returns file status information including:
    - File status (pending, queued, processing, completed, failed)
    - Template information
    - Processing timestamps
    - Error messages (if any)
    
    Either file_id or transaction_id must be provided.
    Users can only access their own files unless they are superusers.
    """
    logger.info(f"User {user.id} requesting status - file_id: {file_id}, transaction_id: {transaction_id}")
    
    # Validate that at least one parameter is provided
    if not file_id and not transaction_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Either file_id or transaction_id must be provided"
        )
    
    try:
        if file_id:
            # Single file status lookup
            return await _get_single_file_status(file_id, user, session)
        else:
            # Transaction status lookup
            return await _get_transaction_status(transaction_id, user, session)
            
    except HTTPException:
        # Re-raise HTTP exceptions
        raise
    except Exception as e:
        logger.error(f"Error retrieving status for user {user.id}: {str(e)}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to retrieve status information"
        )


async def _get_single_file_status(file_id: int, user: User, session: AsyncSession) -> FileStatusResponse:
    """Get status for a single file"""
    # Query file with template and transaction information
    result = await session.execute(
        select(
            FileInfo.id,
            FileInfo.upload_status,
            FileInfo.created_at,
            FileInfo.completed_at,
            FileInfo.error_message,
            FileInfo.user_id,
            FileInfo.block_id,
            FileInfo.session_id,
            Template.template_name,
            Transaction.transaction_id
        )
        .select_from(
            FileInfo.__table__
            .outerjoin(Template, FileInfo.template_id == Template.template_id)
            .outerjoin(TransactionBlock, FileInfo.block_id == TransactionBlock.id)
            .outerjoin(Transaction, TransactionBlock.transaction_fk == Transaction.id)
        )
        .where(FileInfo.id == file_id)
    )
    
    file_row = result.fetchone()
    
    if not file_row:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"File with ID {file_id} not found"
        )
    
    # Check ownership (owner or superuser)
    if file_row.user_id != user.id and user.role != UserRole.superuser:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Not authorized to access this file"
        )
    
    if file_row.session_id:
        from app.services.observability import set_session_context
        set_session_context(file_row.session_id)

    return FileStatusResponse(
        file_id=file_row.id,
        transaction_id=file_row.transaction_id,
        status=file_row.upload_status.value,
        template_name=file_row.template_name,
        created_at=file_row.created_at,
        completed_at=file_row.completed_at,
        error_message=file_row.error_message
    )


async def _get_transaction_status(transaction_id: str, user: User, session: AsyncSession) -> TransactionStatusResponse:
    """Get status for all files in a transaction"""
    # First, check if transaction exists and get total file count
    transaction_result = await session.execute(
        select(Transaction.total_files, Transaction.session_id)
        .where(Transaction.transaction_id == transaction_id)
    )
    
    transaction_row = transaction_result.fetchone()
    
    if not transaction_row:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Transaction with ID {transaction_id} not found"
        )
    
    if transaction_row.session_id:
        from app.services.observability import set_session_context
        set_session_context(transaction_row.session_id)
    
    total_files = transaction_row.total_files
    
    # Query all files in the transaction with their status
    result = await session.execute(
        select(
            FileInfo.id,
            FileInfo.upload_status,
            FileInfo.created_at,
            FileInfo.completed_at,
            FileInfo.error_message,
            FileInfo.user_id,
            Template.template_name,
            Transaction.transaction_id
        )
        .select_from(
            FileInfo.__table__
            .outerjoin(Template, FileInfo.template_id == Template.template_id)
            .outerjoin(TransactionBlock, FileInfo.block_id == TransactionBlock.id)
            .outerjoin(Transaction, TransactionBlock.transaction_fk == Transaction.id)
        )
        .where(Transaction.transaction_id == transaction_id)
        .order_by(FileInfo.id)
    )
    
    file_rows = result.fetchall()
    
    if not file_rows:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"No files found for transaction {transaction_id}"
        )
    
    # Check ownership for all files (owner or superuser)
    if user.role != UserRole.superuser:
        if not all(file_row.user_id == user.id for file_row in file_rows):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Not authorized to access files in this transaction"
            )
    
    # Convert to response format
    files = [
        FileStatusResponse(
            file_id=file_row.id,
            transaction_id=file_row.transaction_id,
            status=file_row.upload_status.value,
            template_name=file_row.template_name,
            created_at=file_row.created_at,
            completed_at=file_row.completed_at,
            error_message=file_row.error_message
        )
        for file_row in file_rows
    ]
    
    return TransactionStatusResponse(
        transaction_id=transaction_id,
        total_files=total_files,
        files=files
    )