"""Batch Extraction model - stores results per batch"""
from sqlalchemy import Column, Integer, String, DateTime, JSON, Float, ForeignKey
from sqlalchemy.sql import func

from app.db.session import Base


class BatchExtraction(Base):
    """Stores extraction results for each batch"""
    __tablename__ = "batch_extractions"
    
    id = Column(Integer, primary_key=True, index=True)
    file_id = Column(Integer, ForeignKey("file_info.id", ondelete="CASCADE"), nullable=False, index=True)
    batch_number = Column(Integer, nullable=False)
    page_range = Column(String(50), nullable=True)  # e.g., "1-3"
    batch_data = Column(JSON, nullable=False)  # Extracted fields
    confidence = Column(Float, nullable=True)
    processing_time_ms = Column(Integer, nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    
    def __repr__(self):
        return f"<BatchExtraction(file_id={self.file_id}, batch={self.batch_number})>"
