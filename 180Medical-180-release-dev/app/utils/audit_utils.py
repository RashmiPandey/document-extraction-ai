"""Audit utility functions"""
import logging
import uuid
import asyncio
from datetime import datetime, timezone
from typing import Optional, List
from sqlalchemy import select, func, desc
from app.db.session import AsyncSessionLocal
from app.db.models import User, FileAudit, FileSource
from app.db.models.audit import FileAuditStatus

logger = logging.getLogger(__name__)

def generate_trace_id() -> str:
    """Generate a unique trace ID for request tracking"""
    return f"trace-{uuid.uuid4().hex[:16]}"

async def _get_cumulative_status_history_async(
    session,
    file_id: int,
    current_status: FileAuditStatus,
    event_time: datetime,
    error: Optional[str] = None
) -> dict:
    """
    Fetch the latest status history from the most recent audit record,
    update the previous entry's duration, and append the new status.
    Returns a dict with 'status_history'.
    """
    # Find the latest audit record for this file that has a status
    prev_audit_query = select(FileAudit).where(
        FileAudit.file_id == file_id,
        FileAudit.status.is_not(None)
    ).order_by(desc(FileAudit.created_at)).limit(1)
    
    result = await session.execute(prev_audit_query)
    prev_audit = result.scalar_one_or_none()

    history = []
    if prev_audit and prev_audit.changes and isinstance(prev_audit.changes, dict):
        history = prev_audit.changes.get("status_history", [])
        
        # If the history is empty but we have a previous status, bootstrap it
        if not history and prev_audit.status:
            history = [{
                "status": prev_audit.status.value,
                "started_at": prev_audit.created_at.isoformat() if prev_audit.created_at else None,
                "ended_at": None,
                "duration_seconds": None
            }]

    # Update the last entry in history with ended_at and duration
    if history:
        last_entry = history[-1]
        if last_entry.get("ended_at") is None:
            last_entry["ended_at"] = event_time.isoformat()
            if last_entry.get("started_at"):
                start_time = datetime.fromisoformat(last_entry["started_at"])
                # Ensure start_time is timezone-aware if it's not
                if start_time.tzinfo is None:
                    start_time = start_time.replace(tzinfo=timezone.utc)
                delta = event_time - start_time
                last_entry["duration_seconds"] = round(delta.total_seconds(), 3)

    # Append the new status entry
    history.append({
        "status": current_status.value,
        "started_at": event_time.isoformat(),
        "ended_at": None,
        "duration_seconds": None,
        "error": error
    })

    return {"status_history": history}


async def create_file_audit_log_async(
    user_id: int,
    file_id: int,
    action: str,
    file_source: FileSource,
    template_name: str = None,
    template_names: List[str] = None,
    changes: dict = None,
    trace_id: str = None,
    completion_timestamp: datetime = None,
    status: str = None,
    error: str = None,
    max_retries: int = 3
):
    """
    Async function to create file audit logs in background.
    Creates its own database session to avoid transaction conflicts.
    Includes retry logic for robustness.
    Maintains a cumulative status history in the 'changes' JSON column.
    """
    # Convert status string to enum if provided
    status_enum = FileAuditStatus(status) if status else None

    last_exception = None

    for attempt in range(max_retries):
        try:
            # Create new session for background task
            async with AsyncSessionLocal() as bg_session:
                # Get user name and role from user_id
                user_query = select(
                    func.concat(User.first_name, ' ', User.last_name),
                    User.role
                ).where(User.id == user_id)
                result = await bg_session.execute(user_query)
                user_data = result.first()

                user_name = user_data[0] if user_data else None
                user_role = user_data[1].value if user_data and user_data[1] else None

                # Generate trace_id if not provided
                if not trace_id:
                    trace_id = generate_trace_id()

                event_time = completion_timestamp or datetime.now(timezone.utc)

                # Initialize changes if None
                if changes is None:
                    changes = {}

                # Persist multi-template names inside the JSON changes column
                if template_names:
                    changes["template_names"] = template_names
                elif template_name and "template_names" not in changes:
                    # Backward-compat: single name → wrap in list so readers are uniform
                    changes["template_names"] = [template_name]

                # If this is a status event, build cumulative history
                if status_enum is not None:
                    history_data = await _get_cumulative_status_history_async(
                        session=bg_session,
                        file_id=file_id,
                        current_status=status_enum,
                        event_time=event_time,
                        error=error
                    )
                    # Merge history into changes
                    changes.update(history_data)

                audit_log = FileAudit(
                    user_id=user_id,
                    user_name=user_name,
                    user_role=user_role,
                    file_id=file_id,
                    action=action,
                    file_source=file_source,
                    template_name=template_name,
                    changes=changes,
                    trace_id=trace_id,
                    completion_timestamp=completion_timestamp,
                    status=status_enum,
                    created_at=event_time,
                )
                bg_session.add(audit_log)
                
                await bg_session.commit()
                logger.info(f"Background file audit log created: {action} for file {file_id} (trace: {trace_id})")
                return  # Success, exit function

        except Exception as e:
            last_exception = e
            logger.warning(f"Failed to create background file audit log (attempt {attempt + 1}/{max_retries}): {e}")
            if attempt < max_retries - 1:
                await asyncio.sleep(0.5 * (2 ** attempt))  # Exponential backoff

    # All retries failed
    logger.error(f"Failed to create background file audit log after {max_retries} attempts: {last_exception}")


