"""OCR Result model - stores extracted text per page"""
from sqlalchemy import Column, Integer, String, Float, Text, DateTime, ForeignKey, JSON
from sqlalchemy.sql import func

from app.db.session import Base


class OCRResult(Base):
    """Stores OCR extracted text for each page"""
    __tablename__ = "ocr_results"
    
    id = Column(Integer, primary_key=True, index=True)
    file_id = Column(Integer, ForeignKey("file_info.id", ondelete="CASCADE"), nullable=False, index=True)
    page_number = Column(Integer, nullable=False)
    extracted_text = Column(Text, nullable=False)
    confidence = Column(Float, nullable=True)
    word_coordinates = Column(JSON, nullable=True)  # For PDF highlighting
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    
    def __repr__(self):
        return f"<OCRResult(file_id={self.file_id}, page={self.page_number})>"
