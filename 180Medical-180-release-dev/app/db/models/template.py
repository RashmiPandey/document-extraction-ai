"""Template model"""
from sqlalchemy import Column, Integer, String, DateTime, ForeignKey, JSON, Boolean
from sqlalchemy.orm import relationship
from sqlalchemy.sql import func

from app.db.session import Base


class Template(Base):
    """Template model for storing document templates"""
    __tablename__ = "templates"

    template_id = Column(Integer, primary_key=True, index=True)
    template_name = Column(String, nullable=False, index=True)
    template_description = Column(String, nullable=True)  # Optional description field
    primary_medical_context = Column(String(500), nullable=True)  # Primary medical context (e.g., "Use", "Ostomy Care", etc.)
    template_type_id = Column(Integer, ForeignKey("template_types.id"), nullable=False)
    template = Column(JSON, nullable=False)  # Stored as JSONB in PostgreSQL
    created_by = Column(Integer, ForeignKey("users.id"), nullable=False)
    updated_by = Column(Integer, ForeignKey("users.id"), nullable=True)
    is_deleted = Column(Boolean, default=False, nullable=False)  # Soft delete flag
    is_active = Column(Boolean, default=True, nullable=False)  # Active status controlled by frontend toggle
    version = Column(Integer, default=1, nullable=False)  # Template version that increments on updates (1, 2, etc.)
    trace_id = Column(String(255), nullable=False)  # Unique trace ID for all operations on this template
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)

    template_type = relationship("TemplateType", lazy="joined")

    def __repr__(self):
        return f"<Template {self.template_name}>"
