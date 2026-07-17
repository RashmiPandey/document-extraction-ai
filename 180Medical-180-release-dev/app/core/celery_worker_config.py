
# ============================================================================
# OBSERVABILITY INTEGRATION FOR WORKERS
# ============================================================================
from celery.signals import worker_process_init, worker_shutdown
from app.services.observability import observability
import logging

logger = logging.getLogger(__name__)

@worker_process_init.connect
def init_worker_observability(sender=None, **kwargs):
    """
    Initialize observability client in worker process after fork.
    This ensures traces are sent from workers.
    """
    try:
        logger.info("[OBSERVABILITY] Initializing Langfuse client in worker process...")
        observability.reinitialize_client()
        logger.info("[OBSERVABILITY] Langfuse client initialized in worker")
    except Exception as e:
        logger.error(f"[OBSERVABILITY] Failed to initialize Langfuse in worker: {e}")

@worker_shutdown.connect
def shutdown_worker_observability(sender=None, **kwargs):
    """
    Ensure all traces are flushed before worker shutdown.
    """
    try:
        if observability.client:
            logger.info("[OBSERVABILITY] Flushing traces on worker shutdown...")
            observability.client.flush()
            logger.info("[OBSERVABILITY] Traces flushed")
    except Exception as e:
        logger.error(f"[OBSERVABILITY] Failed to flush traces on shutdown: {e}")
