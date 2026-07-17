"""
Template database utility functions
Lightweight DB queries without complex processing
Centralizes template-related database queries to avoid code duplication
"""
from typing import Optional
from app.db.models.template import Template
from app.db.models.file import FileInfo
import logging

logger = logging.getLogger(__name__)


def get_template_by_file_id(db_session, file_id: int) -> Optional[Template]:
    """
    Get active template for a file
    
    This function centralizes the logic for fetching a template based on a file ID,
    ensuring consistent validation rules (is_deleted, is_active) across the codebase.
    
    Args:
        db_session: SQLAlchemy database session
        file_id: File ID to fetch template for
        
    Returns:
        Template object if found and active, None otherwise
        
    Example:
        >>> db = get_sync_db()[0]
        >>> template = get_template_by_file_id(db, 2512)
        >>> if template:
        >>>     print(template.template_name)
    """
    try:
        # Step 1: Get file info
        file_info = db_session.query(FileInfo).filter(FileInfo.id == file_id).first()
        
        if not file_info or not file_info.template_id:
            logger.debug(f"No template_id found for file {file_id}")
            return None
        
        # Step 2: Get template with validation
        template = db_session.query(Template).filter(
            Template.template_id == file_info.template_id,
            Template.is_deleted == False,
            Template.is_active == True
        ).first()
        
        if not template:
            logger.warning(f"Template {file_info.template_id} not found or is inactive for file {file_id}")
            return None
            
        return template
        
    except Exception as e:
        logger.error(f"Error fetching template for file {file_id}: {e}")
        return None


def get_template_context(db_session, file_id: int) -> str:
    """
    Get primary medical context for a file's template
    
    This is used to provide template-level medical context to the LLM
    for better extraction accuracy.
    
    Args:
        db_session: SQLAlchemy database session
        file_id: File ID to fetch template context for
        
    Returns:
        Template context string (medical instructions), 
        empty string if not found or not available
        
    Example:
        >>> db = get_sync_db()[0]
        >>> context = get_template_context(db, 2512)
        >>> print(context)
        "Provide all present patient diagnosis, catheterization frequency..."
    """
    template = get_template_by_file_id(db_session, file_id)
    
    if template and template.primary_medical_context:
        return template.primary_medical_context
    
    return ""
