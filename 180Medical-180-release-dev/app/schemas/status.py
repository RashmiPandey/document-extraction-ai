"""Status schemas"""
from datetime import datetime
from typing import List, Optional
from pydantic import BaseModel


class FileStatusResponse(BaseModel):
    """File status response"""
    file_id: int
    transaction_id: Optional[str] = None
    status: str
    template_name: Optional[str] = None
    created_at: datetime
    completed_at: Optional[datetime] = None
    error_message: Optional[str] = None

    class Config:
        from_attributes = True


class TransactionStatusResponse(BaseModel):
    """Transaction status response"""
    transaction_id: str
    total_files: int
    files: List[FileStatusResponse]

    class Config:
        from_attributes = True