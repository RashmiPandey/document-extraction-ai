"""User schemas"""
import enum
from datetime import datetime
from pydantic import BaseModel, EmailStr, Field, field_validator

from app.utils.validators import PasswordValidator
from app.db.models import UserRole


class UserCreate(BaseModel):
    """User creation schema"""
    first_name: str = Field(..., min_length=1, max_length=100)
    last_name: str = Field(..., min_length=1, max_length=100)
    email: EmailStr
    password: str = Field(
        ...,
        max_length=128,
        description="Password must meet complexity requirements"
    )

    @field_validator('password')
    @classmethod
    def password_complexity(cls, v):
        """Validate password complexity"""
        is_valid, errors = PasswordValidator.validate(v)
        if not is_valid:
            raise ValueError(f"Password must contain {', '.join(errors)}")
        return v


class UserRead(BaseModel):
    """User read schema"""
    id: int
    first_name: str
    last_name: str
    email: EmailStr
    role: UserRole = UserRole.user  # User role enum
    created_at: datetime

    class Config:
        from_attributes = True


class SuperUserUpdate(BaseModel):
    """Superuser update schema"""
    auth_user_id: int = Field(..., alias="AuthUserId")
    super_user: bool = Field(..., alias="SuperUser")

    class Config:
        populate_by_name = True


class RoleUpdateResponse(BaseModel):
    """Schema for user role update response"""
    status: str = "success"
    message: str
    user: UserRead
