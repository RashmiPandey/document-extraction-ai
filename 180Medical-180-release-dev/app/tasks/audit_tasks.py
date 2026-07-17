import logging
import time
from datetime import datetime, timezone
from typing import Optional, Tuple, Any, Callable

from sqlalchemy.orm import Session
from sqlalchemy import select, func, desc
from app.core.celery import celery
from app.db.sync_session import SessionLocal
from app.db.models import FileAudit, FileSource, User, FileInfo
from app.db.models.audit import FileAuditStatus
from kombu.utils.functional import retry_over_time

logger = logging.getLogger(__name__)


def _retry_sync(
    func: Callable[[], None],
    operation_name: str,
    max_retries: int = 3,
    interval_start: float = 2.0,
    interval_step: float = 2.0,
    interval_max: float = 30.0
) -> None:
    """
    Execute a synchronous function with retry logic.
    
    Args:
        func: The function to execute (should not take arguments)
        operation_name: Name of the operation for logging
        max_retries: Maximum number of retry attempts
        interval_start: Initial delay between retries in seconds
        interval_step: Multiplier for delay between retries
        interval_max: Maximum delay between retries in seconds
    """
    def on_exception():
        logger.warning(
            f"{operation_name} failed. Retrying..."
        )
    
    try:
        retry_over_time(
            func,
            Exception,
            args=(),
            kwargs={},
            max_retries=max_retries,
            interval_start=interval_start,
            interval_step=interval_step,
            interval_max=interval_max,
            callback=on_exception
        )
        logger.info(f"{operation_name} succeeded")
    except Exception as e:
        logger.error(f"{operation_name} failed after {max_retries} retries: {e}")
        raise


# =====================================================
# HELPER FUNCTIONS (SYNCHRONOUS)
# =====================================================
def _get_common_audit_data_sync(
    session: Session,
    user_id: int,
    file_id: int
) -> Tuple[Optional[str], Optional[str], FileSource]:
    """
    Fetch common data needed for audit logging synchronously.
    """
    # Get user name and role from user_id
    user_query = select(
        func.concat(User.first_name, ' ', User.last_name),
        User.role
    ).where(User.id == user_id)
    result = session.execute(user_query)
    user_data = result.first()

    user_name = user_data[0] if user_data else None
    user_role = user_data[1].value if user_data and user_data[1] else None

    # Get file source from FileInfo table (primary source of truth)
    source_query = select(FileInfo.source).where(FileInfo.id == file_id)
    source_result = session.execute(source_query).scalar_one_or_none()

    if source_result:
        try:
            original_source = FileSource(source_result)
        except ValueError:
            logger.warning(f"Invalid source '{source_result}' found for file_id {file_id}. Defaulting to API.")
            original_source = FileSource.API
    else:
        # Fallback to audit log if for some reason FileInfo is not accessible
        original_source_query = select(FileAudit.file_source).where(
            FileAudit.file_id == file_id,
            FileAudit.action == 'UPLOAD'
        ).order_by(FileAudit.updated_at.asc()).limit(1)
        original_source_result = session.execute(original_source_query)
        original_source_data = original_source_result.first()
        original_source = original_source_data[0] if original_source_data else FileSource.API

    return user_name, user_role, original_source


def _get_cumulative_status_history_sync(
    session: Session,
    file_id: int,
    current_status: FileAuditStatus,
    event_time: datetime,
    error: Optional[str] = None
) -> dict:
    """
    Fetch the latest status history from the most recent audit record,
    update the previous entry's duration, and append the new status.
    Synchronous version for Celery workers.
    """
    prev_audit = (
        session.execute(
            select(FileAudit)
            .where(
                FileAudit.file_id == file_id,
                FileAudit.status.is_not(None)
            )
            .order_by(desc(FileAudit.created_at))
            .limit(1)
        )
        .scalar_one_or_none()
    )

    history = []
    if prev_audit and prev_audit.changes and isinstance(prev_audit.changes, dict):
        history = prev_audit.changes.get("status_history", [])
        
        if not history and prev_audit.status:
            history = [{
                "status": prev_audit.status.value,
                "started_at": prev_audit.created_at.isoformat() if prev_audit.created_at else None,
                "ended_at": None,
                "duration_seconds": None
            }]

    if history:
        last_entry = history[-1]
        if last_entry.get("ended_at") is None:
            last_entry["ended_at"] = event_time.isoformat()
            if last_entry.get("started_at"):
                start_time = datetime.fromisoformat(last_entry["started_at"])
                if start_time.tzinfo is None:
                    start_time = start_time.replace(tzinfo=timezone.utc)
                delta = event_time - start_time
                last_entry["duration_seconds"] = round(delta.total_seconds(), 3)

    history.append({
        "status": current_status.value,
        "started_at": event_time.isoformat(),
        "ended_at": None,
        "duration_seconds": None,
        "error": error
    })

    return {"status_history": history}


