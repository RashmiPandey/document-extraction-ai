import logging
import os
import shutil
from pathlib import Path
from typing import List
import uuid
import mimetypes
from datetime import datetime, timezone, timedelta

from fastapi import APIRouter, Depends, UploadFile, File, Form, HTTPException, Query, status, BackgroundTasks, Request
from fastapi.responses import FileResponse
from sqlalchemy import select, func, cast, desc, asc, and_, case, text
from sqlalchemy.types import String
from sqlalchemy.sql import Select
from sqlalchemy.ext.asyncio import AsyncSession
from typing import Optional, Literal, Dict, Any

# New structure imports
from app.api.deps import get_current_db_user
from app.core.security import get_current_user
from app.db.session import get_session, AsyncSessionLocal
from app.db.models import (
    FileInfo,
    UploadStatus,
    User,
    Template,
    FileAudit,
    FileSource,
    FinalStatus,
    Priority,
    FileTemplateRun,
    TemplateType,
)
from app.db.models.audit import FileAuditStatus
from app.schemas import UploadFileResponse, FileInfoResponse, FileCountResponse, RecentFileResponse, UploadActivityDataPoint, UploadActivityResponse, FileStatusListResponse, DashboardResponse
from app.tasks.file_processing import process_uploaded_file
from app.utils.file_utils import generate_secure_filename
from app.utils.audit_utils import generate_trace_id, create_file_audit_log_async
from app.services.observability import observability
from app.core.config import settings
from app.utils.template_selection import ensure_template_ids
from fastapi import Depends, HTTPException
from fastapi.responses import FileResponse
from pathlib import Path
from sqlalchemy.ext.asyncio import AsyncSession

# File validation constants
MAX_FILES = 10
MAX_FILE_SIZE = 20 * 1024 * 1024  # 20MB

# Status constants for maintainability
COMPLETED_STATUSES = ['completed', 'review_required']
IN_PROGRESS_STATUSES = ['pending', 'processing', 'analyzing', 'queued', 'uploaded', 'processed']
FAILED_STATUSES = ['failed', 'ocr_failed', 'highlight_failed']


logger = logging.getLogger(__name__)


def _apply_user_filter(query: Select, user: User) -> Select:
    """Apply user role-based filtering and exclude deleted files to SQLAlchemy queries.

    - Always excludes soft deleted files (is_deleted = True)
    - Superusers see all non-deleted records
    - Normal users see only their own non-deleted records
    """
    # Always exclude soft deleted files
    query = query.where(FileInfo.is_deleted.is_(False))

    # Apply user role filtering
    if user.role != "superuser":
        return query.where(FileInfo.user_id == user.id)
    return query


def create_failed_file_status(current_user: str, filename: str, mime_type: str, file_size: int, error_message: str, template_id: int, session: AsyncSession):
    """Helper function to create FileInfo record for failed uploads."""
    file_status = FileInfo(
        user_id=int(current_user),
        original_filename=filename,
        secure_filename="",
        file_size=file_size,
        mime_type=mime_type,
        upload_status=UploadStatus.failed,
        template_id=template_id,  # Link to intended template even for failed uploads
        file_path="",
        error_message=error_message,
        updated_at=datetime.now(timezone.utc),
        created_at=datetime.now(timezone.utc)   # Explicitly set created_at to align with application time
    )
    session.add(file_status)
    return file_status


router = APIRouter(prefix="/uploads", tags=["uploads"])

# Create documents directory and status subdirectories if they don't exist
os.makedirs("documents", exist_ok=True)
os.makedirs("documents/pending", exist_ok=True)
os.makedirs("documents/failed", exist_ok=True)