async def create_file_audit_logs_batch_async(audit_logs_data: list, max_retries: int = 3):
    """
    Create multiple file audit logs in a single database transaction.
    Much more efficient than individual calls for bulk operations.

    Args:
        audit_logs_data: List of dicts containing audit log data
        max_retries: Number of retry attempts

    Each dict should contain:
    - user_id: int
    - file_id: int
    - action: str
    - file_source: FileSource
    - template_name: str (optional) — primary template name
    - template_names: List[str] (optional) — all selected template names
    - changes: dict (optional)
    - trace_id: str (optional)
    - completion_timestamp: datetime (optional)
    - status: str (optional)
    """
    if not audit_logs_data:
        return

    last_exception = None

    for attempt in range(max_retries):
        try:
            # Create new session for background task
            async with AsyncSessionLocal() as bg_session:
                # Get user names in batch for efficiency
                user_ids = list(set(data["user_id"] for data in audit_logs_data))
                user_query = select(User.id, func.concat(User.first_name, ' ', User.last_name), User.role).where(
                    User.id.in_(user_ids)
                )
                user_result = await bg_session.execute(user_query)
                user_map = {row[0]: (row[1], row[2]) for row in user_result.all()}

                # Create audit log objects
                audit_logs = []
                for data in audit_logs_data:
                    user_name, user_role = user_map.get(data["user_id"], (None, None))

                    # Build changes dict — merge template_names + any caller-supplied changes
                    changes = dict(data.get("changes") or {})
                    t_names = data.get("template_names")
                    t_name  = data.get("template_name")
                    if t_names:
                        changes["template_names"] = t_names
                    elif t_name and "template_names" not in changes:
                        changes["template_names"] = [t_name]

                    audit_log = FileAudit(
                        user_id=data["user_id"],
                        user_name=user_name,
                        user_role=user_role.value if user_role else None,
                        file_id=data["file_id"],
                        action=data["action"],
                        file_source=data["file_source"],
                        template_name=t_name,
                        changes=changes or None,
                        trace_id=data.get("trace_id"),
                        completion_timestamp=data.get("completion_timestamp"),
                        status=FileAuditStatus(data["status"]) if data.get("status") else None
                    )
                    audit_logs.append(audit_log)

                # Bulk insert all audit logs
                bg_session.add_all(audit_logs)
                await bg_session.commit()

                logger.info(f"Background file audit logs created: {len(audit_logs)} logs in batch")
                return  # Success, exit function

        except Exception as e:
            last_exception = e
            logger.warning(f"Failed to create background file audit logs batch (attempt {attempt + 1}/{max_retries}): {e}")
            if attempt < max_retries - 1:
                await asyncio.sleep(0.5 * (2 ** attempt))  # Exponential backoff

    # All retries failed
    logger.error(f"Failed to create background file audit logs batch after {max_retries} attempts: {last_exception}")
