from fastapi import APIRouter, Depends, HTTPException, status, Query
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func, and_
from typing import Dict, Any, List, Optional, Union
from datetime import datetime, timezone
import os
import uuid
import mimetypes
import shutil
import asyncio
import json
from app.api.deps import get_session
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
from app.schemas.v2.transaction import TransactionCreateRequest, SingleTransactionRequest, TransactionInfoSchema, FileItemSchema, UserInfoSchema, TransactionPayload
from app.core.logging import get_logger
from app.core.config import settings
from app.tasks.file_processing import process_uploaded_file
from app.tasks.reconciliation_task import process_transaction_reconciliation
from app.utils.file_utils import generate_secure_filename
from app.utils.audit_utils import create_file_audit_log_async, create_file_audit_logs_batch_async, generate_trace_id
from app.services.observability import observability, trace_endpoint
from app.utils.template_selection import parse_template_ids

logger = get_logger(__name__)

router = APIRouter(prefix="/transactions", tags=["transactions-v2"])

FAILED_FILE_STATUSES = (UploadStatus.failed, UploadStatus.ocr_failed, UploadStatus.highlight_failed)


def _to_dict(obj):
    """Convert Pydantic model to dict if needed"""
    return obj.dict() if hasattr(obj, 'dict') else obj


def _validate_required_field(value: Any, field_name: str, strip_whitespace: bool = True) -> None:
    """Validate that a field is not empty"""
    if value is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"{field_name} cannot be empty"
        )
    
    if isinstance(value, str):
        check_value = value.strip() if strip_whitespace else value
        if check_value == "":
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"{field_name} cannot be empty"
            )




def _parse_transaction_datetime(started_at_input: Union[str, datetime]) -> datetime:
    """Parse transaction started_at datetime from various formats"""
    if isinstance(started_at_input, datetime):
        return started_at_input
    
    if not isinstance(started_at_input, str):
        logger.error(f"Unexpected type for TransactionStartedAt: {type(started_at_input)}")
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"TransactionStartedAt must be a string or datetime object, got {type(started_at_input)}"
        )
    
    try:
        return datetime.fromisoformat(started_at_input)
    except ValueError:
        # Handle Z suffix for UTC
        try:
            if started_at_input.endswith('Z'):
                started_at_input = started_at_input[:-1] + '+00:00'
            return datetime.fromisoformat(started_at_input)
        except ValueError:
            logger.warning(f"Invalid datetime format for TransactionStartedAt: {started_at_input}. Defaulting to now.")
            return datetime.now(timezone.utc)


async def _validate_file_async(requested_path: str, file_number: int) -> int:
    """Validate file exists and get file size asynchronously"""
    if not os.path.exists(requested_path):
        raise FileNotFoundError(f"File not found: {requested_path}")
    
    try:
        actual_file_size = os.path.getsize(requested_path)
        if actual_file_size <= 0:
            raise ValueError(f"File {requested_path} is empty (0 bytes)")
        return actual_file_size
    except OSError as e:
        raise OSError(f"Could not get file size for {requested_path}: {e}")


async def _copy_file_async(source_path: str, destination_path: str, file_number: int) -> None:
    """Copy file asynchronously using thread pool"""
    try:
        await asyncio.to_thread(shutil.copy2, source_path, destination_path)
        logger.debug(f"Copied file {file_number} from {source_path} to {destination_path}")
    except (shutil.Error, OSError) as e:
        raise Exception(f"Failed to copy file {file_number} from {source_path} to {destination_path}: {e}")