def detect_file_source(request) -> FileSource:
    """
    Detect the source of file upload based on request context.
    - Check for specific headers, auth methods, or patterns
    """
    headers = getattr(request, 'headers', {})

    # Check for explicit batch job header (highest priority)
    if headers.get('X-File-Source') == 'batch':
        return FileSource.BATCH_JOB_FTP

    # Check for API key header (API uploads)
    if headers.get('X-API-Key'):
        return FileSource.API

    # Check for batch processing indicators
    if headers.get('X-Batch-Process') == 'true':
        return FileSource.BATCH_JOB_FTP

    # UI DETECTION: Check Content-Type FIRST (multipart = UI - definitive for your /upload/files endpoint)
    content_type = headers.get('content-type', '').lower()
    if 'multipart/form-data' in content_type:
        return FileSource.UI  # Your UI uploads will be detected here

    # Check User-Agent for programmatic access patterns
    user_agent = headers.get('user-agent', '').lower()
    programmatic_indicators = [
        'python', 'curl', 'wget', 'postman', 'httpie', 'axios',
        'requests', 'urllib', 'go-http-client', 'java/', 'apache-httpclient'
    ]

    if any(indicator in user_agent for indicator in programmatic_indicators):
        return FileSource.API

    # Check for API-specific headers (only after UI check fails)
    api_headers = ['authorization', 'x-requested-with']
    if any(header in [h.lower() for h in headers.keys()] for header in api_headers):
        # Additional check: if Authorization header exists and looks like API key
        auth_header = headers.get('Authorization', '').lower()
        if auth_header.startswith(('bearer ', 'token ', 'apikey ')):
            return FileSource.API

    # No specific source detected - could be unknown or require explicit header
    # Raise HTTPException instead of ValueError to avoid leaking headers in logs and provide proper API response
    raise HTTPException(
        status_code=status.HTTP_400_BAD_REQUEST,
        detail="Unable to determine file source from request headers. Please provide explicit source identification."
    )


