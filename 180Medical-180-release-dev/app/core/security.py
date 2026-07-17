"""Security utilities for authentication and authorization"""
import datetime as dt
import hmac
from typing import Optional

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPBearer
from jose import JWTError, jwt
from passlib.context import CryptContext

from app.core.config import settings
from app.core.logging import get_logger
from app.schemas.auth import TokenPayload

logger = get_logger(__name__)

bearer_scheme = HTTPBearer()

pwd_context = CryptContext(
    schemes=["pbkdf2_sha256"],  # no 72-byte limit like bcrypt
    deprecated="auto",
)


def hash_password(password: str) -> str:
    """Hash a password using PBKDF2-SHA256"""
    return pwd_context.hash(password)


def verify_password(password: str, hashed: str) -> bool:
    """Verify a password against its hash"""
    return pwd_context.verify(password, hashed)


def _create_token(subject: str, token_type: str, expires_delta: dt.timedelta, role: Optional[str] = None) -> str:
    """Create a JWT token with given subject, type, and expiration"""
    expire = dt.datetime.utcnow() + expires_delta
    to_encode = {"sub": subject, "type": token_type, "exp": expire}
    if role is not None:
        to_encode["role"] = role
    return jwt.encode(to_encode, settings.secret_key, algorithm="HS256")


def create_access_token(subject: str, role: Optional[str] = None) -> str:
    """Create an access token for the given subject (user ID)"""
    return _create_token(
        subject,
        "access",
        dt.timedelta(minutes=settings.access_token_expires_minutes),
        role,
    )


def create_refresh_token(subject: str) -> str:
    """Create a refresh token for the given subject (user ID)"""
    return _create_token(
        subject,
        "refresh",
        dt.timedelta(days=settings.refresh_token_expires_days),
    )


def create_reset_token(subject: str) -> str:
    """Create a password reset token for the given subject (user ID)"""
    return _create_token(
        subject,
        "reset",
        dt.timedelta(minutes=15),
    )


def decode_token(token: str) -> Optional[TokenPayload]:
    """Decode and validate a JWT token"""
    try:
        payload = jwt.decode(token, settings.secret_key, algorithms=["HS256"])
        return TokenPayload(**payload)
    except (JWTError, ValueError):
        return None


def hash_token(token: str) -> str:
    """Create a secure hash of a token for storage"""
    return hmac.new(settings.secret_key.encode(), token.encode(), "sha256").hexdigest()


def _get_access_token_payload(token=Depends(bearer_scheme)) -> TokenPayload:
    """
    Dependency to decode and validate an access token.

    Returns:
        TokenPayload object

    Raises:
        HTTPException: If token is invalid or missing
    """
    credentials_exception = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Could not validate credentials",
        headers={"WWW-Authenticate": "Bearer"},
    )
    token_data = decode_token(token.credentials)
    if token_data is None or token_data.type != "access":
        raise credentials_exception
    return token_data


async def get_current_user(token_data: TokenPayload = Depends(_get_access_token_payload)) -> str:
    """
    Dependency to get the current authenticated user from the access token.

    Returns:
        User ID as string

    Raises:
        HTTPException: If token is invalid or missing
    """
    return token_data.sub


async def get_current_user_role(token_data: TokenPayload = Depends(_get_access_token_payload)) -> str:
    """
    Dependency to get the current user's role from the access token.

    Returns:
        User role as string

    Raises:
        HTTPException: If token is invalid or missing, or role is not present
    """
    if token_data.role is None:
        logger.warning(
            f"Security event: Access token missing role field - User: {token_data.sub}, TokenType: {token_data.type}"
        )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid access token: missing role",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return token_data.role


async def get_current_active_superuser(
    role: str = Depends(get_current_user_role),
) -> str:
    """
    Dependency to ensure the current user is a superuser.

    Returns:
        User role if superuser

    Raises:
        HTTPException: If user is not a superuser
    """
    if role != "superuser":
        logger.warning(f"Unauthorized access attempt to superuser endpoint by user with role: {role}")
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="The user does not have enough privileges",
        )
    return role

