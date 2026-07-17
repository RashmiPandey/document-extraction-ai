from datetime import datetime
from typing import Optional, Dict, Any, List, Union
from pydantic import BaseModel
from enum import Enum
from app.db.models.user import UserRole
from app.db.models.audit import FileAuditStatus


class FileSource(str, Enum):
    UI = "UI"
    API = "API"
    BATCH_JOB_FTP = "BatchJob/FTP"


class TemplateAuditRead(BaseModel):
    """Schema for reading template audit data"""
    id: int
    user_id: int
    user_name: Optional[str] = None
    template_id: int
    template_name: Optional[str] = None
    action: str
    old_json: Optional[Dict[str, Any]] = None
    changes: Optional[Union[Dict[str, Any], List[Dict[str, Any]]]] = None
    template_status: Optional[bool] = None
    trace_id: Optional[str] = None
    created_at: datetime

    class Config:
        from_attributes = True


class FileStatusHistoryEntry(BaseModel):
    """Represents a single status transition for a file, with duration."""
    status: FileAuditStatus
    started_at: Union[datetime, str]
    ended_at: Optional[Union[datetime, str]] = None
    duration_seconds: Optional[float] = None
    error: Optional[str] = None

    class Config:
        from_attributes = True


class TemplateRunAuditEntry(BaseModel):
    """Per-template execution audit details for one file."""
    template_id: int
    template_name: str
    selection_order: int
    is_primary: bool
    status: str
    error_stage: Optional[str] = None
    error_message: Optional[str] = None
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None

    class Config:
        from_attributes = True


class FileAuditRead(BaseModel):
    """Schema for reading file audit data"""
    id: int
    user_id: Optional[int] = None
    user_name: Optional[str] = None
    user_role: Optional[UserRole] = None
    file_id: int
    file_name: Optional[str] = None
    templates: List[TemplateRunAuditEntry] = []
    action: str
    changes: Optional[Dict[str, Any]] = None
    file_source: FileSource
    trace_id: Optional[str] = None
    completion_timestamp: Optional[datetime] = None
    status: Optional[FileAuditStatus] = None
    created_at: Optional[datetime] = None
    updated_at: datetime
    # Transaction information for API uploads
    document_id: Optional[int] = None
    fileordinal: Optional[int] = None
    transaction_id: Optional[str] = None
    block_number: Optional[int] = None
    priority: Optional[str] = None

    class Config:
        from_attributes = True


class TemplateAuditListResponse(BaseModel):
    """Schema for template audit list response"""
    total: int
    audits: List[TemplateAuditRead]


class FileAuditListResponse(BaseModel):
    """Schema for file audit list response"""
    total: int
    audits: List[FileAuditRead]
