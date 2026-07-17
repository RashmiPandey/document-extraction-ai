"""File endpoints"""
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from typing import Dict, Any

from app.api.deps import get_current_db_user, get_session
from app.core.logging import get_logger
from app.db.models import FileInfo, FinalResult, User, UserRole
from app.schemas import FileMergedDataResponse
from app.services.observability import trace_endpoint

logger = get_logger(__name__)

router = APIRouter(prefix="/file", tags=["File"])


@router.get("/{file_id}", response_model=FileMergedDataResponse)
@trace_endpoint("get_file_merged_data")
async def get_file_merged_data(
    file_id: int,
    user: User = Depends(get_current_db_user),
    session: AsyncSession = Depends(get_session)
):
    """
    Get merged data for a processed file.

    Returns the merged_data JSON from the final_results table for the specified file_id.
    Only file owners or superusers can access the data.
    """
    logger.info(f"User {user.id} requesting merged data for file {file_id}")

    # Check if file exists and user has access
    file_info = await session.scalar(
        select(FileInfo).where(
            FileInfo.id == file_id,
            FileInfo.is_deleted.is_(False)
        )
    )

    if not file_info:
        logger.warning(f"File {file_id} not found for user {user.id}")
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="File not found"
        )
    
    # Propagate session context from the uploaded file for Langfuse tracking
    if file_info.session_id:
        from app.services.observability import set_session_context
        set_session_context(file_info.session_id)

    # Check ownership (owner or superuser)
    if file_info.user_id != user.id and user.role != UserRole.superuser:
        logger.warning(f"User {user.id} attempted to access file {file_id} owned by {file_info.user_id}")
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Not authorized to access this file"
        )

    # Get merged data from final_results
    final_result = await session.scalar(
        select(FinalResult).where(FinalResult.file_id == file_id)
    )

    if not final_result:
        logger.warning(f"No final result found for file {file_id}")
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Merged data not found for this file"
        )

    logger.info(f"Successfully retrieved merged data for file {file_id} (user: {user.id})")

    # Build our standard response payload
    response_payload = FileMergedDataResponse(
        file_id=file_id,
        merged_data=final_result.merged_data
    )

    # Return database data directly (AIDA notifications are triggered automatically on status changes)
    return response_payload
