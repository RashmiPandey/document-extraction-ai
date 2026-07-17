from dotenv import load_dotenv
from pathlib import Path
from celery.schedules import crontab

BASE_DIR = Path(__file__).resolve().parents[2]  # adjust if needed
load_dotenv(BASE_DIR / ".env") 
import os
import logging
from celery import Celery
from app.core.config import settings

celery = Celery(
    "180medical",
    broker=settings.celery_broker_url,
    backend=settings.celery_result_backend,
)

logger = logging.getLogger(__name__)

if settings.extraction_retention_days is not None:
    retention_cleanup_schedule = crontab(minute=0, hour=2)
else:
    retention_cleanup_schedule = None

celery.conf.update(
    task_serializer="json",
    accept_content=["json"],
    result_serializer="json",
    timezone="UTC",
    enable_utc=True,
    task_track_started=True,

    beat_schedule=(
        {
            "cleanup-expired-extraction-data": {
                "task": "app.tasks.retention_tasks.cleanup_expired_extraction_data_task",
                "schedule": retention_cleanup_schedule,
                "options": {"queue": "process_queue"},
            }
        }
        if retention_cleanup_schedule is not None
        else {}
    ),

    task_acks_late=True,
    task_reject_on_worker_lost=True,
    worker_prefetch_multiplier=settings.celery_worker_prefetch_multiplier,

    task_soft_time_limit=settings.celery_task_soft_time_limit,
    task_time_limit=settings.celery_task_time_limit,

    broker_heartbeat=settings.celery_broker_heartbeat,
    broker_connection_timeout=settings.celery_broker_connection_timeout,

    # # Windows compatibility - use solo pool to avoid multiprocessing issues
    # worker_pool='solo',

    # Priority-based queue configuration
    # All tasks of the same type go to the same queue with priority set dynamically
    task_routes = {
        "file.validate_file_task": {"queue": "upload_queue"},
        
        "file.process_document_task": {"queue": "process_queue"},
        
        # Queue 3: PDF highlighting (current and legacy task names)
        "generate_highlighted_pdf": {"queue": "highlight_queue"},
        "file.generate_highlights": {"queue": "highlight_queue"},
        
        # Audit tasks
        "audit.create_status_update_audit_log": {"queue": "process_queue"},
        "audit.create_completion_audit_log": {"queue": "process_queue"},
        "audit.create_failure_audit_log": {"queue": "process_queue"},

        # Retention cleanup
        "app.tasks.retention_tasks.cleanup_expired_extraction_data_task": {"queue": "process_queue"},

        # AIDA tasks
        "notify_aida_document_status": {"queue": "process_queue"},
        "notify_aida_process_report": {"queue": "process_queue"},
    },

    # Define queue priorities - workers will consume from queues in this order
    task_queue_max_priority=10,
    
    # Enable priority support within each queue
    broker_transport_options={
        'priority_steps': list(range(11)),  # 0-10 priority range
        'sep': ':',
        'queue_order_strategy': 'priority',
    },

)

celery.autodiscover_tasks(["app.tasks"])


# ============================================================================
# WORKER PROCESS INITIALIZATION
# ============================================================================
# Import worker configuration to register signals
try:
    import app.core.celery_worker_config
except ImportError as e:
    logger.warning(f"Warning: Failed to load Celery worker configuration: {e}")

# Import event loop cleanup
try:
    import app.core.celery_event_loop
except ImportError as e:
    logger.warning(f"Warning: Failed to load Celery event loop cleanup: {e}")
