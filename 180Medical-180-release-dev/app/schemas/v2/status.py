"""Enhanced Status schemas for v2 API"""
from datetime import datetime
from typing import List, Optional, Dict, Any
from enum import Enum
from pydantic import BaseModel


class UploadStatus(str, Enum):
    """File upload status enum"""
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


class Priority(str, Enum):
    """File priority enum"""
    low = "low"
    medium = "medium"
    high = "high"


class BlockStatus(str, Enum):
    """Block status enum"""
    pending = "pending"
    processing = "processing"
    completed = "completed"
    failed = "failed"


class TransactionStatus(str, Enum):
    """Transaction status enum"""
    pending = "pending"
    processing = "processing"
    completed = "completed"
    failed = "failed"


class ErrorCode(str, Enum):
    """Error codes for multi-block handling"""
    ERR_BLOCK_MISSING = "ERR_BLOCK_MISSING"
    ERR_BLOCK_VALIDATION_FAILED = "ERR_BLOCK_VALIDATION_FAILED"
    ERR_BLOCK_DUPLICATE = "ERR_BLOCK_DUPLICATE"
    ERR_BLOCK_SEQUENCE_GAP = "ERR_BLOCK_SEQUENCE_GAP"


class ErrorInfoSchema(BaseModel):
    """Error information schema"""
    code: ErrorCode
    message: str
    details: Optional[Dict[str, Any]] = None


class FileStatusSchema(BaseModel):
    """File status schema"""
    file_id: int
    document_id: Optional[int] = None
    ordinal: Optional[int] = None
    status: UploadStatus
    template_name: str
    created_at: datetime
    completed_at: Optional[datetime] = None
    processing_time: Optional[float] = None  # seconds
    priority: Priority
    source: str
    error_message: Optional[str] = None
    block_number: Optional[int] = None


class BlockFilesCountSchema(BaseModel):
    """Block files count schema"""
    total: int
    pending: int
    processing: int
    completed: int
    failed: int


class BlockStatusSchema(BaseModel):
    """Block status schema"""
    block_id: Optional[int] = None
    block_number: Optional[int] = None
    batch_size: int
    status: BlockStatus
    progress_percentage: float
    started_at: Optional[datetime] = None
    completed_at: Optional[datetime] = None
    processing_time: Optional[float] = None  # seconds
    files_count: BlockFilesCountSchema


class TransactionStatusSchema(BaseModel):
    """Transaction status schema"""
    transaction_id: str
    started_at: datetime
    total_blocks: int
    total_files: int
    status: TransactionStatus
    progress_percentage: float
    files_in_progress: int
    files_completed: int
    files_failed: int
    estimated_completion: Optional[datetime] = None
    processing_time: Optional[float] = None  # seconds


class PerformanceMetricsSchema(BaseModel):
    """Performance metrics schema"""
    avg_processing_time: Optional[float] = None  # seconds
    fastest_file: Optional[float] = None  # seconds
    slowest_file: Optional[float] = None  # seconds
    throughput_per_minute: Optional[float] = None  # files per minute


class FilesSummarySchema(BaseModel):
    """Files summary schema"""
    total_files: int
    files_pending: int
    files_processing: int
    files_completed: int
    files_failed: int


class BlocksSummarySchema(BaseModel):
    """Blocks summary schema"""
    total_blocks: int
    blocks_pending: int
    blocks_processing: int
    blocks_completed: int
    blocks_failed: int


class AggregationSchema(BaseModel):
    """Aggregation schema"""
    summary: FilesSummarySchema
    block_summary: BlocksSummarySchema
    performance: PerformanceMetricsSchema


class BlockStatusResponse(BaseModel):
    """Block status response schema"""
    type: str = "block"
    transaction: TransactionStatusSchema
    block: BlockStatusSchema
    files: List[FileStatusSchema]
    aggregation: AggregationSchema


class DocumentStatusResponse(BaseModel):
    """Document status response schema"""
    type: str = "document"
    document: FileStatusSchema
    context: Dict[str, Any]


class StatusRequestSchema(BaseModel):
    """Status request schema"""
    transaction_id: str
    block_number: int
    document_id: Optional[int] = None
    include_files: bool = True
    include_context: bool = True
    status_filter: Optional[str] = None
    limit_files: Optional[int] = None


# New simplified response schemas for transaction status
class TransactionInfoSchema(BaseModel):
    """Simplified transaction info schema"""
    transaction_id: str
    status: TransactionStatus


class BlockInfoSchema(BaseModel):
    """Simplified block info schema"""
    block_id: int
    block_status: BlockStatus


class FileInfoSchema(BaseModel):
    """Simplified file info schema"""
    document_id: int
    file_status: str  # "processed", "processing", "pending", "failed", etc.
    error_message: Optional[str] = None


class TransactionStatusSummarySchema(BaseModel):
    """Transaction status summary schema"""
    total_blocks_processed: int
    total_files_processed: int


class TransactionStatusResponseSchema(BaseModel):
    """New simplified transaction status response schema"""
    transaction: TransactionInfoSchema
    blocks: List[BlockInfoSchema]
    files: List[FileInfoSchema]
    summary: TransactionStatusSummarySchema


class TransactionStatusWithErrorsResponseSchema(BaseModel):
    """Transaction status response schema with error information"""
    transaction: TransactionInfoSchema
    blocks: List[BlockInfoSchema]
    files: List[FileInfoSchema]
    summary: TransactionStatusSummarySchema
    errors: List[ErrorInfoSchema] = []