def create_status_update_audit_log_sync(
    user_id: int,
    file_id: int,
    action: str,
    template_name: str,
    new_status: str,
    error: str = None,
    event_time: datetime = None,
    trace_id: str = None,
    max_retries: int = 3
):
    """
    Create audit log entry for intermediate status updates synchronously.
    """
    def _create_log():
        db = SessionLocal()
        try:
            user_name, user_role, original_source = _get_common_audit_data_sync(
                db, user_id, file_id
            )

            evt_time = event_time or datetime.now(timezone.utc)
            status_enum = FileAuditStatus(new_status)

            # Build cumulative history
            history_data = _get_cumulative_status_history_sync(
                session=db,
                file_id=file_id,
                current_status=status_enum,
                event_time=evt_time,
                error=error
            )

            audit_log = FileAudit(
                user_id=user_id,
                user_name=user_name,
                user_role=user_role,
                file_id=file_id,
                action=action,
                file_source=original_source,
                template_name=template_name,
                changes=history_data,
                trace_id=trace_id,
                status=status_enum,
                created_at=evt_time,
            )
            db.add(audit_log)
            db.commit()
            logger.info(f"[AUDIT] Status update audit log created: {action} ({new_status}) for file {file_id}")
        finally:
            db.close()

    _retry_sync(_create_log, f"create status update audit log ({new_status})", max_retries)


def create_completion_audit_log_sync(
    user_id: int,
    file_id: int,
    action: str,
    template_name: str,
    old_status: str,
    new_status: str,
    completed_at: datetime,
    trace_id: str,
    max_retries: int = 3
):
    """
    Create audit log entry for file completion synchronously.
    """
    def _create_log():
        db = SessionLocal()
        try:
            # Fetch common data
            user_name, user_role, original_source = _get_common_audit_data_sync(
                db, user_id, file_id
            )

            event_time = completed_at or datetime.now(timezone.utc)
            try:
                status_enum = FileAuditStatus(new_status.lower()) if new_status else FileAuditStatus.completed
            except (ValueError, AttributeError):
                logger.warning(
                    f"[AUDIT] Unknown new_status '{new_status}' for file {file_id}; "
                    f"defaulting audit status to 'completed'"
                )
                status_enum = FileAuditStatus.completed

            # Build cumulative history
            history_data = _get_cumulative_status_history_sync(
                session=db,
                file_id=file_id,
                current_status=status_enum,
                event_time=event_time
            )

            # Create audit log
            audit_log = FileAudit(
                user_id=user_id,
                user_name=user_name,
                user_role=user_role,
                file_id=file_id,
                action=action,
                file_source=original_source,
                template_name=template_name,
                changes={
                    **history_data,
                    'status_change': {
                        'old_status': old_status,
                        'new_status': new_status
                    }
                },
                trace_id=trace_id,
                completion_timestamp=completed_at,
                status=status_enum,
                created_at=event_time,
            )
            db.add(audit_log)

            db.commit()
            logger.info(
                f"[AUDIT] Completion audit log created: {action} for file {file_id} "
                f"(source: {original_source.value})"
            )
        finally:
            db.close()

    _retry_sync(_create_log, "create completion audit log", max_retries)