@router.post("/files", response_model=List[UploadFileResponse])
async def upload_files(
    request: Request,  # Add request parameter for source detection
    background_tasks: BackgroundTasks,
    files: List[UploadFile] = File(...),
    template_ids: Optional[str] = Form(
        None,
        description="Template selection input. Supports single or multiple IDs. Examples: '1', '1,2', or '[1,2]'.",
    ),
    current_user: str = Depends(get_current_user),
    session: AsyncSession = Depends(get_session)
):
    """
    Upload multiple files with validation-first approach.
    Files are validated first, then moved to pending/failed folders based on validation results.

    Validation rules:
    - Maximum 10 files per upload
    - At least one valid template must be selected
    - File size maximum 20MB
    - No duplicate filenames in batch
    """
    raw_template_ids_provided = bool(str(template_ids).strip()) if template_ids is not None else False
    legacy_template_id: Optional[int] = None
    try:
        form_data = await request.form()
        legacy_template_id_raw = form_data.get("template_id")
        if legacy_template_id_raw not in (None, ""):
            legacy_template_id = int(str(legacy_template_id_raw).strip())
    except ValueError as parse_error:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Invalid template_id: {parse_error}",
        )

    try:
        # Prefer new contract: when template_ids is provided, ignore legacy template_id.
        selected_template_ids = ensure_template_ids(
            None if raw_template_ids_provided else legacy_template_id,
            template_ids,
        )
    except ValueError as parse_error:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Invalid template selection: {parse_error}",
        )
    if not selected_template_ids:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="At least one template must be selected",
        )
    primary_template_id = selected_template_ids[0]
    # Persist all selected templates for each uploaded file.
    # This ensures File Manager and downstream template-run processing reflect
    # the actual multi-template selection made by the user.
    effective_template_ids = selected_template_ids
    logger.info(
        f"File upload request: {len(files)} files for user {current_user} with "
        f"template_ids={selected_template_ids}"
    )
    
    # Capture a single timestamp for the entire batch
    batch_timestamp = datetime.now(timezone.utc)

    results = []

    # Validate maximum file count
    if len(files) > MAX_FILES:
        logger.warning(f"Upload failed: Too many files ({len(files)}) for user {current_user}")
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Too many files. Maximum allowed: {MAX_FILES}"
        )

    templates_result = await session.execute(
        select(Template).where(
            and_(
                Template.template_id.in_(selected_template_ids),
                Template.is_deleted == False
            )
        )
    )
    templates = templates_result.scalars().all()
    template_lookup = {template.template_id: template for template in templates}
    missing_template_ids = [tid for tid in selected_template_ids if tid not in template_lookup]
    if missing_template_ids:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Template(s) not found or deleted: {missing_template_ids}"
        )
    template = template_lookup[primary_template_id]

    # Track filenames in current batch to detect duplicates
    batch_filenames = set()

    for file in files:
        if not file.filename:
            continue  # Skip files without names

        validation_error = None
        mime_type = mimetypes.guess_type(file.filename)[0] or "application/octet-stream"

        # VALIDATION PHASE - Check all conditions before upload

        # 1. Check for duplicate filename in current batch
        if file.filename in batch_filenames:
            validation_error = "Duplicate filename in current upload batch"

        # 2. Check if file already exists in database for this user
        # NOTE: Removed duplicate file check to allow duplicate uploads
        # if validation_error is None:
        #     existing_file = await session.scalar(
        #         select(FileInfo).where(
        #             FileInfo.user_id == int(current_user),
        #             FileInfo.original_filename == file.filename,
        #             cast(FileInfo.upload_status, String).in_(COMPLETED_STATUSES)
        #         )
        #     )
        #     if existing_file:
        #         validation_error = f"File '{file.filename}' has already been uploaded"

        # DETERMINE DESTINATION BASED ON VALIDATION
        if validation_error is None:
            # Valid file - will go to pending folder
            destination_folder = "documents/pending"
            db_status = UploadStatus.pending
            status_msg = "File uploaded to pending"
            final_file_path = None
        else:
            # Invalid file - will go to failed folder
            destination_folder = "documents/failed"
            db_status = UploadStatus.failed
            status_msg = "error"
            final_file_path = None

        # UPLOAD FILE TO APPROPRIATE FOLDER
        secure_filename = generate_secure_filename()
        file_size = 0
        upload_success = False
        temp_file_path = None  # Initialize to prevent UnboundLocalError

        try:
            # Stream file and check size limit
            temp_file_path = os.path.join("documents", secure_filename)

            with open(temp_file_path, "wb") as f:
                chunk_size = 64 * 1024  # 64KB chunks
                while True:
                    chunk = await file.read(chunk_size)
                    if not chunk:
                        break
                    file_size += len(chunk)

                    # Check size limit during streaming
                    if file_size > MAX_FILE_SIZE:
                        validation_error = f"File exceeds maximum size of {MAX_FILE_SIZE // (1024 * 1024)}MB"
                        destination_folder = "documents/failed"
                        db_status = UploadStatus.failed
                        status_msg = "error"
                        break

                    f.write(chunk)

            # Move file to appropriate folder based on validation result
            if validation_error is None:
                # Valid file - move to pending
                final_file_path = os.path.join(destination_folder, secure_filename)
                shutil.move(temp_file_path, final_file_path)
                batch_filenames.add(file.filename)  # Add to successful batch
                upload_success = True
                logger.info(f"File moved to pending: {final_file_path}")
            else:
                # Invalid file - move to failed
                final_file_path = os.path.join(destination_folder, secure_filename)
                shutil.move(temp_file_path, final_file_path)
                upload_success = True
                logger.warning(f"File moved to failed: {final_file_path} - {validation_error}")

        except Exception as err:
            logger.exception(f"Unexpected error processing file: {file.filename}")
            validation_error = "An unexpected error occurred while processing the file."
            destination_folder = "documents/failed"
            db_status = UploadStatus.failed
            status_msg = "error"

            # Clean up temp file if it exists
            if os.path.exists(temp_file_path):
                try:
                    os.remove(temp_file_path)
                except OSError:
                    pass

        # CREATE DATABASE RECORD only for SUCCESSFUL uploads
        file_record = None

        if not validation_error:
            # Generate unique trace_id for this file and capture session_id for end-to-end flow tracking.
            # session_id is set by TracingMiddleware from the X-Session-ID header or auto-generated.
            # Storing it on FileInfo means Celery workers can restore it from the DB even across processes.
            file_trace_id = generate_trace_id()
            session_id = observability.get_session_context() or observability.generate_session_id()

            # Detect file source
            try:
                file_source = detect_file_source(request)
                source_value = file_source.value
            except HTTPException:
                # If detection fails, default to API
                source_value = "API"

            file_record = FileInfo(
                user_id=int(current_user),
                original_filename=file.filename,
                secure_filename=secure_filename,
                file_size=file_size,
                mime_type=mime_type,
                upload_status=db_status,
                priority=0,  # Set priority to 0 (high priority) for UI upload
                template_id=primary_template_id,
                trace_id=file_trace_id,
                session_id=session_id,      # ← stored so Celery workers can restore the session
                file_path=final_file_path or "",
                source=source_value,
                error_message=None,
                updated_at=batch_timestamp,
                created_at=batch_timestamp
            )
            session.add(file_record)

            # COMMIT FILE RECORD FIRST to ensure FK integrity
            try:
                await session.commit()
                logger.info(f"File record committed successfully: id={file_record.id}, status={db_status.value}")

                # Persist one run per selected template (additive schema for multi-template).
                run_rows = []
                for order, selected_template_id in enumerate(effective_template_ids, start=1):
                    selected_template = template_lookup[selected_template_id]
                    run_rows.append(
                        FileTemplateRun(
                            file_id=file_record.id,
                            template_id=selected_template_id,
                            template_name=selected_template.template_name or "",
                            template_type_id=selected_template.template_type_id,
                            selection_order=order,
                            is_primary=(selected_template_id == primary_template_id),
                            status="pending",
                        )
                    )
                session.add_all(run_rows)
                await session.commit()
                
                # AUDIT: Log upload (Sync/Await before processing)
                try:
                    file_source = detect_file_source(request)
                    # Collect all selected template names for multi-template audit support.
                    all_selected_template_names = [
                        template_lookup[tid].template_name
                        for tid in effective_template_ids
                        if tid in template_lookup
                    ]
                    # We await the audit log creation synchronously before processing
                    # to ensure it has a lower ID than any subsequent failure/status logs.
                    # This prevents race conditions in the Audit Trail.
                    await create_file_audit_log_async(
                        user_id=int(current_user),
                        file_id=file_record.id,
                        action="UPLOAD",
                        file_source=file_source,
                        template_name=template.template_name,
                        template_names=all_selected_template_names,
                        trace_id=file_trace_id,
                        status="uploaded"
                    )
                    logger.info(f"Initial UPLOAD audit log created for file {file_record.id}")
                except Exception as audit_error:
                    logger.error(f"Failed to create initial audit log: {audit_error}")
            except Exception as commit_error:
                logger.error(f"Failed to commit file record: {commit_error}")
                await session.rollback()
                validation_error = "Database error occurred"
                file_record = None

        # Audit log will be created when processing completes

            # TRIGGER CELERY TASK for processing
            if not validation_error and file_record is not None:
                try:
                    process_uploaded_file(file_record.id)
                    logger.info(f"Celery task queued for file {file_record.id}")
                except Exception as celery_error:
                    logger.error(f"Failed to queue Celery task for file {file_record.id}: {celery_error}")
                    # Don't fail upload if Celery queuing fails - file is already saved

            file_id = file_record.id if validation_error is None else None

            results.append(UploadFileResponse(
                filename=file.filename,
                status=status_msg,
                error=validation_error,
                id=file_id
            ))

    try:
        await session.commit()
        successful_count = len([r for r in results if not r.error])
        failed_count = len([r for r in results if r.error])
        logger.info(f"Upload session completed for user {current_user}: {successful_count} pending, {failed_count} failed")
    except Exception as commit_error:
        logger.error(f"Failed to commit upload session for user {current_user}: {commit_error}")
        await session.rollback()
        raise commit_error

    return results


