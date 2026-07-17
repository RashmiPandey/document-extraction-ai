"""Final Result model - stores merged and validated extraction"""
from sqlalchemy import Column, Integer, String, Boolean, Float, DateTime, JSON, ARRAY, ForeignKey
from sqlalchemy.sql import func

from app.db.session import Base


class FinalResult(Base):
    """Stores final merged extraction with validation"""
    __tablename__ = "final_results"
    
    id = Column(Integer, primary_key=True, index=True)
    file_id = Column(Integer, ForeignKey("file_info.id", ondelete="CASCADE"), nullable=False, unique=True, index=True)
    merged_data = Column(JSON, nullable=False)  # Final extracted fields
    validation_passed = Column(Boolean, default=False)
    validation_errors = Column(JSON, nullable=True)
    confidence_score = Column(Float, nullable=True)
    extraction_metadata = Column(JSON, nullable=True)  # NEW: Store source_notes and other metadata
    processing_time_seconds = Column(Integer, nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), onupdate=func.now())
    
    def __repr__(self):
        return f"<FinalResult(file_id={self.file_id}, valid={self.validation_passed})>"
