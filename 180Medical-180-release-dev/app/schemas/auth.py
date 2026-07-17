"""Authentication schemas"""
from typing import Optional

from pydantic import BaseModel, EmailStr


class TokenPayload(BaseModel):
    """JWT token payload"""
    sub: str
    type: str
    role: Optional[str] = None


class TokenPair(BaseModel):
    """Access and refresh tokens"""
    access_token: str
    refresh_token: str
    first_name: str
    token_type: str = "bearer"


class LoginRequest(BaseModel):
    """Login request"""
    email: EmailStr
    password: str


class RefreshRequest(BaseModel):
    """Token refresh request"""
    refresh_token: str


class ResetPasswordRequest(BaseModel):
    """Password reset request"""
    email: EmailStr


class ResetPasswordConfirm(BaseModel):
    """Password reset confirmation"""
    reset_token: str
    new_password: str


class ResetPasswordResponse(BaseModel):
    """Password reset response"""
    message: str
