"""Audit log models"""
import enum
from sqlalchemy import Column, Integer, Float, String, DateTime, ForeignKey, JSON, Enum, Boolean
from sqlalchemy.sql import func
from sqlalchemy.orm import relationship

from app.db.session import Base
from app.db.models.user import UserRole
from app.db.models.file import UploadStatus


class FileSource(str, enum.Enum):
    """File source enum"""
    UI = "UI"
    API = "API"
    BATCH_JOB_FTP = "BatchJob/FTP"


class FinalStatus(str, enum.Enum):
    """Final status of a file process."""
    SUCCESS = "Success"
    FAILED = "Failed"


class FileAuditStatus(str, enum.Enum):
    """File audit status enum - includes all upload statuses plus deleted"""
    pending = "pending"
    queued = "queued"
    uploaded = "uploaded"
    processing = "processing"
    analyzing = "analyzing"
    processed = "processed"
    completed = "completed"
    failed = "failed"
    ocr_failed = "ocr_failed"
    highlight_failed = "highlight_failed"
    review_required = "review_required"
    deleted = "deleted"



class TemplateAudit(Base):
    """Audit log for template operations"""
    __tablename__ = "template_audit"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    user_name = Column(String(255), nullable=True)  # Optional, as username can be inconsistent
    template_id = Column(Integer, ForeignKey("templates.template_id"), nullable=False)
    action = Column(String(20), nullable=False)  # 'CREATE', 'UPDATE', 'DELETE'
    old_json = Column(JSON, nullable=True)  # Previous template JSON (for UPDATE/DELETE)
    changes = Column(JSON, nullable=True)   # Detailed change information (jsonpatch diff)
    template_status = Column(Boolean, nullable=True)  # Template active/inactive status at audit time
    trace_id = Column(String(255), nullable=True)  # Correlation/trace ID for request tracking
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)

    # Relationships
    user = relationship("User", backref="template_audits")
    template = relationship("Template", backref="audits")

    def __repr__(self):
        return f"<TemplateAudit template:{self.template_id} - {self.action} by user {self.user_id}>"


class FileAudit(Base):
    """Audit log for file operations"""
    __tablename__ = "file_audit"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=True)  # Nullable for batch jobs
    user_name = Column(String(255), nullable=True)  # Optional
    user_role = Column(Enum(UserRole, name='user_role', native_enum=True), nullable=True)    # Nullable for batch jobs
    file_id = Column(Integer, ForeignKey("file_info.id"), nullable=False)
    template_name = Column(String(255), nullable=True)
    action = Column(String(20), nullable=False)  # 'UPLOAD', 'UPDATE', 'DELETE', 'STATUS_CHANGE'
    changes = Column(JSON, nullable=True)  # Detailed change information
    file_source = Column(Enum(FileSource, name='file_source', native_enum=True), nullable=False)  # Source of the file operation
    trace_id = Column(String(255), nullable=True)  # Correlation/trace ID
    completion_timestamp = Column(DateTime(timezone=True), nullable=True)  # When file processing completed
    status = Column(Enum(FileAuditStatus, name='file_audit_status', native_enum=True), nullable=True)  # Status of the file operation
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)  # When this audit event was recorded
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)

    # Relationships
    user = relationship("User", backref="file_audits")
    file = relationship("FileInfo", backref="audits")

    def __repr__(self):
        return f"<FileAudit file:{self.file_id} - {self.action} by user {self.user_id}>"
