"""Celery task for purging expired extraction data."""

import logging
import os
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Sequence, Tuple

from sqlalchemy import and_, or_

from app.core.celery import celery as celery_app
from app.core.config import settings
from app.db.models import FileInfo
from app.db.sync_session import SessionLocal

logger = logging.getLogger(__name__)

RETENTION_CLEANUP_BATCH_SIZE = int(os.getenv("EXTRACTION_RETENTION_BATCH_SIZE", "500"))


def _get_retention_cutoff(
    retention_days: Optional[int] = None,
    now: Optional[datetime] = None,
) -> Optional[datetime]:
    if retention_days is None:
        return None
    reference_time = now or datetime.now(timezone.utc)
    if reference_time.tzinfo is None:
        reference_time = reference_time.replace(tzinfo=timezone.utc)
    return reference_time - timedelta(days=retention_days)


def _get_expired_file_ids(session, cutoff: datetime, batch_size: int) -> List[int]:
    query = (
        session.query(FileInfo.id)
        .filter(
            or_(
                and_(FileInfo.completed_at.is_not(None), FileInfo.completed_at <= cutoff),
                and_(FileInfo.completed_at.is_(None), FileInfo.created_at <= cutoff),
            )
        )
        .order_by(FileInfo.id.asc())
        .limit(batch_size)
    )
    return [row[0] for row in query.all()]


def _delete_file_batch(session, file_ids: Sequence[int]) -> int:
    if not file_ids:
        return 0

    deleted_count = (
        session.query(FileInfo)
        .filter(FileInfo.id.in_(list(file_ids)))
        .delete(synchronize_session=False)
    )
    session.commit()
    return deleted_count


def _purge_expired_files(session, cutoff: datetime, batch_size: int) -> Tuple[int, int]:
    deleted_files = 0
    batches_processed = 0

    while True:
        expired_file_ids = _get_expired_file_ids(session, cutoff, batch_size)
        if not expired_file_ids:
            break

        batch_deleted = _delete_file_batch(session, expired_file_ids)
        deleted_files += batch_deleted
        batches_processed += 1

        logger.info(
            "[RETENTION] Deleted %s file_info rows in batch %s (cutoff=%s)",
            batch_deleted,
            batches_processed,
            cutoff.isoformat(),
        )

    return deleted_files, batches_processed


@celery_app.task(
    name="app.tasks.retention_tasks.cleanup_expired_extraction_data_task",
    queue="process_queue",
)
def cleanup_expired_extraction_data_task(batch_size: int = RETENTION_CLEANUP_BATCH_SIZE) -> Dict[str, Any]:
    """
    Purge old extraction records by deleting expired file_info rows.

    Deleting file_info cascades to extraction-related children such as
    file_audit, ocr_results, batch_extractions, final_results, and the
    multi-template run tables.
    """
    retention_days = settings.extraction_retention_days
    if retention_days is None:
        logger.info("[RETENTION] EXTRACTION_RETENTION_DAYS is not set; cleanup skipped.")
        return {
            "status": "disabled",
            "retention_days": None,
            "deleted_files": 0,
            "batches_processed": 0,
        }

    if retention_days is not None and retention_days < 0:
        logger.warning(
            "[RETENTION] EXTRACTION_RETENTION_DAYS=%s is invalid; cleanup skipped.",
            retention_days,
        )
        return {
            "status": "invalid",
            "retention_days": retention_days,
            "deleted_files": 0,
            "batches_processed": 0,
        }

    cutoff = _get_retention_cutoff(retention_days=retention_days)
    if cutoff is None:
        return {
            "status": "disabled",
            "retention_days": retention_days,
            "deleted_files": 0,
            "batches_processed": 0,
        }

    session = SessionLocal()
    try:
        deleted_files, batches_processed = _purge_expired_files(session, cutoff, batch_size)
        logger.info(
            "[RETENTION] Cleanup finished: deleted_files=%s, batches_processed=%s, retention_days=%s, cutoff=%s",
            deleted_files,
            batches_processed,
            retention_days,
            cutoff.isoformat(),
        )
        return {
            "status": "completed",
            "retention_days": retention_days,
            "cutoff": cutoff.isoformat(),
            "deleted_files": deleted_files,
            "batches_processed": batches_processed,
        }
    except Exception:
        session.rollback()
        logger.exception("[RETENTION] Cleanup failed")
        raise
    finally:
        session.close()
