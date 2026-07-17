"""Template run model - tracks one template execution per file."""
from sqlalchemy import Column, Integer, String, DateTime, ForeignKey, Boolean, Text, UniqueConstraint
from sqlalchemy.orm import relationship
from sqlalchemy.sql import func

from app.db.session import Base


class FileTemplateRun(Base):
    """Represents one template processing run for a file."""
    __tablename__ = "file_template_runs"
    __table_args__ = (
        UniqueConstraint("file_id", "template_id", name="uq_file_template_runs_file_template"),
    )

    id = Column(Integer, primary_key=True, index=True)
    file_id = Column(Integer, ForeignKey("file_info.id", ondelete="CASCADE"), nullable=False, index=True)
    template_id = Column(Integer, ForeignKey("templates.template_id", ondelete="RESTRICT"), nullable=False, index=True)
    template_name = Column(String(255), nullable=False, default="")
    template_type_id = Column(Integer, ForeignKey("template_types.id"), nullable=False)
    selection_order = Column(Integer, nullable=False, default=1)
    is_primary = Column(Boolean, nullable=False, default=False)
    status = Column(String(50), nullable=False, default="pending")
    error_stage = Column(String(100), nullable=True)
    error_message = Column(Text, nullable=True)
    highlighted_pdf_path = Column(String(1000), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)

    template_type = relationship("TemplateType", lazy="joined")

    def __repr__(self):
        return (
            f"<FileTemplateRun(file_id={self.file_id}, template_id={self.template_id}, "
            f"status={self.status})>"
        )
