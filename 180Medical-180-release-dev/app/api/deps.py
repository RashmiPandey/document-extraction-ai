"""API dependencies"""
from typing import AsyncGenerator

from fastapi import Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import get_current_user
from app.db.session import get_session
from app.db.models import User, UserRole


async def get_current_db_user(
    user_id: str = Depends(get_current_user),
    session: AsyncSession = Depends(get_session)
) -> User:
    """
    Get the current authenticated user from database.

    Args:
        user_id: User ID extracted from JWT token (as string)
        session: Database session

    Returns:
        User object

    Raises:
        HTTPException 404: If user not found
    """
    user = await session.scalar(
        select(User).where(User.id == int(user_id))
    )

    if not user:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="User not found"
        )

    return user


async def require_superuser(
    user_id: str = Depends(get_current_user),
    session: AsyncSession = Depends(get_session)
) -> User:
    """
    Verify that the current user has superuser role.

    Args:
        user_id: User ID extracted from JWT token (as string)
        session: Database session

    Returns:
        User object if superuser

    Raises:
        HTTPException 403: If user is not a superuser
        HTTPException 404: If user not found
    """
    user = await session.scalar(
        select(User).where(User.id == int(user_id))
    )

    if not user:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="User not found"
        )

    if user.role != UserRole.superuser:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only superusers can perform this action"
        )

    return user


# Export commonly used dependencies
__all__ = [
    "get_session",
    "get_current_user",
    "get_current_db_user",
    "require_superuser",
]
