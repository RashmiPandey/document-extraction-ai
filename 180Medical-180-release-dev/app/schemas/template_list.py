"""Template list schemas"""
from typing import List, Optional
from pydantic import BaseModel


class TemplateListItem(BaseModel):
    """Simple template list item with minimal fields"""
    template_id: int
    template_name: str

    class Config:
        from_attributes = True


class TemplateSimpleListResponse(BaseModel):
    """Simple template list response with minimal fields"""
    templates: List[TemplateListItem]

    class Config:
        from_attributes = True
