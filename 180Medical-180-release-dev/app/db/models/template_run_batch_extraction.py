"""Template run batch extraction model."""
from sqlalchemy import Column, Integer, String, DateTime, JSON, Float, ForeignKey, UniqueConstraint
from sqlalchemy.sql import func

from app.db.session import Base


class TemplateRunBatchExtraction(Base):
    """Stores intermediate batch extraction output for one template run."""
    __tablename__ = "template_run_batch_extractions"
    __table_args__ = (
        UniqueConstraint("template_run_id", "batch_number", name="uq_template_run_batch_extractions_run_batch"),
    )

    id = Column(Integer, primary_key=True, index=True)
    template_run_id = Column(
        Integer,
        ForeignKey("file_template_runs.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    batch_number = Column(Integer, nullable=False)
    page_range = Column(String(50), nullable=True)
    batch_data = Column(JSON, nullable=False)
    confidence = Column(Float, nullable=True)
    processing_time_ms = Column(Integer, nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)

    def __repr__(self):
        return (
            f"<TemplateRunBatchExtraction(template_run_id={self.template_run_id}, "
            f"batch={self.batch_number})>"
        )
