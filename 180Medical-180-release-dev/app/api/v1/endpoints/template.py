"""Template list endpoint"""
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from typing import List

from app.api.deps import get_current_db_user, get_session
from app.core.logging import get_logger
from app.db.models import Template, User, UserRole
from app.schemas import TemplateListItem, TemplateSimpleListResponse
from app.services.observability import trace_endpoint

logger = get_logger(__name__)

router = APIRouter(prefix="/templates", tags=["Templates"])


@router.get("/list", response_model=TemplateSimpleListResponse)
@trace_endpoint("get_template_list")
async def get_template_list(
    user: User = Depends(get_current_db_user),
    session: AsyncSession = Depends(get_session)
):
    """
    Get list of active templates with template_id and template_name.
    
    Returns a simple list of templates that are not deleted.
    All authenticated users can access this endpoint.
    """
    logger.info(f"User {user.id} requesting template list")
    
    try:
        # Query active templates (not deleted and is_active=True)
        result = await session.execute(
            select(Template.template_id, Template.template_name)
            .where(Template.is_deleted.is_(False))
            .where(Template.is_active.is_(True))
            .order_by(Template.template_name)
        )
        
        template_rows = result.fetchall()
        
        # Convert to response format
        templates = [
            TemplateListItem(
                template_id=row.template_id,
                template_name=row.template_name
            )
            for row in template_rows
        ]
        
        logger.info(f"Successfully retrieved {len(templates)} templates for user {user.id}")
        
        return TemplateSimpleListResponse(templates=templates)
        
    except Exception as e:
        logger.error(f"Error retrieving template list for user {user.id}: {str(e)}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to retrieve template list"
        )