def create_failure_audit_log_sync(
    user_id: int,
    file_id: int,
    template_name: str,
    old_status: str,
    failure_reason: str,
    failure_stage: str,
    trace_id: str,
    failed_at: datetime,
    new_status: str = "failed",
    max_retries: int = 3
):
    """
    Create audit log entry for file failure synchronously.
    """
    def _create_log():
        db = SessionLocal()
        try:
            # Fetch common data
            user_name, user_role, original_source = _get_common_audit_data_sync(
                db, user_id, file_id
            )

            event_time = failed_at or datetime.now(timezone.utc)
            status_enum = FileAuditStatus(new_status)

            # Build cumulative history
            history_data = _get_cumulative_status_history_sync(
                session=db,
                file_id=file_id,
                current_status=status_enum,
                event_time=event_time, error=failure_reason
            )

            # Create audit log
            audit_log = FileAudit(
                user_id=user_id,
                user_name=user_name,
                user_role=user_role,
                file_id=file_id,
                action='FAILED',
                file_source=original_source,
                template_name=template_name,
                changes={
                    **history_data,
                    'failure': {
                        'old_status': old_status,
                        'new_status': new_status,
                        'failure_reason': failure_reason,
                        'failure_stage': failure_stage
                    }
                },
                trace_id=trace_id,
                completion_timestamp=failed_at,
                status=status_enum,
                created_at=event_time,
            )
            db.add(audit_log)

            db.commit()
            logger.info(
                f"[AUDIT] Failure audit log created for file {file_id} "
                f"(source: {original_source.value})"
            )
        finally:
            db.close()

    _retry_sync(_create_log, "create failure audit log", max_retries)


# =====================================================
# CELERY TASK WRAPPERS (NOW FULLY SYNCHRONOUS)
# =====================================================
@celery.task(name="audit.create_completion_audit_log")
def create_completion_audit_log_task(
    user_id: int,
    file_id: int,
    action: str,
    template_name: str,
    old_status: str,
    new_status: str,
    completed_at: str,
    trace_id: str
):
    """
    Celery task wrapper for synchronous completion audit logging.
    Eliminates asyncio.run() to prevent loop conflicts.
    """
    # Parse completed_at back to datetime
    completed_at_dt = datetime.fromisoformat(completed_at) if completed_at else None

    # Call the synchronous version
    create_completion_audit_log_sync(
        user_id=user_id,
        file_id=file_id,
        action=action,
        template_name=template_name,
        old_status=old_status,
        new_status=new_status,
        completed_at=completed_at_dt,
        trace_id=trace_id
    )


@celery.task(name="audit.create_failure_audit_log")
def create_failure_audit_log_task(
    user_id: int,
    file_id: int,
    template_name: str,
    old_status: str,
    failure_reason: str,
    failure_stage: str,
    trace_id: str,
    failed_at: str,
    new_status: str = "failed"
):
    """
    Celery task wrapper for synchronous failure audit logging.
    Eliminates asyncio.run() to prevent loop conflicts.
    """
    # Parse failed_at back to datetime
    failed_at_dt = datetime.fromisoformat(failed_at) if failed_at else datetime.now(timezone.utc)

    # Call the synchronous version
    create_failure_audit_log_sync(
        user_id=user_id,
        file_id=file_id,
        template_name=template_name,
        old_status=old_status,
        failure_reason=failure_reason,
        failure_stage=failure_stage,
        trace_id=trace_id,
        failed_at=failed_at_dt,
        new_status=new_status
    )


@celery.task(name="audit.create_status_update_audit_log")
def create_status_update_audit_log_task(
    user_id: int,
    file_id: int,
    action: str,
    template_name: str,
    new_status: str,
    error: str = None,
    event_time: str = None,
    trace_id: str = None
):
    """
    Celery task wrapper for synchronous status update audit logging.
    """
    evt_time_dt = datetime.fromisoformat(event_time) if event_time else None

    create_status_update_audit_log_sync(
        user_id=user_id,
        file_id=file_id,
        action=action,
        template_name=template_name,
        new_status=new_status,
        error=error,
        event_time=evt_time_dt,
        trace_id=trace_id
    )
