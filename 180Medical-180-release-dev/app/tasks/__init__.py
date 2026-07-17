# Import celery app first to ensure tasks are registered
from app.core.celery import celery

# Import celery tasks for autodiscovery
from app.tasks.file_processing import (
    validate_file_task,
    process_document_task,
    process_uploaded_file
)

# Import highlighting task (Queue 3)
from app.tasks.highlight_task import generate_highlighted_pdf_task

# Import AIDA notification tasks
from app.tasks.aida_notification_task import (
    notify_aida_document_status_task,
    notify_aida_process_report_task
)

# Import Reconciliation task
from app.tasks.reconciliation_task import reconcile_transactions_task

# Import extraction retention cleanup task
from app.tasks.retention_tasks import cleanup_expired_extraction_data_task

__all__ = [
    'validate_file_task',
    'process_document_task',
    'process_uploaded_file',
    'generate_highlighted_pdf_task',
    'notify_aida_document_status_task',
    'notify_aida_process_report_task',
    'reconcile_transactions_task',
    'cleanup_expired_extraction_data_task',
]
