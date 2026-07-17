"""Authentication endpoints"""
import asyncio
import hmac

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select, func
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_session
import app.core.security as security
from app.core.config import settings
from app.core.logging import get_logger
from app.db.models import User, PasswordResetToken
from app.schemas import (
    UserCreate,
    UserRead,
    TokenPair,
    LoginRequest,
    RefreshRequest,
    ResetPasswordRequest,
    ResetPasswordConfirm,
    ResetPasswordResponse,
)
from app.services.email_service import EmailService
from app.services.observability import trace_endpoint

logger = get_logger(__name__)

router = APIRouter(prefix="/auth", tags=["Authentication"])


@router.post("/signup", response_model=UserRead, status_code=status.HTTP_201_CREATED)
@trace_endpoint("signup")
async def signup(payload: UserCreate, session: AsyncSession = Depends(get_session)):
    """
    Register a new user account
    
    - Creates user account
    - Sends welcome email (non-blocking)
    """
    logger.info("User signup attempt")
    normalized_email = str(payload.email).lower()
    existing = await session.scalar(
        select(User).where(func.lower(User.email) == normalized_email)
    )
    if existing:
        logger.warning("Signup failed: Email already registered")
        raise HTTPException(status_code=400, detail="Email ID already exists.")

    user = User(
        first_name=payload.first_name,
        last_name=payload.last_name,
        email=payload.email,
        hashed_password=security.hash_password(payload.password),
    )
    session.add(user)
    await session.commit()
    await session.refresh(user)
    logger.info(f"User registered successfully (ID: {user.id})")

    # Send welcome email as background task (don't fail registration if email fails)
    asyncio.create_task(EmailService.send_registration_email(user.email, user.first_name))
    logger.info(f"Welcome email queued for user ID {user.id}")

    return user


@router.post("/login", response_model=TokenPair)
@trace_endpoint("login")
async def login(payload: LoginRequest, session: AsyncSession = Depends(get_session)):
    """
    Login with email and password
    
    Returns access and refresh tokens
    """
    logger.info("Login attempt")
    normalized_email = str(payload.email).lower()
    user = await session.scalar(
        select(User).where(func.lower(User.email) == normalized_email)
    )
    if not user or not security.verify_password(payload.password, user.hashed_password):
        logger.warning("Login failed: Invalid credentials")
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password",
        )

    logger.info(f"User logged in successfully (ID: {user.id})")
    return TokenPair(
        access_token=security.create_access_token(str(user.id), user.role.value),
        refresh_token=security.create_refresh_token(str(user.id)),
        first_name=user.first_name,
    )


@router.post("/refresh", response_model=TokenPair)
@trace_endpoint("refresh_token")
async def refresh(payload: RefreshRequest, session: AsyncSession = Depends(get_session)):
    """
    Refresh access token using refresh token
    
    Returns new access and refresh tokens
    """
    logger.info("Token refresh request")
    token_data = security.decode_token(payload.refresh_token)
    if not token_data or token_data.type != "refresh":
        logger.warning("Token refresh failed: Invalid refresh token")
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid token")

    user_id = token_data.sub
    user = await session.scalar(select(User).where(User.id == int(user_id)))
    if not user:
        logger.warning(f"Token refresh failed: User not found - ID {user_id}")
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="User not found")

    logger.info(f"Token refreshed successfully for user ID {user_id}")
    return TokenPair(
        access_token=security.create_access_token(user_id, user.role.value),
        refresh_token=security.create_refresh_token(user_id),
        first_name=user.first_name,
    )


@router.post("/reset-request", response_model=ResetPasswordResponse)
@trace_endpoint("reset_password_request")
async def reset_password_request(payload: ResetPasswordRequest, session: AsyncSession = Depends(get_session)):
    """
    Request password reset
    
    Sends reset link to user's email
    """
    logger.info("Password reset request")
    normalized_email = str(payload.email).lower()
    user = await session.scalar(
        select(User).where(func.lower(User.email) == normalized_email)
    )

    if not user:
        logger.warning("Password reset request for unregistered email")
        raise HTTPException(status_code=400, detail="Email not registered")

    reset_token = security.create_reset_token(str(user.id))
    token_hash = security.hash_token(reset_token)
    reset_token_record = PasswordResetToken(user_id=user.id, token_hash=token_hash)
    session.add(reset_token_record)
    await session.commit()

    reset_link = f"{settings.frontend_base_url.rstrip('/')}/reset-password?token={reset_token}"

    # Send password reset email as background task
    if not settings.enable_email:
        logger.info(f"Password reset link generated for user ID {user.id}")
    else:
        asyncio.create_task(EmailService.send_password_reset_email(user.email, reset_link))
        logger.info(f"Password reset email queued for user ID {user.id}")

    return ResetPasswordResponse(message="Password reset link has been sent.")


@router.post("/reset-password", response_model=ResetPasswordResponse)
@trace_endpoint("reset_password_confirm")
async def reset_password(payload: ResetPasswordConfirm, session: AsyncSession = Depends(get_session)):
    """
    Confirm password reset with token
    
    Sets new password for the user
    """
    logger.info("Password reset confirmation request")
    token_data = security.decode_token(payload.reset_token)
    if not token_data or token_data.type != "reset":
        logger.warning("Password reset failed: Invalid or expired reset token")
        raise HTTPException(status_code=400, detail="Invalid or expired reset token")

    user_id = int(token_data.sub)
    token_hash = security.hash_token(payload.reset_token)

    # Fetch all unused tokens for the user
    token_records = await session.scalars(
        select(PasswordResetToken).where(
            PasswordResetToken.user_id == user_id,
            PasswordResetToken.used_at.is_(None)
        )
    )

    # Find the matching token using a constant-time comparison
    existing_token = None
    for record in token_records:
        if hmac.compare_digest(record.token_hash, token_hash):
            existing_token = record
            break

    if not existing_token:
        logger.warning("Password reset failed: Token already used or invalid")
        raise HTTPException(status_code=400, detail="Invalid or already used reset token")
    
    user = await session.scalar(select(User).where(User.id == user_id))
    if not user:
        logger.warning(f"Password reset failed: User not found - ID {user_id}")
        raise HTTPException(status_code=404, detail="User not found")

    if security.verify_password(payload.new_password, user.hashed_password):
        logger.warning(f"Password reset failed: New password same as current for user ID {user_id}")
        raise HTTPException(status_code=400, detail="New password cannot be the same as your current password")

    try:
        user.hashed_password = security.hash_password(payload.new_password)
        existing_token.used_at = func.now()
        await session.commit()
        logger.info(f"Password reset successfully for user ID {user_id}")
    except Exception as e:
        await session.rollback()
        logger.error(f"Password reset failed for user ID {user_id}: {e}")
        raise HTTPException(status_code=500, detail="Failed to reset password. Please try again.")

    return ResetPasswordResponse(message="Password reset successfully")
