from fastapi import APIRouter, Depends, HTTPException, status, BackgroundTasks
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
from typing import Dict, Any
from datetime import datetime, timezone
import os
import uuid
import mimetypes
import shutil
import asyncio
from app.db.session import get_session
from app.db.models import (
    Transaction,
    TransactionBlock,
    FileInfo,
    User,
    Template,
    UploadStatus,
    FileSource,
    UserRole,
    FileTemplateRun,
)
from app.schemas.transaction import TransactionCreatePayload, UserInfoSchema
from app.core.logging import get_logger
from app.core.security import get_current_user
from app.core.config import settings
from app.tasks.file_processing import process_uploaded_file
from app.tasks.reconciliation_task import process_transaction_reconciliation
from app.utils.file_utils import generate_secure_filename
from app.utils.audit_utils import create_file_audit_log_async, create_file_audit_logs_batch_async, generate_trace_id
from app.services.observability import observability, trace_endpoint
from app.utils.template_selection import parse_template_ids

logger = get_logger(__name__)

router = APIRouter(prefix="/transactions", tags=["transactions"])


@router.post("", status_code=status.HTTP_201_CREATED)
@trace_endpoint("create_transaction")
async def create_transaction(
    payload: TransactionCreatePayload,
    background_tasks: BackgroundTasks,
    current_user: str = Depends(get_current_user),
    session: AsyncSession = Depends(get_session)
):
    """
    Create a new transaction with blocks and files.
    """
    try:
        # Extract transaction and user information from payload
        tx_info = payload.TransactionInfo
        user_info = payload.UserInfo
        
        # Capture a single timestamp for all files in this transaction
        completion_timestamp = datetime.now(timezone.utc)

        # Handle UserInfo - derive from payload or use superuser fallback
        if not user_info:
            logger.info(f"No UserInfo provided for transaction {tx_info.TransactionId}, finding superuser")
            # Query for superuser
            superuser_query = select(User).where(User.role == UserRole.superuser).where(User.is_active == True).order_by(User.id)
            superuser_result = await session.execute(superuser_query)
            superuser = superuser_result.scalar_one_or_none()
            
            if superuser:
                user_info = UserInfoSchema(
                    UserId=superuser.id,
                    UserName=superuser.first_name,
                    UserEmail=superuser.email
                )
                logger.info(f"Using superuser {superuser.id} for transaction {tx_info.TransactionId}")
            else:
                # Fallback to authenticated user
                user_info = UserInfoSchema(
                    UserId=current_user,
                    UserName="Authenticated User",
                    UserEmail="user@example.com"
                )
                logger.warning(f"No superuser found, falling back to authenticated user {current_user}")
        else:
            # Note: Strict validation against current_user is removed per requirement
            # Use data as provided in the payload while logging for visibility
            logger.info(f"UserInfo provided in payload for transaction {tx_info.TransactionId}: {user_info.UserName} (ID: {user_info.UserId})")

        logger.info(f"Processing transaction {tx_info.TransactionId} for user {user_info.UserName}")

        # Get or generate session ID for this transaction flow
        session_id = observability.get_session_context() or observability.generate_session_id()

        # Always create a new transaction (allowing duplicates)
        # Create Transaction
        transaction = Transaction(
            transaction_id=tx_info.TransactionId,
            started_at=tx_info.TransactionStartedAt,
            total_blocks=tx_info.TotalBlocks,
            total_files=tx_info.TotalFiles,
            session_id=session_id
        )
        session.add(transaction)
        await session.flush()  # Flush to get transaction.id before creating blocks

        # Process blocks and their associated files
        file_ids_to_process = []
        audit_logs_to_create = []
        
        # Removed file count mismatch validation to allow flexibility

        for block_data in payload.Blocks:
            # Create Transaction Block using transaction.id (integer) instead of transaction_id (string)
            block = TransactionBlock(
                transaction_id=transaction.transaction_id,  # Keep string for business logic
                transaction_fk=transaction.id,  # Use transaction.id (integer) for foreign key
                block_number=block_data.BlockNumber,
                batch_size=len(block_data.Files),
            )
            session.add(block)
            await session.flush()  # To get block.id

            for file_data in block_data.Files:
                try:
                    selected_template_ids = parse_template_ids(file_data.TemplateIds)
                except ValueError as parse_error:
                    raise HTTPException(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail=f"Invalid TemplateIds '{file_data.TemplateIds}': {parse_error}"
                    )
                template_result = await session.execute(
                    select(Template).where(
                        Template.template_id.in_(selected_template_ids),
                        Template.is_deleted.is_(False),
                        Template.is_active.is_(True),
                    )
                )
                templates = template_result.scalars().all()
                template_lookup = {t.template_id: t for t in templates}
                missing_template_ids = [tid for tid in selected_template_ids if tid not in template_lookup]
                if missing_template_ids:
                    logger.error(f"Template with template_id {file_data.TemplateIds} not found or inactive")
                    raise HTTPException(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail=f"Template(s) {missing_template_ids} not found or inactive"
                    )
                primary_template_id = selected_template_ids[0]
                effective_template_ids = (
                    selected_template_ids
                    if settings.enable_multi_template_combined_output
                    else [primary_template_id]
                )
                template = template_lookup[primary_template_id]

                # Note: Path traversal checks are currently bypassed for direct API paths.
                # Ensure path separator consistency across different operating systems.
                requested_path = file_data.DocumentLocation

                # Calculate actual file size from the file system
                if not os.path.exists(requested_path):
                    logger.error(f"File not found: {requested_path}")
                    raise HTTPException(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail="File not found."
                    )

                try:
                    actual_file_size = os.path.getsize(requested_path)
                    if actual_file_size <= 0:
                        logger.error(f"File {requested_path} is empty (0 bytes)")
                        raise HTTPException(
                            status_code=status.HTTP_400_BAD_REQUEST,
                            detail="File is empty."
                        )
                except OSError as e:
                    logger.error(f"Could not get file size for {requested_path}: {e}")
                    raise HTTPException(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail="Could not access file."
                    )

                # Extract filename safely
                original_filename = os.path.basename(file_data.DocumentLocation.replace("\\", "/"))

                # Identify MIME type based on file extension
                mime_type, _ = mimetypes.guess_type(file_data.DocumentLocation)
                final_mime_type = mime_type or "application/octet-stream"

                # Generate local storage path
                pending_dir = os.path.join(settings.storage_path, "pending")
                os.makedirs(pending_dir, exist_ok=True)
                
                secure_filename = generate_secure_filename()
                local_file_path = os.path.join(pending_dir, secure_filename)

                # Copy file from external location to local storage to ensure it persists 
                # even if the original source is moved/deleted
                try:
                    await asyncio.to_thread(shutil.copy2, requested_path, local_file_path)
                    logger.info(f"Copied external file {requested_path} to {local_file_path}")
                except (shutil.Error, OSError) as e:
                    logger.error(f"Failed to copy file {requested_path} to {local_file_path}: {e}")
                    raise HTTPException(
                        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                        detail="Failed to prepare file for processing."
                    )

                # Create and persist FileInfo record
                current_timestamp = datetime.now(timezone.utc)
                file_info = FileInfo(
                    user_id=user_info.UserId,
                    original_filename=original_filename,
                    secure_filename=secure_filename,
                    file_path=local_file_path,
                    file_size=actual_file_size,
                    mime_type=final_mime_type,
                    upload_status=UploadStatus.uploaded,
                    priority=file_data.Priority,  # Use new priority mapping: 0=high, 1=medium, 2=low
                    block_id=block.id,
                    document_id=file_data.DocumentId,
                    ordinal=file_data.FileOrdinal,
                    source="API",
                    template_id=primary_template_id,
                    trace_id=generate_trace_id(),
                    session_id=session_id,
                    updated_at=current_timestamp
                )
                session.add(file_info)
                await session.flush()  # Ensure ID is generated

                # Persist run rows for single/multi template processing.
                run_rows = []
                for order, selected_template_id in enumerate(effective_template_ids, start=1):
                    selected_template = template_lookup[selected_template_id]
                    run_rows.append(
                        FileTemplateRun(
                            file_id=file_info.id,
                            template_id=selected_template_id,
                            template_name=selected_template.template_name or "",
                            template_type_id=selected_template.template_type_id,
                            selection_order=order,
                            is_primary=(selected_template_id == primary_template_id),
                            status="pending",
                        )
                    )
                session.add_all(run_rows)
                file_ids_to_process.append((file_info.id, file_info.priority))
                
                # Prepare audit log data
                all_selected_template_names = [
                    template_lookup[tid].template_name
                    for tid in effective_template_ids
                    if tid in template_lookup
                ]
                audit_logs_to_create.append({
                    "user_id": user_info.UserId,
                    "file_id": file_info.id,
                    "file_source": FileSource.API,
                    "template_name": template.template_name,
                    "template_names": all_selected_template_names,
                    "trace_id": file_info.trace_id,
                    "changes": {
                        "document_id": file_data.DocumentId,
                        "ordinal": file_data.FileOrdinal,
                        "source": "API"
                    }
                })

        await session.commit()
        logger.info(f"Transaction committed: {tx_info.TransactionId}")

        process_transaction_reconciliation.apply_async(
            args=[transaction.id],
            countdown=settings.transaction_reconciliation_window_minutes * 60,
        )
        logger.info(
            f"Queued reconciliation for transaction {tx_info.TransactionId} (db_id={transaction.id}) "
            f"in {settings.transaction_reconciliation_window_minutes} minutes"
        )

        # 1. Create audit logs synchronously in batch before triggering processing
        # to ensure UPLOAD action has the lowest ID and correct status order.
        if audit_logs_to_create:
            try:
                # Transform audit data to batch format
                batch_audit_data = [
                    {
                        "user_id": int(current_user),
                        "file_id": audit_data_log["file_id"],
                        "action": "UPLOAD",
                        "file_source": audit_data_log["file_source"],
                        "template_name": audit_data_log.get("template_name", ""),
                        "template_names": audit_data_log.get("template_names", []),
                        "trace_id": audit_data_log.get("trace_id", ""),
                        "status": "uploaded"
                    }
                    for audit_data_log in audit_logs_to_create
                ]

                await create_file_audit_logs_batch_async(batch_audit_data)
                logger.info(f"Initial UPLOAD audit logs created for {len(batch_audit_data)} files")
            except Exception as audit_error:
                logger.error(f"Failed to create batch audit logs: {audit_error}")
                # Don't block processing if audit fails

        # 2. Trigger background processing tasks after audit logs are committed
        file_ids_to_process.sort(key=lambda x: x[1])

        for fid, priority in file_ids_to_process:
            try:
                process_uploaded_file(fid)
                logger.info(f"Celery task queued for file {fid} (priority={priority}) after audit check")
            except Exception as celery_error:
                logger.error(f"Failed to queue Celery task for file {fid}: {celery_error}")

        return {"message": "Transaction created successfully", "transaction_id": tx_info.TransactionId}

    except HTTPException:
        await session.rollback()
        raise
    except Exception as e:
        await session.rollback()
        logger.error(f"Error creating transaction: {str(e)}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="An internal server error occurred while creating the transaction."
        )
