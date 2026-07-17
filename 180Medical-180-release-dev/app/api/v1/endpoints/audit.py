"""Audit endpoints"""
from fastapi import APIRouter, Depends, HTTPException, status as http_status, Query
from sqlalchemy import select, func, and_, case, cast, String
from sqlalchemy.ext.asyncio import AsyncSession
from typing import Optional

from app.api.deps import get_session, require_superuser, get_current_db_user
from app.core.logging import get_logger
from app.core.security import get_current_user
from app.db.models import TemplateAudit, FileAudit, User, Template, FileInfo, UserRole, FileTemplateRun
from app.db.models.file import Priority
from app.db.models.audit import FileAuditStatus, FileSource
from app.db.models.transaction import Transaction, TransactionBlock
from app.schemas import TemplateAuditListResponse, FileAuditListResponse
from app.services.observability import trace_endpoint

logger = get_logger(__name__)

router = APIRouter(prefix="/audit", tags=["Audit"])


def _parse_file_source(value: str) -> FileSource:
    """Parse file_source from either enum name (e.g. BATCH_JOB_FTP) or value (BatchJob/FTP)."""
    if not value:
        raise ValueError("file_source is empty")
    normalized = value.strip()
    try:
        return FileSource[normalized.upper()]
    except KeyError:
        return FileSource(normalized)


@router.get("/templates", response_model=TemplateAuditListResponse)
@trace_endpoint("get_template_audits")
async def get_template_audits(
    page: int = Query(..., ge=1, le=10000, description="Page number (required)"),
    size: int = Query(..., ge=1, le=100, description="Page size (required)"),
    user_id: Optional[int] = Query(None, description="Filter by specific user ID"),
    keyword: Optional[str] = Query(None, description="Search keyword for template name (partial match, case-insensitive)"),
    template_status: Optional[str] = Query(None, alias="status", description="Filter by template status (active, inactive)"),
    sort_by: Optional[str] = Query("created_at", description="Sort by column (created_at, template_name, user_name, template_status)"),
    sort_order: Optional[str] = Query("desc", description="Sort order (asc or desc)"),
    current_user: User = Depends(require_superuser),
    session: AsyncSession = Depends(get_session)
):
    """
    Get all template audit history with keyword search (Authenticated users)

    **Search Parameters:**
    - **keyword**: Partial match search in template names (case-insensitive)
    - **status**: Filter by template status (active, inactive)

    Returns paginated list of template audit entries matching the search criteria
    """
    logger.info(f"User {current_user.id} accessing template audit logs (page {page}, size {size})")

    try:
        if sort_order.lower() not in ("asc", "desc"):
            raise HTTPException(
                status_code=http_status.HTTP_400_BAD_REQUEST,
                detail="Invalid sort_order value. Must be 'asc' or 'desc'"
            )

        # Build filter conditions for TemplateAudit table
        audit_filters = []
        if current_user.role != UserRole.superuser:
            audit_filters.append(TemplateAudit.user_id == current_user.id)
        elif user_id is not None:
            audit_filters.append(TemplateAudit.user_id == user_id)
        
        if template_status:
            status_lower = template_status.lower()
            if status_lower not in ("active", "inactive"):
                raise HTTPException(
                    status_code=http_status.HTTP_400_BAD_REQUEST,
                    detail="Invalid status value. Must be one of: ['active', 'inactive']"
                )
            is_active = status_lower == "active"
            audit_filters.append(TemplateAudit.template_status == is_active)

        # Build filter conditions for Template table (for keyword search)
        template_filters = []
        if keyword:
            template_filters.append(Template.template_name.ilike(f"%{keyword}%"))

        # Combine filters
        all_filters = audit_filters + template_filters

        # Count total records
        count_query = select(func.count(TemplateAudit.id))
        if template_filters:  # Join if filtering by template fields
            count_query = count_query.join(Template, TemplateAudit.template_id == Template.template_id)
        if sort_by == "user_name":  # If sorting by user_name, join with User table
            count_query = count_query.join(User, TemplateAudit.user_id == User.id)
        if all_filters:
            count_query = count_query.where(and_(*all_filters))
        total = await session.scalar(count_query)

        # Apply sorting
        valid_sort_columns = {
            "created_at": TemplateAudit.created_at,
            "template_name": Template.template_name,
            "user_name": func.concat(User.first_name, ' ', User.last_name),
            "template_status": TemplateAudit.template_status
        }

        if sort_by not in valid_sort_columns:
            raise HTTPException(
                status_code=http_status.HTTP_400_BAD_REQUEST,
                detail=f"Invalid sort_by value. Must be one of: {list(valid_sort_columns.keys())}"
            )

        sort_column = valid_sort_columns[sort_by]
        if sort_order.lower() == "desc":
            sort_clause = sort_column.desc()
        else:
            sort_clause = sort_column.asc()

        # Fetch paginated results with template and user joins (for sorting)
        offset = (page - 1) * size
        query = select(
            TemplateAudit,
            func.coalesce(Template.template_name, 'Template Deleted').label('template_name'),
            func.concat(User.first_name, ' ', User.last_name).label('user_name')
        ).outerjoin(
            Template, TemplateAudit.template_id == Template.template_id
        ).outerjoin(
            User, TemplateAudit.user_id == User.id
        )
        if all_filters:
            query = query.where(and_(*all_filters))
        query = query.order_by(sort_clause).offset(offset).limit(size)
        result = await session.execute(query)
        rows = result.all()

        # Transform to include template name in audit records
        audits = []
        for audit, template_name, user_name in rows:
            # Add template_name to the audit object for display
            audit.template_name = template_name
            audit.user_name = user_name
            audits.append(audit)

        logger.info(f"User {current_user.id} retrieved {len(audits)} template audit entries (total: {total})")
        return TemplateAuditListResponse(total=total or 0, audits=audits or [])

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to fetch template audits for user {current_user.id}: {str(e)}")
        raise HTTPException(
            status_code=http_status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to retrieve audit logs"
        )


