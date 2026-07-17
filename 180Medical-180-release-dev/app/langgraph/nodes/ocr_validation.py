import logging

from app.db.sync_session import SessionLocal
from app.db.models import FileInfo, UploadStatus
from app.services.ocr_validation import validate_ocr, ValidationError
from app.langgraph.state import OCRState

logger = logging.getLogger(__name__)

def ocr_validation_node(state: OCRState) -> OCRState:
    db = SessionLocal()
    try:
        file = db.get(FileInfo, int(state["file_id"]))
        if not file:
            logger.error(f"[OCR_VALIDATION] File {state['file_id']} not found in database")
            state["ocr_valid"] = False
            state["error"] = "File not found"
            return state

        if file.upload_status not in (
            UploadStatus.pending,
            UploadStatus.processing,
        ):
            logger.info(f"[OCR_VALIDATION] File {file.id} ({file.original_filename}) already processed (status: {file.upload_status}), skipping validation")
            state["ocr_valid"] = True
            state["error"] = None
            return state

        logger.info(f"[OCR_VALIDATION] Starting OCR validation for file {file.id} ({file.original_filename})")

        validate_ocr(file)

        logger.info(f"[OCR_VALIDATION] OCR validation completed successfully for file {file.id} ({file.original_filename})")
        state["ocr_valid"] = True
        state["error"] = None
        return state

    except ValidationError as e:
        logger.error(f"[OCR_VALIDATION] OCR validation failed for file {file.id if 'file' in locals() and file else state['file_id']}: {str(e)}")
        state["ocr_valid"] = False
        state["error"] = str(e)
        return state

    finally:
        db.close()
