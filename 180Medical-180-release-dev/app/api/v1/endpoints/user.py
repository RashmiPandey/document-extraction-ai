"""User management endpoints"""
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_session
from app.db.models import User, UserRole
from app.schemas.user import SuperUserUpdate, UserRead, RoleUpdateResponse
from app.core.logging import get_logger
from app.core.security import get_current_active_superuser
from app.services.observability import trace_endpoint

logger = get_logger(__name__)

router = APIRouter(prefix="/user", tags=["User Management"])


@router.post("/set-superuser", response_model=RoleUpdateResponse)
@trace_endpoint("update_superuser_status")
async def update_superuser_status(
    payload: SuperUserUpdate,
    session: AsyncSession = Depends(get_session),
    current_user_role: str = Depends(get_current_active_superuser)
):
    """
    Elevate or revoke superuser status for a user.
    Only updates if the user is in the opposite state.
    """
    logger.info(f"Received request to update superuser status for user ID {payload.auth_user_id} to {payload.super_user}")
    
    user = await session.get(User, payload.auth_user_id)
    if not user:
        logger.warning(f"User update failed: User {payload.auth_user_id} not found")
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"User with ID {payload.auth_user_id} not found"
        )

    requested_role = UserRole.superuser if payload.super_user else UserRole.user
    
    if user.role == requested_role:
        logger.info(f"User {user.id} already has role {user.role}. Ignoring request.")
        message = (
            f"User {user.id} is already a superuser"
            if requested_role == UserRole.superuser
            else f"User {user.id} is already a standard user"
        )
        return RoleUpdateResponse(
            message=message,
            user=user
        )

    logger.info(f"Updating user {user.id} role from {user.role} to {requested_role}")
    user.role = requested_role
    
    try:
        await session.commit()
        await session.refresh(user)
        logger.info(f"User {user.id} role updated successfully to {user.role}")
    except Exception as e:
        await session.rollback()
        logger.error(f"Failed to update user {user.id} role: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to update user role"
        )

    success_message = (
        f"User {user.id} added as a superuser successfully"
        if requested_role == UserRole.superuser
        else f"User {user.id} superuser role revoked successfully"
    )

    return RoleUpdateResponse(
        message=success_message,
        user=user
    )