@router.post("", status_code=status.HTTP_201_CREATED)
@trace_endpoint("create_transaction_v2")
async def create_transaction_v2(
    payload: TransactionCreateRequest,
    session: AsyncSession = Depends(get_session)
):
    """
    Create a single transaction with files using v2 API format.
    Accepts: { "transactionId": "...", "payload": {...} }
    
    This endpoint ensures that no database records (Transaction or TransactionBlock) 
    are created until all validations (Template ID, file path existence, etc.) pass.
    """
    try:
        # Log API request details
        request_id = str(uuid.uuid4())
        logger.info(f"Transaction v2 API request started - Request ID: {request_id}")
        
        # Log the complete input JSON payload for debugging
        logger.info(f"Processing transaction: {payload.transactionId}")

        # Extract transaction and user information
        transaction_id = payload.transactionId
        transaction_info_payload = payload.payload.TransactionInfo
        files = payload.payload.Files
        user_info_payload = payload.payload.UserInfo
        
        # Get or generate session ID for this transaction flow
        session_id = observability.get_session_context() or observability.generate_session_id()
        
        # Validate required root fields
        _validate_required_field(transaction_info_payload.TransactionId, "TransactionInfo.TransactionId")
        _validate_required_field(transaction_info_payload.BlockNumber, "TransactionInfo.BlockNumber")
        
        # Handle UserInfo - since this is an open API, we derive user context from the payload
        final_user_info: Dict[str, Any] = {}
        target_user: Optional[User] = None
        
        if user_info_payload:
            payload_user_id = user_info_payload.UserId
            # Attempt to find the user specified in the payload
            user_result = await session.execute(select(User).where(User.id == payload_user_id))
            target_user = user_result.scalar_one_or_none()
            
            if target_user:
                logger.debug(f"Resolved user from payload: {target_user.email} (ID: {target_user.id})")
                final_user_info = {
                    "UserId": target_user.id,
                    "UserName": target_user.first_name,
                    "UserEmail": target_user.email
                }
            else:
                logger.warning(f"UserId {payload_user_id} in payload not found in DB. Falling back to superuser.")
        
        # Fallback logic if no user found yet
        if not target_user:
            logger.info("Resolving fallback user (superuser)")
            superuser_query = select(User).where(User.role == UserRole.superuser).where(User.is_active == True).order_by(User.id).limit(1)
            superuser_result = await session.execute(superuser_query)
            target_user = superuser_result.scalar_one_or_none()
            
            if target_user:
                final_user_info = {
                    "UserId": target_user.id,
                    "UserName": target_user.first_name,
                    "UserEmail": target_user.email
                }
            else:
                # Absolute fallback if no superuser exists (unlikely)
                logger.error("No users found in database to associate with open transaction")
                raise HTTPException(
                    status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                    detail="No suitable user found to associate with transaction"
                )

        # Parse TransactionStartedAt
        started_at = _parse_transaction_datetime(transaction_info_payload.TransactionStartedAt)
        
        # Preliminary parse of integer fields
        try:
            block_number = int(transaction_info_payload.BlockNumber)
            total_blocks = int(transaction_info_payload.TotalBlocks)
            total_files_in_payload = int(transaction_info_payload.TotalFiles)
        except (ValueError, TypeError) as e:
            logger.error(f"Failed to parse integer fields in TransactionInfo: {e}")
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Invalid numeric format in TransactionInfo: {e}"
            )

        # ---------------------------------------------------------------------
        # PHASE 1: PRE-VALIDATION (No DB records created yet)
        # ---------------------------------------------------------------------
        logger.info(f"Starting pre-validation for transaction {transaction_id}, block {block_number}")
        
        from app.tasks.aida_notification_task import notify_aida_validation_error_stateless_task
        
        async def _handle_validation_error(error_msg: str, doc_id: Optional[int] = None):
            """Helper to handle validation errors gracefully per user requirement"""
            logger.warning(f"Validation error for transaction {transaction_id}: {error_msg}")
            
            # Use the first file's document ID if none provided
            final_doc_id = doc_id or (int(files[0].DocumentId) if files and hasattr(files[0], 'DocumentId') else 0)
            
            try:
                # Trigger stateless AIDA notification
                notify_aida_validation_error_stateless_task.delay(
                    transaction_id=transaction_id,
                    document_id=final_doc_id,
                    block_number=block_number,
                    total_blocks=total_blocks,
                    total_files=total_files_in_payload,
                    error_message=error_msg
                )
            except Exception as e:
                logger.error(f"Failed to queue stateless AIDA notification: {e}")

            # Return success response as requested
            return {
                "message": "Transactions accepted (validation pending/failed)",
                "results": [
                    {
                        "transaction_id": transaction_id,
                        "status": "accepted_with_errors",
                        "error_detail": error_msg,
                        "files_processed": 0,
                        "blocks_created": 0,
                        "block_number": block_number
                    }
                ],
                "total_transactions": 1,
                "total_files_processed": 0
            }

        # 1. Block range validation
        if block_number < 1 or block_number > total_blocks:
            return await _handle_validation_error(f"BlockNumber {block_number} is out of range (1 - {total_blocks})")

        # 2. Transaction Consistency and Duplicate Block Validation
        existing_transaction_result = await session.execute(
            select(Transaction)
            .where(Transaction.transaction_id == transaction_id)
            .order_by(Transaction.created_at.desc())
            .limit(1)
        )
        existing_transaction = existing_transaction_result.scalar_one_or_none()
        
        target_transaction: Optional[Transaction] = None
        if existing_transaction:
            # Check for duplicate block number
            existing_block_result = await session.execute(
                select(TransactionBlock).where(
                    and_(
                        TransactionBlock.transaction_fk == existing_transaction.id,
                        TransactionBlock.block_number == block_number
                    )
                ).limit(1)
            )
            existing_block = existing_block_result.scalar_one_or_none()
            
            if existing_block:
                logger.info(f"Duplicate BlockNumber {block_number} detected for transaction {transaction_id}. Handling gracefully.")
                return await _handle_validation_error(f"Duplicate BlockNumber {block_number} for transaction {transaction_id}")

            # Validate consistency
            if existing_transaction.total_blocks != total_blocks:
                return await _handle_validation_error(f"Mismatched TotalBlocks: expected {existing_transaction.total_blocks}, got {total_blocks}")
            elif existing_transaction.total_files != total_files_in_payload:
                return await _handle_validation_error(f"Mismatched TotalFiles: expected {existing_transaction.total_files}, got {total_files_in_payload}")

            # Check if this block completes the transaction, and if so, check TotalFiles
            distinct_blocks_result = await session.execute(
                select(func.count(func.distinct(TransactionBlock.block_number)))
                .where(TransactionBlock.transaction_fk == existing_transaction.id)
            )
            existing_blocks_count = distinct_blocks_result.scalar() or 0
            
            if existing_blocks_count == existing_transaction.total_blocks - 1:
                # This is the final block
                total_files_result = await session.execute(
                    select(func.count(FileInfo.id))
                    .join(TransactionBlock, FileInfo.block_id == TransactionBlock.id)
                    .where(TransactionBlock.transaction_fk == existing_transaction.id)
                )
                existing_files_count = total_files_result.scalar() or 0
                expected_total_files = existing_files_count + len(files)
                
                if expected_total_files != existing_transaction.total_files:
                    return await _handle_validation_error(
                        f"Transaction validation failed: Mismatched TotalFiles (expected {existing_transaction.total_files}, got {expected_total_files})"
                    )

            # Note: Strict ownership validation is removed per requirement
            # In open API mode, we allow subsequent blocks to be added even if the UserId differs
            logger.info(f"Adding block {block_number} to existing transaction {transaction_id}")
            
            target_transaction = existing_transaction
        else:
            if total_blocks == 1 and len(files) != total_files_in_payload:
                return await _handle_validation_error(
                    f"Transaction validation failed: Mismatched TotalFiles (expected {total_files_in_payload}, got {len(files)})"
                )
        
        # 3. Template validation (Load all unique templates first)
        unique_template_ids = set()
        file_template_map: Dict[int, List[int]] = {}
        for i, file_item in enumerate(files):
            try:
                template_ids_for_file = parse_template_ids(file_item.TemplateIds)
                if not template_ids_for_file:
                    return await _handle_validation_error(
                        f"File {i+1} (DocumentId: {file_item.DocumentId}) is missing TemplateIds",
                        doc_id=int(file_item.DocumentId) if file_item.DocumentId else None
                    )
                file_template_map[i] = template_ids_for_file
                unique_template_ids.update(template_ids_for_file)
            except (ValueError, TypeError) as parse_error:
                return await _handle_validation_error(
                    f"Invalid TemplateId format for File {i+1}: {file_item.TemplateIds} ({parse_error})",
                    doc_id=int(file_item.DocumentId) if file_item.DocumentId else None
                )
        
        template_lookup = {}
        if unique_template_ids:
            templates_query = select(Template).where(
                Template.template_id.in_(unique_template_ids),
                Template.is_deleted.is_(False),
                Template.is_active.is_(True)
            )
            templates_result = await session.execute(templates_query)
            templates = templates_result.scalars().all()
            template_lookup = {template.template_id: template for template in templates}
            
            # Check if all requested templates exist and are active
            for tid in unique_template_ids:
                if tid not in template_lookup:
                    # Find first document matching this template for reporting
                    error_doc_id = None
                    for idx, f_item in enumerate(files):
                        if tid in file_template_map.get(idx, []):
                            error_doc_id = int(f_item.DocumentId)
                            break
                    return await _handle_validation_error(
                        f"Template {tid} not found or inactive",
                        doc_id=error_doc_id
                    )
        
        # 4. File system and field validation
        file_validations = []
        for i, file_item_v in enumerate(files):
            requested_path = file_item_v.DocumentLocation
            document_id_v = str(file_item_v.DocumentId)
            
            if not document_id_v or document_id_v.strip() == "":
                return await _handle_validation_error(f"File {i+1} DocumentId is required")
            if not requested_path or requested_path.strip() == "":
                return await _handle_validation_error(f"File {i+1} DocumentLocation is required", doc_id=int(document_id_v) if document_id_v.isdigit() else None)
            
            if not os.path.exists(requested_path):
                return await _handle_validation_error(
                    f"File not found at source location: {requested_path}",
                    doc_id=int(document_id_v) if document_id_v.isdigit() else None
                )
                
            try:
                actual_file_size = os.path.getsize(requested_path)
                if actual_file_size <= 0:
                    return await _handle_validation_error(
                        f"File {requested_path} is empty (0 bytes)",
                        doc_id=int(document_id_v) if document_id_v.isdigit() else None
                    )
            except OSError as e:
                return await _handle_validation_error(
                    f"Could not get file size for {requested_path}: {e}",
                    doc_id=int(document_id_v) if document_id_v.isdigit() else None
                )
            
            # Resolve template mapping for PHASE 2
            template_ids_for_file = file_template_map.get(i, [])
            effective_template_ids = (
                template_ids_for_file
                if settings.enable_multi_template_combined_output
                else template_ids_for_file[:1]
            )
            primary_template_id = template_ids_for_file[0]
            primary_template_obj = template_lookup[primary_template_id]
            template_objs = [template_lookup[tid] for tid in effective_template_ids]
            
            file_validations.append({
                "index": i,
                "requested_path": requested_path,
                "document_id": document_id_v,
                "file_size": actual_file_size,
                "template_ids": template_ids_for_file,
                "templates": template_objs,
                "primary_template": primary_template_obj,
                "original_filename": os.path.basename(requested_path.replace("\\", "/"))
            })

        # ---------------------------------------------------------------------
        # PHASE 2: DATABASE OPERATIONS (Validations passed)
        # ---------------------------------------------------------------------
        
        is_new_transaction = target_transaction is None
        if target_transaction:
            # Update existing transaction
            target_transaction.session_id = session_id
            target_transaction.updated_at = datetime.now(timezone.utc)
        else:
            # Create new transaction
            target_transaction = Transaction(
                transaction_id=transaction_id,
                started_at=started_at,
                total_blocks=total_blocks,
                total_files=total_files_in_payload,
                session_id=session_id
            )
            session.add(target_transaction)
            await session.flush()

        assert target_transaction is not None
        target_transaction.status = "pending"
        target_transaction.updated_at = datetime.now(timezone.utc)

        # Create Transaction Block
        block = TransactionBlock(
            transaction_id=target_transaction.transaction_id,
            transaction_fk=target_transaction.id,
            block_number=block_number,
            batch_size=len(files)
        )
        session.add(block)
        await session.flush()
        logger.info(f"Created block {block_number} for transaction {transaction_id}")

        # ---------------------------------------------------------------------
        # PHASE 3: FILE PROCESSING & COPIES
        # ---------------------------------------------------------------------
        file_info_records: List[Any] = []
        file_copy_tasks = []
        all_audit_logs_to_create = []
        completion_timestamp = datetime.now(timezone.utc)
        
        for i, val in enumerate(file_validations):
            file_data_payload = files[i]
            requested_path = val["requested_path"]
            actual_file_size = val["file_size"]
            template_obj_ref = val["primary_template"]
            selected_template_ids = val["template_ids"]
            selected_templates = val["templates"]
            
            # Prepare for copy
            pending_dir = os.path.join(settings.storage_path, "pending")
            os.makedirs(pending_dir, exist_ok=True)
            secure_filename = generate_secure_filename()
            local_file_path = os.path.join(pending_dir, secure_filename)
            
            file_copy_tasks.append(_copy_file_async(requested_path, local_file_path, i+1))
            
            mime_type, _ = mimetypes.guess_type(requested_path)
            final_mime_type = mime_type or "application/octet-stream"
            
            file_info = FileInfo(
                user_id=final_user_info["UserId"],
                original_filename=val["original_filename"],
                secure_filename=secure_filename,
                file_path=local_file_path,
                file_size=actual_file_size,
                mime_type=final_mime_type,
                upload_status=UploadStatus.pending,
                priority=int(file_data_payload.Priority) if str(file_data_payload.Priority).isdigit() else 0,
                block_id=block.id,
                document_id=int(file_data_payload.DocumentId),
                ordinal=int(file_data_payload.FileOrdinal) if str(file_data_payload.FileOrdinal).isdigit() else 0,
                source="API",
                template_id=template_obj_ref.template_id,
                trace_id=generate_trace_id(),
                session_id=session_id,
                updated_at=datetime.now(timezone.utc)
            )
            file_info_records.append(file_info)
            session.add(file_info)
            await session.flush()

            run_rows = []
            for order, selected_template in enumerate(selected_templates, start=1):
                run_rows.append(
                    FileTemplateRun(
                        file_id=file_info.id,
                        template_id=selected_template.template_id,
                        template_name=selected_template.template_name or "",
                        template_type_id=selected_template.template_type_id,
                        selection_order=order,
                        is_primary=(selected_template.template_id == selected_template_ids[0]),
                        status="pending",
                    )
                )
            session.add_all(run_rows)
            
            all_audit_logs_to_create.append({
                "user_id": final_user_info["UserId"],
                "file_id": None, # Set after flush
                "action": 'UPLOAD',
                "file_source": FileSource.API,
                "template_name": template_obj_ref.template_name,
                "template_names": [t.template_name for t in selected_templates],
                "changes": {
                    "document_id": file_data_payload.DocumentId,
                    "ordinal": file_data_payload.FileOrdinal,
                    "source": FileSource.API,
                    "priority": file_data_payload.Priority,
                    "status": "pending"
                },
                "trace_id": file_info.trace_id,
                "completion_timestamp": completion_timestamp,
                "status": "pending"
            })

        # Execute all file copy tasks
        copy_results = await asyncio.gather(*file_copy_tasks, return_exceptions=True)
        for i, result in enumerate(copy_results):
            if isinstance(result, Exception):
                logger.error(f"File copy failure: {result}")
                raise HTTPException(
                    status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                    detail=f"Failed to prepare file(s) for processing: {result}"
                )

        await session.flush()
        
        # Update audit logs with actual file IDs
        for i, audit_data in enumerate(all_audit_logs_to_create):
            audit_data["file_id"] = file_info_records[i].id

        logger.info(f"Created {len(file_info_records)} FileInfo records")

        # ---------------------------------------------------------------------
        # PHASE 4: COMPLETENESS CHECK & TRIGGER
        # ---------------------------------------------------------------------
        trigger_processing_file_ids: List[int] = []
        is_partial = False
        
        distinct_blocks_result = await session.execute(
            select(func.count(func.distinct(TransactionBlock.block_number)))
            .where(TransactionBlock.transaction_fk == target_transaction.id)
        )
        received_blocks = distinct_blocks_result.scalar() or 0
        is_partial = bool(received_blocks < target_transaction.total_blocks)
        
        if received_blocks == target_transaction.total_blocks:
            logger.info(f"Transaction {transaction_id} is complete and valid.")
            trigger_result = await session.execute(
                select(FileInfo.id).join(TransactionBlock).where(
                    and_(TransactionBlock.transaction_fk == target_transaction.id, FileInfo.upload_status == UploadStatus.pending)
                )
            )
            trigger_processing_file_ids = list(trigger_result.scalars().all())
        else:
            logger.info(f"Transaction {transaction_id} is partial ({received_blocks}/{target_transaction.total_blocks}).")
            trigger_processing_file_ids = [fi.id for fi in file_info_records if hasattr(fi, 'id') and fi.id is not None]

        # ---------------------------------------------------------------------
        # PHASE 4: FINALIZATION (Commit and Trigger)
        # ---------------------------------------------------------------------
        await session.commit()
        logger.info("Database transaction committed successfully")

        if is_new_transaction:
            process_transaction_reconciliation.apply_async(
                args=[target_transaction.id],
                countdown=settings.transaction_reconciliation_window_minutes * 60,
            )
            logger.info(
                f"Queued reconciliation for transaction {transaction_id} (db_id={target_transaction.id}) "
                f"in {settings.transaction_reconciliation_window_minutes} minutes"
            )

        # AIDA: Notify (Background)
        from app.tasks.aida_notification_task import notify_aida_document_status_task, notify_aida_process_report_task
        
        is_partial = False
        if target_transaction is not None:
             # Check if we have all blocks
             received_blocks_query = select(func.count(TransactionBlock.id)).where(TransactionBlock.transaction_fk == target_transaction.id)
             received_blocks_result = await session.execute(received_blocks_query)
             received_blocks = received_blocks_result.scalar() or 0
             is_partial = received_blocks < target_transaction.total_blocks

        override_status = "IN_PROGRESS" if is_partial else None
        override_message = f"Block {block_number} of {total_blocks} received. Waiting for remaining blocks." if is_partial else None
        
        for file_info_rec in file_info_records:
            try:
                # Notify document status
                notify_aida_document_status_task.delay(
                    file_info_rec.id,
                    override_status=override_status,
                    override_message=override_message
                )
                
                # If disk operation failed, notify process report failure
                if file_info_rec.upload_status in FAILED_FILE_STATUSES:
                    notify_aida_process_report_task.delay(
                        file_info_rec.id, 
                        success=False, 
                        error_message=file_info_rec.error_message or "Unknown disk operation error"
                    )
            except Exception as aida_err:
                logger.warning(f"[AIDA] Failed to queue notifications for file {file_info_rec.id}: {aida_err}")

        # 1. Create audit logs synchronously in batch before triggering processing
        # to ensure UPLOAD action has the lowest ID and correct status order.
        if all_audit_logs_to_create:
            try:
                batch_audit_data = [
                    {
                        "user_id": audit_data_log["user_id"],
                        "file_id": audit_data_log["file_id"],
                        "action": "UPLOAD",
                        "file_source": FileSource.API,
                        "template_name": audit_data_log.get("template_name", ""),
                        "template_names": audit_data_log.get("template_names", []),
                        "trace_id": audit_data_log.get("trace_id", ""),
                        "status": "uploaded"
                    }
                    for audit_data_log in all_audit_logs_to_create
                ]
                await create_file_audit_logs_batch_async(batch_audit_data)
                logger.info(f"Initial UPLOAD audit logs created for {len(batch_audit_data)} files")
            except Exception as audit_error:
                logger.error(f"Failed to create batch audit logs: {audit_error}")
                # Don't block processing if audit fails

        # 2. Trigger processing after audit logs are committed
        failed_to_queue = []
        for fid in trigger_processing_file_ids:
            try:
                process_uploaded_file(fid)
                logger.info(f"Celery task queued for file {fid} after audit check")
            except Exception as celery_error:
                logger.error(f"Failed to queue Celery task: {celery_error}")
                failed_to_queue.append(fid)

        fids_processed = [f_rec.id for f_rec in file_info_records if f_rec.upload_status not in FAILED_FILE_STATUSES]
        
        logger.info(f"Transaction v2 API request completed successfully - Request ID: {request_id}")
        return {
            "message": "Transactions created successfully",
            "results": [
                {
                    "transaction_id": transaction_id,
                    "status": "created",
                    "files_processed": len(fids_processed),
                    "blocks_created": 1,
                    "block_number": block_number
                }
            ],
            "total_transactions": 1,
            "total_files_processed": len(fids_processed)
        }

    except HTTPException:
        await session.rollback()
        raise
    except Exception as e:
        logger.error(f"Error creating v2 transaction: {str(e)}", exc_info=True)
        await session.rollback()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="An internal server error occurred while creating the transaction."
        )