@router.get("/status", response_model=FileStatusListResponse)
async def get_upload_status(
    page_number: int = Query(..., alias="pageNumber", ge=1, description="Page number (1-based)"),
    page_size: int = Query(..., alias="pageSize", ge=1, le=100, description="Number of items per page"),
    status: Optional[str] = Query(None, description="Filter by upload status (pending, completed, uploaded, failed)"),
    date_from: Optional[datetime] = Query(None, description="Filter files uploaded after this date (ISO format)"),
    date_to: Optional[datetime] = Query(None, description="Filter files uploaded before this date (ISO format)"),
    filename: Optional[str] = Query(None, description="Filter by filename (partial match, case-insensitive)"),
    sort_by: Optional[str] = Query(None, description="Sort by column (created_at, updated_at, original_filename, file_size, uploaded_by_name, priority)"),
    sort_order: Optional[Literal["asc", "desc"]] = Query(None, description="Sort order (asc or desc)"),
    user: User = Depends(get_current_db_user),
    session: AsyncSession = Depends(get_session)
):
    """
    Get upload status for all users with optional filters, sorting, and pagination.
    Requires a valid user role for access.
    """
    logger.info(f"Upload status request with filters: page_number={page_number}, page_size={page_size}, status={status}, date_from={date_from}, date_to={date_to}, filename={filename}, sort_by={sort_by}, sort_order={sort_order}")

    # Build base query - superusers see all files, normal users see only their own
    base_query = _apply_user_filter(select(FileInfo, func.concat(User.first_name, ' ', User.last_name).label('uploaded_by_name')).join(User, FileInfo.user_id == User.id), user)

    # Apply filters
    if status:
        try:
            upload_status = UploadStatus(status.lower())
            base_query = base_query.where(cast(FileInfo.upload_status, String) == upload_status.value)
        except ValueError:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Invalid status value. Must be one of: {[s.value for s in UploadStatus]}"
            )

    if date_from:
        base_query = base_query.where(FileInfo.created_at >= date_from)

    if date_to:
        base_query = base_query.where(FileInfo.created_at <= date_to)

    if filename:
        base_query = base_query.where(FileInfo.original_filename.ilike(f"%{filename}%"))

    # Get total count
    count_query = select(func.count()).select_from(base_query.subquery())
    total_result = await session.execute(count_query)
    total = total_result.scalar()

    # Apply sorting (defaults: sort_by="created_at", sort_order="desc")
    sort_by = sort_by or "created_at"
    sort_order = sort_order or "desc"

    valid_sort_columns = {
        "created_at": FileInfo.created_at,
        "updated_at": FileInfo.updated_at,
        "original_filename": FileInfo.original_filename,
        "file_size": FileInfo.file_size,
        "uploaded_by_name": func.concat(User.first_name, ' ', User.last_name),
        "priority": FileInfo.priority,
    }

    if sort_by not in valid_sort_columns:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Invalid sort_by value. Must be one of: {list(valid_sort_columns.keys())}"
        )

    sort_column = valid_sort_columns[sort_by]
    if sort_order == "desc":
        base_query = base_query.order_by(desc(sort_column))
    else:
        base_query = base_query.order_by(asc(sort_column))

    # Apply pagination
    offset = (page_number - 1) * page_size
    paginated_query = base_query.offset(offset).limit(page_size)

    result = await session.execute(paginated_query)
    rows = result.all()

    # Fetch all selected templates per file from file_template_runs
    file_ids = [row[0].id for row in rows]
    template_map: Dict[int, Dict[str, Any]] = {}
    if file_ids:
        run_result = await session.execute(
            select(
                FileTemplateRun.file_id,
                FileTemplateRun.template_id,
                FileTemplateRun.template_name,
                FileTemplateRun.template_type_id,
                TemplateType.code.label("template_type_code"),
                FileTemplateRun.selection_order,
            )
            .join(TemplateType, FileTemplateRun.template_type_id == TemplateType.id)
            .where(FileTemplateRun.file_id.in_(file_ids))
            .order_by(FileTemplateRun.file_id, FileTemplateRun.selection_order)
        )
        for file_id, template_id, template_name, template_type_id, template_type_code, _selection_order in run_result.all():
            if file_id not in template_map:
                template_map[file_id] = {
                    "template_ids": [],
                    "template_names": [],
                    "template_type_ids": [],
                    "template_type_codes": [],
                }
            template_map[file_id]["template_ids"].append(template_id)
            template_map[file_id]["template_names"].append(template_name)
            template_map[file_id]["template_type_ids"].append(template_type_id)
            template_map[file_id]["template_type_codes"].append(template_type_code)

    file_statuses = [
        FileInfoResponse(
            id=row[0].id,
            user_id=row[0].user_id,
            uploaded_by_name=row[1],
            original_filename=row[0].original_filename,
            secure_filename=row[0].secure_filename,
            file_size=row[0].file_size,
            mime_type=row[0].mime_type,
            upload_status=row[0].upload_status.value,
            priority=Priority.from_int(row[0].priority),
            template_id=row[0].template_id,
            template_ids=(template_map.get(row[0].id, {}).get("template_ids") or [row[0].template_id]),
            template_names=(template_map.get(row[0].id, {}).get("template_names") or []),
            template_type_ids=(template_map.get(row[0].id, {}).get("template_type_ids") or []),
            template_type_codes=(template_map.get(row[0].id, {}).get("template_type_codes") or []),
            is_archived=row[0].is_archived,
            is_deleted=row[0].is_deleted,
            file_path=row[0].file_path,
            error_message=row[0].error_message,
            completed_at=row[0].completed_at,
            created_at=row[0].created_at,
            updated_at=row[0].updated_at
        )
        for row in rows
    ]

    logger.info(f"Found {total} total upload records, returning page {page_number} with {len(file_statuses)} records")

    return FileStatusListResponse(
        total=total,
        files=file_statuses
    )



