"""Template run final result model."""
from sqlalchemy import Column, Integer, Boolean, Float, DateTime, JSON, ForeignKey
from sqlalchemy.sql import func

from app.db.session import Base


class TemplateRunResult(Base):
    """Stores final extraction output for one template run."""
    __tablename__ = "template_run_results"

    id = Column(Integer, primary_key=True, index=True)
    template_run_id = Column(
        Integer,
        ForeignKey("file_template_runs.id", ondelete="CASCADE"),
        nullable=False,
        unique=True,
        index=True,
    )
    merged_data = Column(JSON, nullable=False)
    extraction_metadata = Column(JSON, nullable=True)
    validation_passed = Column(Boolean, default=False)
    validation_errors = Column(JSON, nullable=True)
    confidence_score = Column(Float, nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(DateTime(timezone=True), onupdate=func.now())

    def __repr__(self):
        return f"<TemplateRunResult(template_run_id={self.template_run_id}, valid={self.validation_passed})>"
