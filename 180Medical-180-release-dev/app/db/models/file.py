"""File info model"""
from sqlalchemy import Column, Integer, String, DateTime, ForeignKey, Boolean, BigInteger, Float, Enum as SQLEnum
from sqlalchemy.orm import relationship
from sqlalchemy.sql import func
import enum

from app.db.session import Base


class UploadStatus(str, enum.Enum):
    """File upload status enum"""
    pending = "pending"
    queued = "queued"
    uploaded = "uploaded"
    processing = "processing"
    analyzing = "analyzing"
    processed = "processed"
    completed = "completed"
    failed = "failed"
    ocr_failed = "ocr_failed"   # OCR quality gate: poor scan quality
    highlight_failed = "highlight_failed"  # Extraction succeeded, highlighted PDF generation failed
    review_required = "review_required"  # Signature detection: signed outside designated field



class Priority(str, enum.Enum):
    """File priority enum"""
    low = "low"
    medium = "medium"
    high = "high"

    def as_int(self) -> int:
        """Map priority string to integer for DB storage"""
        return {"high": 0, "medium": 1, "low": 2}.get(self.value, 1)

    @classmethod
    def from_int(cls, val: int) -> str:
        """Map integer from DB to priority string"""
        return {0: "high", 1: "medium", 2: "low"}.get(val, "medium")
    

class FileInfo(Base):
    """File upload information tracking"""
    __tablename__ = "file_info"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    original_filename = Column(String, nullable=False)
    secure_filename = Column(String, nullable=False)
    file_path = Column(String, nullable=False)
    file_size = Column(BigInteger, nullable=False)
    mime_type = Column(String, nullable=True)
    upload_status = Column(SQLEnum(UploadStatus, name='upload_status', native_enum=True), default=UploadStatus.pending, nullable=False)
    priority = Column(Integer, default=0, nullable=False)  # 0 -> highest priority, then 1, 2, 3... sorted ascending

    # New columns for transaction tracking
    block_id = Column(Integer, ForeignKey("transaction_block.id"), nullable=True)
    document_id = Column(BigInteger, nullable=True)
    ordinal = Column(Integer, nullable=True)
    source = Column(String, default="API", nullable=False)

    # Template is REQUIRED (NOT NULL)
    template_id = Column(Integer, ForeignKey("templates.template_id"), nullable=False)
    trace_id = Column(String(255), nullable=False)  # Same trace_id as the template
    session_id = Column(String(255), nullable=True)  # Langfuse session ID for flow tracking
    is_archived = Column(Boolean, default=False, nullable=False)
    is_deleted = Column(Boolean, default=False, nullable=False)

    error_message = Column(String, nullable=True)
    ocr_confidence_score = Column(Float, nullable=True)   # OCR quality gate: avg confidence (0-100)
    completed_at = Column(DateTime(timezone=True), nullable=True)  # Timestamp when file processing completed
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)

    block = relationship("TransactionBlock", back_populates="files")

    def __repr__(self):
        return f"<FileInfo {self.original_filename} - {self.upload_status}>"