@router.get("/dashboard", response_model=DashboardResponse)
async def get_dashboard_data(
    period: Optional[Literal["daily", "weekly", "monthly"]] = Query("weekly", description="Time period for upload activity chart"),
    user: User = Depends(get_current_db_user),
    session: AsyncSession = Depends(get_session)
):
    """
    Get dashboard data including file counts, recent files, and upload activity chart data.

    - **period**: Time period for chart data (daily, weekly, monthly)
      - daily: Last 24 hours grouped by hour
      - weekly: Last 7 days grouped by day
      - monthly: Last 30 days grouped by day
    """
    logger.info(f"Dashboard data request with period={period}")

    # Get file counts in a single query for efficiency
    file_counts_query = select(
        func.count(FileInfo.id).label("total_files"),
        func.sum(case((cast(FileInfo.upload_status, String).in_(COMPLETED_STATUSES), 1), else_=0)).label("completed_files"),
        func.sum(case((cast(FileInfo.upload_status, String).in_(IN_PROGRESS_STATUSES), 1), else_=0)).label("in_progress_files"),
        func.sum(case((cast(FileInfo.upload_status, String).in_(FAILED_STATUSES), 1), else_=0)).label("failed_files")
    )

    file_counts_query = _apply_user_filter(file_counts_query, user)

    result = await session.execute(file_counts_query)
    counts = result.one()
    total_files = counts.total_files or 0
    completed_files = counts.completed_files or 0
    in_progress_files = counts.in_progress_files or 0
    failed_files = counts.failed_files or 0

    file_counts = FileCountResponse(
        total_files=total_files,
        completed_files=completed_files,
        in_progress_files=in_progress_files,
        failed_files=failed_files
    )

    # Get recent files
    # Join FileInfo with User to get uploader information
    query = _apply_user_filter(
        select(
            FileInfo.original_filename,
            FileInfo.upload_status,
            FileInfo.file_size,
            func.concat(User.first_name, ' ', User.last_name).label('uploaded_by'),
            FileInfo.created_at.label('uploaded_at')
        ).join(
            User, FileInfo.user_id == User.id
        ).order_by(
            FileInfo.created_at.desc()
        ).limit(5),
        user
    )

    result = await session.execute(query)
    rows = result.all()

    recent_files = [
        RecentFileResponse(
            file_name=row.original_filename,
            status=row.upload_status.value,
            size=row.file_size,
            uploaded_by=row.uploaded_by,
            uploaded_at=row.uploaded_at
        )
        for row in rows
    ]

    # Get upload activity data based on period
    now = datetime.now(timezone.utc)
    upload_activity_data = []

    if period == "daily":
        # Last 24 hours, grouped by hour
        start_time = now - timedelta(hours=23)
        
        # Query to get counts grouped by hour (UTC timezone)
        # Status mapping explanation:
        # - inprogress: files still being processed (pending, processing DB status)
        # - completed: files finished processing/uploaded (completed, uploaded DB status)
        # - failed: files that failed processing (failed DB status)
        activity_query = _apply_user_filter(
            select(
                func.date_trunc('hour', func.timezone('UTC', FileInfo.created_at)).label('time_bucket'),
                func.count(FileInfo.id).label('total'),
                func.sum(
                    case((cast(FileInfo.upload_status, String).in_(IN_PROGRESS_STATUSES), 1), else_=0)
                ).label('inprogress'),
                func.sum(
                    case((cast(FileInfo.upload_status, String).in_(COMPLETED_STATUSES), 1), else_=0)
                ).label('completed'),
                func.sum(
                    case((cast(FileInfo.upload_status, String).in_(FAILED_STATUSES), 1), else_=0)
                ).label('failed')
            ).where(
                FileInfo.created_at >= start_time
            ),
            user
        )

        activity_query = activity_query.group_by(
            'time_bucket'
        ).order_by(
            'time_bucket'
        )
        
        result = await session.execute(activity_query)
        rows = result.all()
        
        # Create a dict for quick lookup
        data_dict = {row.time_bucket.replace(tzinfo=timezone.utc): row for row in rows}
        
        # Generate all 24 hours
        for i in range(24):
            hour_time = (start_time + timedelta(hours=i)).replace(minute=0, second=0, microsecond=0)
            row_data = data_dict.get(hour_time)
            
            upload_activity_data.append(UploadActivityDataPoint(
                label=hour_time.strftime("%H:00"),
                date=hour_time.isoformat(),
                total_files=int(row_data.total) if row_data else 0,
                inprogress=int(row_data.inprogress) if row_data else 0,
                completed=int(row_data.completed) if row_data else 0,
                failed=int(row_data.failed) if row_data else 0
            ))

    else:  # weekly or monthly
        # Configure parameters based on period
        if period == "weekly":
            num_days = 7
            day_names = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
            label_fn = lambda day_time: day_names[day_time.weekday()]
        else:  # monthly
            num_days = 30
            label_fn = lambda day_time: day_time.strftime("%b %d")
        
        # Calculate start date
        start_date = (now - timedelta(days=num_days-1)).replace(hour=0, minute=0, second=0, microsecond=0)
        
        # Query to get counts grouped by day (UTC timezone)
        # Status mapping explanation:
        # - inprogress: files still being processed (pending, processing DB status)
        # - completed: files finished processing/uploaded (completed, uploaded DB status)
        # - failed: files that failed processing (failed DB status)
        activity_query = _apply_user_filter(
            select(
                func.date_trunc('day', func.timezone('UTC', FileInfo.created_at)).label('time_bucket'),
                func.count(FileInfo.id).label('total'),
                func.sum(
                    case((cast(FileInfo.upload_status, String).in_(IN_PROGRESS_STATUSES), 1), else_=0)
                ).label('inprogress'),
                func.sum(
                    case((cast(FileInfo.upload_status, String).in_(COMPLETED_STATUSES), 1), else_=0)
                ).label('completed'),
                func.sum(
                    case((cast(FileInfo.upload_status, String).in_(FAILED_STATUSES), 1), else_=0)
                ).label('failed')
            ).where(
                FileInfo.created_at >= start_date
            ),
            user
        )

        activity_query = activity_query.group_by(
            'time_bucket'
        ).order_by(
            'time_bucket'
        )
        
        result = await session.execute(activity_query)
        rows = result.all()
        
        # Create a dict for quick lookup
        data_dict = {row.time_bucket.date(): row for row in rows}
        
        # Generate all days
        for i in range(num_days):
            day_time = start_date + timedelta(days=i)
            day_date = day_time.date()
            row_data = data_dict.get(day_date)
            
            upload_activity_data.append(UploadActivityDataPoint(
                label=label_fn(day_time),
                date=day_date.isoformat(),
                total_files=int(row_data.total) if row_data else 0,
                inprogress=int(row_data.inprogress) if row_data else 0,
                completed=int(row_data.completed) if row_data else 0,
                failed=int(row_data.failed) if row_data else 0
            ))

    upload_activity = UploadActivityResponse(
        period=period,
        data=upload_activity_data
    )

    logger.info(f"Dashboard data: file_counts={file_counts}, recent_files_count={len(recent_files)}, activity_data_points={len(upload_activity_data)}")

    return DashboardResponse(
        file_counts=file_counts,
        recent_files=recent_files,
        upload_activity=upload_activity
    )


