"""File upload schemas"""
from datetime import datetime
from typing import Optional, List, Dict, Any
from pydantic import BaseModel


class UploadFileResponse(BaseModel):
    """Single file upload response"""
    filename: str
    status: str
    error: Optional[str] = None
    id: Optional[int] = None


class FileInfoResponse(BaseModel):
    """File info response"""
    id: int
    user_id: int
    uploaded_by_name: Optional[str] = None  # User's full name
    original_filename: str
    secure_filename: str
    file_size: int
    mime_type: Optional[str] = None
    upload_status: str
    priority: str
    template_id: int  # REQUIRED (NOT NULL)
    template_ids: List[int] = []
    template_names: List[str] = []
    template_type_ids: List[int] = []
    template_type_codes: List[str] = []
    is_archived: bool = False
    is_deleted: bool = False
    file_path: str
    error_message: Optional[str]
    ocr_confidence_score: Optional[float] = None  # OCR quality gate result (0-100)
    completed_at: Optional[datetime] = None  # Timestamp when file processing completed
    created_at: datetime
    updated_at: datetime

    class Config:
        from_attributes = True


class FileCountResponse(BaseModel):
    """File count statistics"""
    total_files: int
    completed_files: int
    in_progress_files: int
    failed_files: int


class RecentFileResponse(BaseModel):
    """Recent file information"""
    file_name: str
    status: str
    size: int
    uploaded_by: str
    uploaded_at: datetime

    class Config:
        from_attributes = True


class UploadActivityDataPoint(BaseModel):
    """Single data point for upload activity chart"""
    label: str  # e.g., "Mon", "00:00", "Jan 1"
    date: str  # ISO date string
    total_files: int
    inprogress: int
    completed: int
    failed: int


class UploadActivityResponse(BaseModel):
    """Upload activity time-series data"""
    period: str  # "daily", "weekly", "monthly"
    data: List[UploadActivityDataPoint]


class FileStatusListResponse(BaseModel):
    """Paginated file status list response"""
    total: int
    files: List[FileInfoResponse]


class DashboardResponse(BaseModel):
    """Dashboard data response"""
    file_counts: FileCountResponse
    recent_files: List[RecentFileResponse]
    upload_activity: UploadActivityResponse


class FileMergedDataResponse(BaseModel):
    """Response containing merged data from final_results table"""
    file_id: int
    merged_data: Dict[str, Any]

    class Config:
        from_attributes = True