@router.get("/files", response_model=FileAuditListResponse)
@trace_endpoint("get_file_audits")
async def get_file_audits(
    page: int = Query(..., ge=1, le=10000, description="Page number (required)"),
    size: int = Query(..., ge=1, le=100, description="Page size (required)"),
    user_id: Optional[int] = Query(None, description="Filter by specific user ID"),
    keyword: Optional[str] = Query(None, description="Search keyword for file name (partial match, case-insensitive)"),
    file_source: Optional[str] = Query(None, description="Filter by file source (UI, API, BATCH_JOB_FTP)"),
    status: Optional[str] = Query(None, description="Filter by file status (pending, completed, failed, etc.)"),
    sort_by: Optional[str] = Query("updated_at", description="Sort by column (updated_at, file_source, completion_timestamp, user_name, file_name, status)"),
    sort_order: Optional[str] = Query("desc", description="Sort order (asc or desc)"),
    current_user: User = Depends(get_current_db_user),
    session: AsyncSession = Depends(get_session)
):
    """
    Get all file audit history with keyword search (Authenticated users).

    Returns **one record per file** — the latest status is shown as the primary status,
    and the full status transition history (with processing times) is included in
    `status_history`.

    **Search Parameters:**
    - **keyword**: Partial match search in file names (case-insensitive)
    - **file_source**: Filter by file source (UI, API, BATCH_JOB_FTP)
    - **status**: Filter by file status (pending, completed, failed, etc.)
    """
    logger.info(f"User {current_user.id} accessing file audit logs (page {page}, size {size}, status={status})")

    try:
        if sort_order.lower() not in ("asc", "desc"):
            raise HTTPException(
                status_code=http_status.HTTP_400_BAD_REQUEST,
                detail="Invalid sort_order value. Must be 'asc' or 'desc'"
            )

        # Latest audit subquery (crucial for filtering by CURRENT status)
        # ------------------------------------------------------------------
        latest_audit_id_sq = (
            select(
                FileAudit.file_id,
                func.max(FileAudit.id).label("latest_id")
            )
            .group_by(FileAudit.file_id)
            .subquery()
        )

        # ------------------------------------------------------------------
        # Build filters
        # ------------------------------------------------------------------
        audit_filters = []
        if current_user.role != UserRole.superuser:
            audit_filters.append(FileAudit.user_id == current_user.id)
        elif user_id is not None:
            audit_filters.append(FileAudit.user_id == user_id)

        if file_source:
            try:
                file_source_enum = _parse_file_source(file_source)
                audit_filters.append(FileAudit.file_source == file_source_enum)
            except (ValueError, KeyError):
                raise HTTPException(
                    status_code=http_status.HTTP_400_BAD_REQUEST,
                    detail=(
                        "Invalid file_source value. Must be one of: "
                        + ", ".join([s.name for s in FileSource])
                        + " or "
                        + ", ".join([s.value for s in FileSource])
                    )
                )

        if status:
            try:
                audit_status_enum = FileAuditStatus(status.lower())
                audit_filters.append(cast(FileAudit.status, String) == audit_status_enum.value)
            except ValueError:
                raise HTTPException(
                    status_code=http_status.HTTP_400_BAD_REQUEST,
                    detail=f"Invalid status value. Must be one of: {', '.join([s.value for s in FileAuditStatus])}"
                )

        file_filters = []
        if keyword:
            file_filters.append(FileInfo.original_filename.ilike(f"%{keyword}%"))

        all_filters = audit_filters + file_filters

        # ------------------------------------------------------------------
        # Count distinct files (not raw audit rows)
        # ------------------------------------------------------------------
        # We join with the latest_audit_id_sq to ensure filters apply to the LATEST state
        distinct_file_ids_query = (
            select(FileAudit.file_id)
            .distinct()
            .join(latest_audit_id_sq, and_(
                FileAudit.file_id == latest_audit_id_sq.c.file_id,
                FileAudit.id == latest_audit_id_sq.c.latest_id
            ))
        )
        if file_filters:
            distinct_file_ids_query = distinct_file_ids_query.join(FileInfo, FileAudit.file_id == FileInfo.id)
        if all_filters:
            distinct_file_ids_query = distinct_file_ids_query.where(and_(*all_filters))

        total_result = await session.execute(
            select(func.count()).select_from(distinct_file_ids_query.subquery())
        )
        total = total_result.scalar() or 0

        # ------------------------------------------------------------------
        # Fetch ALL audit rows for the filtered files (no pagination yet —
        # we group in Python, then paginate on the grouped result)
        # ------------------------------------------------------------------
        # Determine which file_ids belong to the requested page by using a
        # sub-select that groups and sorts by the latest event per file.
        status_order = {member.value: i for i, member in enumerate(FileAuditStatus, 1)}
        status_sort_case = case(status_order, value=cast(FileAudit.status, String))

        # Sub-query: pick the latest audit record per file_id for ordering and display
        latest_per_file_sq = (
            select(
                FileAudit.file_id,
                func.max(FileAudit.created_at).label("latest_created_at"),
                func.max(FileAudit.id).label("latest_audit_id"),
            )
            .group_by(FileAudit.file_id)
            .subquery()
        )

        # Valid sort columns for the outer page-ordering query
        valid_sort_columns = {
            "updated_at": latest_per_file_sq.c.latest_created_at,
            "file_source": FileAudit.file_source,
            "completion_timestamp": FileAudit.completion_timestamp,
            "user_name": func.concat(User.first_name, ' ', User.last_name),
            "file_name": FileInfo.original_filename,
            "status": status_sort_case,
        }

        if sort_by not in valid_sort_columns:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Invalid sort_by value. Must be one of: {list(valid_sort_columns.keys())}"
            )

        sort_col = valid_sort_columns[sort_by]
        sort_clause = sort_col.desc() if sort_order.lower() == "desc" else sort_col.asc()

        # Paginate on distinct file_ids that pass the filter, ordered by latest event or other column
        offset = (page - 1) * size
        paged_file_ids_query = (
            select(latest_per_file_sq.c.file_id)
            .where(latest_per_file_sq.c.file_id.in_(distinct_file_ids_query))
            .join(FileAudit, FileAudit.id == latest_per_file_sq.c.latest_audit_id)
            .outerjoin(FileInfo, FileAudit.file_id == FileInfo.id)
            .outerjoin(User, FileAudit.user_id == User.id)
            .order_by(sort_clause)
            .offset(offset)
            .limit(size)
        )

        paged_result = await session.execute(paged_file_ids_query)
        paged_file_ids = [row[0] for row in paged_result.all()]

        if not paged_file_ids:
            return FileAuditListResponse(total=total, audits=[])

        # ------------------------------------------------------------------
        # Fetch all audit rows for the paged file_ids (all events per file)
        # ------------------------------------------------------------------
        rows_query = select(
            FileAudit,
            func.coalesce(FileInfo.original_filename, "File Deleted").label("file_name"),
            FileInfo.upload_status.label("file_status"),
            func.concat(User.first_name, " ", User.last_name).label("user_name"),
            User.role.label("user_role"),
            FileInfo.document_id.label("document_id"),
            FileInfo.ordinal.label("fileordinal"),
            FileInfo.priority.label("priority"),
            TransactionBlock.block_number.label("block_number"),
            Transaction.transaction_id.label("transaction_id"),
        ).outerjoin(
            FileInfo, FileAudit.file_id == FileInfo.id
        ).outerjoin(
            User, FileAudit.user_id == User.id
        ).outerjoin(
            TransactionBlock, FileInfo.block_id == TransactionBlock.id
        ).outerjoin(
            Transaction, TransactionBlock.transaction_fk == Transaction.id
        ).where(
            FileAudit.file_id.in_(paged_file_ids)
        ).order_by(
            FileAudit.file_id,
            FileAudit.created_at.asc()   # chronological within each file
        )

        result = await session.execute(rows_query)
        rows = result.all()

        # Group rows by file_id and pick the LATEST audit record per file
        # ------------------------------------------------------------------
        from collections import defaultdict
        
        groups: dict = defaultdict(list)
        for row in rows:
            groups[row[0].file_id].append(row)

        # ------------------------------------------------------------------
        # Batch-fetch all template names from FileTemplateRun for the paged
        # file_ids.  This is used as a fallback for legacy audit records that
        # were created before template_names was stored in changes JSON.
        # ------------------------------------------------------------------
        ftr_result = await session.execute(
            select(
                FileTemplateRun.file_id,
                FileTemplateRun.template_id,
                FileTemplateRun.template_name,
                FileTemplateRun.selection_order,
                FileTemplateRun.is_primary,
                FileTemplateRun.status,
                FileTemplateRun.error_stage,
                FileTemplateRun.error_message,
                FileTemplateRun.created_at,
                FileTemplateRun.updated_at,
            )
            .where(FileTemplateRun.file_id.in_(paged_file_ids))
            .order_by(FileTemplateRun.file_id, FileTemplateRun.selection_order)
        )
        ftr_template_audits: dict = defaultdict(list)
        for (
            ftr_file_id,
            ftr_template_id,
            ftr_template_name,
            ftr_selection_order,
            ftr_is_primary,
            ftr_status,
            ftr_error_stage,
            ftr_error_message,
            ftr_created_at,
            ftr_updated_at,
        ) in ftr_result.all():
            ftr_template_audits[ftr_file_id].append(
                {
                    "template_id": ftr_template_id,
                    "template_name": ftr_template_name or "",
                    "selection_order": ftr_selection_order or 0,
                    "is_primary": bool(ftr_is_primary),
                    "status": (ftr_status or "pending"),
                    "error_stage": ftr_error_stage,
                    "error_message": ftr_error_message,
                    "created_at": ftr_created_at,
                    "updated_at": ftr_updated_at,
                }
            )

        # Relational fallback for legacy rows with no FileTemplateRun.
        # Keep `templates` as the only canonical response field.
        fi_template_result = await session.execute(
            select(
                FileInfo.id,
                FileInfo.template_id,
                Template.template_name,
            )
            .outerjoin(Template, FileInfo.template_id == Template.template_id)
            .where(FileInfo.id.in_(paged_file_ids))
        )
        fileinfo_template_map = {
            file_id_row: {
                "template_id": template_id_row or 0,
                "template_name": template_name_row or "Template Deleted",
            }
            for file_id_row, template_id_row, template_name_row in fi_template_result.all()
        }

        audits = []
        # Preserve paged order
        for file_id in paged_file_ids:
            file_rows = groups.get(file_id, [])
            if not file_rows:
                continue

            # The subquery above found the *latest ID* for each file_id. We sort the rows
            # by ID so that row[-1] is actually the row with the max ID (the true latest audit row
            # that passed the filter conditions).
            file_rows.sort(key=lambda r: r[0].id)
            
            # last_audit carries individual audit fields
            last_audit_id_row = file_rows[-1]
            last_audit, file_name, file_status, user_name, user_role, document_id, fileordinal, priority, block_number, transaction_id = last_audit_id_row

            # Determine latest status (from audit row if available, else from file_info)
            latest_status = last_audit.status or (FileAuditStatus(file_status.value) if file_status else None)

            # We use the schema's from_orm which will extract history from 'changes'
            # We need to pass the extra metadata to the schema constructor or set it on the object
            
            # Set virtual attributes for the schema to pick up
            last_audit.file_name = file_name
            last_audit.user_name = user_name
            last_audit.user_role = user_role
            last_audit.status = latest_status
            last_audit.document_id = document_id
            last_audit.fileordinal = fileordinal
            last_audit.block_number = block_number
            last_audit.transaction_id = transaction_id
            last_audit.priority = Priority.from_int(priority) if priority is not None else "medium"

            template_audit_rows = ftr_template_audits.get(file_id, [])
            if not template_audit_rows:
                fi_template = fileinfo_template_map.get(file_id)
                if fi_template:
                    template_audit_rows = [
                        {
                            "template_id": fi_template["template_id"],
                            "template_name": fi_template["template_name"],
                            "selection_order": 1,
                            "is_primary": True,
                            "status": (latest_status.value if latest_status else "unknown"),
                            "error_stage": None,
                            "error_message": None,
                            "created_at": None,
                            "updated_at": None,
                        }
                    ]
            last_audit.templates = template_audit_rows

            audits.append(last_audit)

        logger.info(f"User {current_user.id} retrieved {len(audits)} file audit entries (total unique files: {total})")
        return FileAuditListResponse(total=total or 0, audits=audits or [])

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to fetch file audits for user {current_user.id}: {str(e)}")
        raise HTTPException(
            status_code=500,
            detail="Failed to retrieve audit logs"
        )
