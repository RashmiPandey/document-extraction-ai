import asyncio
from celery.signals import worker_process_shutdown

@worker_process_shutdown.connect
def cleanup_event_loops(sender=None, **kwargs):
    """Clean up any remaining event loops before worker shutdown"""
    try:
        loop = asyncio.get_event_loop()
        if loop.is_running():
            loop.stop()
        loop.close()
    except Exception:
        pass