@router.get("/files/{file_id}", response_class=FileResponse)
async def get_file_content(
    file_id: int,
    download: bool = Query(False, description="Set to true to force download (attachment), false to view in browser (inline)"),
    current_user: str = Depends(get_current_user),
    session: AsyncSession = Depends(get_session)
):
    """
    Get file content.

    - **View (Default)**: Returns file with 'inline' disposition (opens in browser if supported)
    - **Download**: Returns file with 'attachment' disposition (forces save dialog)
    """
    logger.info(f"File download request: ID {file_id}, user {current_user}, download={download}")

    # 1. Get file info
    file_info = await session.get(FileInfo, file_id)
    logger.info(f"File record lookup: ID {file_id}, found={file_info is not None}")
    if file_info:
        logger.info(f"File details: user_id={file_info.user_id}, is_deleted={file_info.is_deleted}, status={file_info.upload_status}")

    if not file_info or file_info.is_deleted:
        logger.warning(f"File not found or deleted: ID {file_id}")
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="File not found"
        )

    # 2. Check permissions (Owner or Superuser)
    user = await session.get(User, int(current_user))
    if not user:
         logger.error(f"User not found: ID {current_user}")
         raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="User not found")

    logger.info(f"Permission check: file_user_id={file_info.user_id}, current_user_id={user.id}, user_role={user.role}")
    if file_info.user_id != user.id and user.role != "superuser":
        logger.warning(f"Access denied: file {file_id} belongs to user {file_info.user_id}, accessed by user {user.id} (role: {user.role})")
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Not authorized to access this file"
        )

    # 3. Check physical file existence
    # Use robust path resolution relative to project root
    # app/routes/uploads.py -> app/routes -> app -> project_root
    base_path = Path(__file__).resolve().parent.parent.parent
    full_path = base_path / file_info.file_path
    file_exists = os.path.exists(full_path)

    logger.info(f"Physical file check: relative_path='{file_info.file_path}', exists={file_exists}")

    if not file_exists:
        logger.error(f"Physical file missing for ID {file_id}: {full_path}")
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="File content not found on server"
        )

    # 4. Determine disposition
    disposition = "attachment" if download else "inline"
    logger.info(f"Returning file: {file_info.original_filename}, disposition={disposition}")

    # 5. Return file
    return FileResponse(
        path=full_path,
        filename=file_info.original_filename,
        media_type=file_info.mime_type,
        content_disposition_type=disposition
    )

