"""Template schemas"""
from datetime import datetime
from typing import Optional, Dict, Any, Literal, List
from pydantic import BaseModel, Field, RootModel


class Parameter(BaseModel):
    """Parameter schema within a template category"""
    name: str = Field(..., min_length=1, max_length=255, description="Parameter name")
    isActive: bool = Field(..., description="Whether the parameter is active")


class Category(BaseModel):
    """Category schema within a template"""
    category_medical_context: Optional[str] = Field(None, max_length=500, description="Medical context for the category")
    color: Optional[str] = Field(None, max_length=7, description="Hex color for the category")
    isActive: bool = Field(..., description="Whether the category is active")
    parameters: List[Parameter] = Field(..., description="List of parameters in the category")


class TemplateStructure(RootModel[Dict[str, List[Category]]]):
    """Template structure with categories and their parameters"""
    root: Dict[str, List[Category]] = Field(..., description="Template structure where keys are category names and values are lists of categories")


class TemplateBase(BaseModel):
    """Base template schema"""
    template_name: str = Field(..., min_length=1, max_length=255, description="Template name")
    template_description: str = Field(..., max_length=1000, description="Template description")
    primary_medical_context: Optional[str] = Field(None, max_length=500, description="Primary medical context (e.g., 'Use', 'Ostomy Care', etc.)")
    template_type_id: Optional[int] = Field(None, description="Template type lookup ID; defaults to Default")
    template: TemplateStructure = Field(..., description="Template structure with categories and parameters")
    is_active: bool = Field(..., description="Whether the template is active")


class TemplateCreate(TemplateBase):
    """Schema for creating a new template"""
    pass


class TemplateUpdate(BaseModel):
    """Schema for updating an existing template"""
    template_name: Optional[str] = Field(None, min_length=1, max_length=255)
    template_description: Optional[str] = Field(None, max_length=1000)
    primary_medical_context: Optional[str] = Field(None, max_length=500)
    template_type_id: Optional[int] = Field(None, description="Template type lookup ID")
    template: Optional[TemplateStructure] = None
    is_active: Optional[bool] = None


class TemplateTypeRead(BaseModel):
    """Template type lookup response."""
    id: int
    code: str
    display_name: str
    is_active: bool
    sort_order: int

    class Config:
        from_attributes = True


class TemplatePublicRead(BaseModel):
    """Schema for reading public template data (excludes user info)"""
    template_id: int
    created_by: int
    created_by_name: Optional[str] = None
    updated_by_name: Optional[str] = None
    is_deleted: bool
    is_active: bool
    version: int
    created_at: datetime
    updated_at: datetime
    template_name: str = Field(..., min_length=1, max_length=255, description="Template name")
    template_description: str = Field(..., max_length=1000, description="Template description")
    primary_medical_context: Optional[str] = Field(None, max_length=500, description="Primary medical context (e.g., 'Use', 'Ostomy Care', etc.)")
    template_type_id: int
    template_type_code: str = "default"
    template_type: Optional[TemplateTypeRead] = None
    template: TemplateStructure = Field(..., description="Template structure with categories and parameters")

    class Config:
        from_attributes = True
        populate_by_name = True


class TemplatePublicListResponse(BaseModel):
    """Schema for public template list response"""
    total: int
    templates: list[TemplatePublicRead]


class TemplateRead(BaseModel):
    """Schema for reading template data"""
    template_id: int
    created_by: int
    created_by_name: Optional[str] = None  # Creator's full name
    updated_by: Optional[int] = None
    updated_by_name: Optional[str] = None  # Updater's full name
    is_deleted: bool
    is_active: bool
    version: int
    created_at: datetime
    updated_at: datetime
    template_name: str = Field(..., min_length=1, max_length=255, description="Template name")
    template_description: str = Field(..., max_length=1000, description="Template description")
    primary_medical_context: Optional[str] = Field(None, max_length=500, description="Primary medical context (e.g., 'Use', 'Ostomy Care', etc.)")
    template_type_id: int
    template_type_code: str = "default"
    template_type: Optional[TemplateTypeRead] = None
    template: TemplateStructure = Field(..., description="Template structure with categories and parameters")

    class Config:
        from_attributes = True
        populate_by_name = True


class TemplateSearchRequest(BaseModel):
    """Schema for template search request"""
    pageNumber: int = Field(1, ge=1, description="Page number (1-based)")
    pageSize: int = Field(10, ge=1, le=100, description="Number of items per page")
    keyword: Optional[str] = Field(None, description="Search keyword for template name")
    sortBy: Optional[Literal["template_name", "created_at", "updated_at"]] = Field("template_name", description="Field to sort by")
    sortDesc: Optional[Literal["asc", "desc"]] = Field("asc", description="Sort direction: 'asc' or 'desc'")
    isActive: Optional[bool] = Field(None, description="Filter by active status (true for active, false for inactive)")


class TemplateListResponse(BaseModel):
    """Schema for template list response"""
    total: int
    templates: List[TemplateRead]
