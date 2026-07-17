"""
Utility functions for template operations
"""
from sqlalchemy import select
from sqlalchemy.orm import Session
from app.db.models import Template, FileInfo


def get_template_name_for_file(db: Session, file: FileInfo) -> str:
    """
    Get the template name for a given file.
    
    Args:
        db: Database session
        file: FileInfo object with template_id
        
    Returns:
        Template name or "Unknown Template" if not found
    """
    template = db.scalar(
        select(Template.template_name).where(Template.template_id == file.template_id)
    )
    return template or "Unknown Template"