@router.get("/highlighted/{file_id}")
async def get_highlighted_pdf(
    file_id: int,
    current_user: User = Depends(get_current_db_user),
    session: AsyncSession = Depends(get_session)
):
    file_info = await session.get(FileInfo, file_id)
    if not file_info or file_info.is_deleted:
        raise HTTPException(status_code=404, detail="File not found")

    if file_info.user_id != current_user.id and current_user.role != "superuser":
        raise HTTPException(status_code=403, detail="Not authorized")

    if file_info.upload_status not in (UploadStatus.completed, UploadStatus.review_required):
        raise HTTPException(status_code=404, detail="Highlighted PDF not available")

    full_path = Path(file_info.file_path)

    if not full_path.exists():
        raise HTTPException(status_code=404, detail="Highlighted PDF missing")

    return FileResponse(
        path=full_path,
        filename=file_info.original_filename,
        media_type=file_info.mime_type or "application/pdf",
        content_disposition_type="inline",
        headers={
            "X-File-Id": str(file_id),
            "X-File-Name": file_info.original_filename,
            "X-File-Type": file_info.mime_type or "application/pdf"
        }
    )


@router.delete("/files/{file_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_file(
    file_id: int,
    background_tasks: BackgroundTasks,
    current_user: str = Depends(get_current_user),
    session: AsyncSession = Depends(get_session)
):
    """
    Soft delete a file.
    """
    # 1. Get file info
    file_info = await session.get(FileInfo, file_id)
    if not file_info or file_info.is_deleted:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="File not found"
        )

    # 2. Check permissions (Owner or Superuser)
    user = await session.get(User, int(current_user))
    if not user:
         raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="User not found")

    if file_info.user_id != user.id and user.role != "superuser":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Not authorized to delete this file"
        )

    # 3. Soft delete
    file_info.is_deleted = True
    file_info.updated_at = datetime.now(timezone.utc)
    
    # 4. Create Audit Log (Synchronous)
    try:
        # Get template name if available (handle deleted templates)
        template_name = None
        if file_info.template_id:
            template = await session.scalar(
                select(Template.template_name).where(
                    and_(
                        Template.template_id == file_info.template_id,
                        Template.is_deleted == False  # Only if template still exists
                    )
                )
            )
            template_name = template or "Template Deleted"

        await create_file_audit_log_async(
            user_id=user.id,
            file_id=file_id,
            action='DELETE',
            file_source=FileSource.UI,  # Assuming UI deletions for now
            template_name=template_name or "Unknown Template",  # Fallback for missing template
            trace_id=file_info.trace_id,  # Use file's trace_id
            status="deleted"  # Status indicating file was deleted
        )
        logger.info(f"Audit log created for file deletion: {file_id} (template: {template_name or 'unknown'})")
    except Exception as audit_error:
        logger.error(f"Failed to create audit log for file deletion {file_id}: {audit_error}")
        # Don't fail the deletion if audit logging fails
        logger.warning(f"File {file_id} deleted but audit logging failed")

    await session.commit()
    return None
        # Don't fail the deletion if audit logging fails
        # Don't fail the deletion if audit logging fails
