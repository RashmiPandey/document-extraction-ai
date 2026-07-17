"""
Authentik OIDC SSO endpoints for 180Medical.
"""

from typing import Optional
import secrets
import time

from fastapi import APIRouter, Depends, HTTPException, Query, status, Request
from fastapi.responses import RedirectResponse, JSONResponse
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from jose import jwt, JWTError
import datetime as dt

import app.core.security as security
from app.api.deps import get_session
from app.services.authentik_auth_service import AuthentikAuthService as auth_service
from app.core.config import settings
from app.core.logging import get_logger
from app.db.models import User, UserRole
from app.services.email_service import EmailService

logger = get_logger(__name__)


router = APIRouter(prefix="/auth", tags=["Authentik SSO"])

@router.get("/authentik/login", include_in_schema=False)
async def legacy_authentik_login():
    """Redirect legacy frontend path to new login path."""
    return RedirectResponse(url="/api/v1/auth/login")

STATE_COOKIE_NAME = "authentik_oidc_state"
STATE_COOKIE_MAX_AGE = 1800  # 30 minutes


def _require_authentik_config() -> None:
    missing = [
        name
        for name, val in [
            ("AUTHENTIK_ISSUER_URL", settings.authentik_issuer_url),
            ("AUTHENTIK_CLIENT_ID", settings.authentik_client_id),
            ("AUTHENTIK_CLIENT_SECRET", settings.authentik_client_secret),
        ]
        if not val
    ]
    if missing:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"Authentik SSO is not fully configured. Missing: {', '.join(missing)}",
        )


@router.get("/login", summary="Redirect to Authentik SSO login page")
async def authentik_login():
    """Start the Authentik OIDC flow."""
    _require_authentik_config()

    state = secrets.token_urlsafe(32)
    auth_url = await auth_service.build_authorization_url(state=state)
    
    logger.info("Redirecting user to Authentik login")
    response = RedirectResponse(url=auth_url, status_code=302)
    
    is_https = auth_url.startswith("https") or settings.app_base_url.startswith("https")
    response.set_cookie(
        key=STATE_COOKIE_NAME,
        value=state,
        httponly=True,
        max_age=STATE_COOKIE_MAX_AGE,
        samesite="lax",
        secure=is_https and not settings.debug,
        path="/",   # Must be '/' so the cookie is sent on /auth/callback -> /api/v1/auth/callback redirect
    )
    return response


@router.get("/callback", summary="Handle Authentik callback and issue internal JWT")
async def authentik_callback(
    request: Request,
    code: str = Query(..., description="Authorization code from Authentik"),
    state: str = Query(..., description="CSRF state token"),
    session: AsyncSession = Depends(get_session),
):
    """Complete the Authentik OIDC flow, pre-create JWT, and verify MT2/AIDA access."""
    request_id = secrets.token_urlsafe(8)
    start_time = time.time()

    logger.info(f"[{request_id}] Authentik callback started - code: {code[:10]}..., state: {state[:10]}...")

    try:
        _require_authentik_config()

        # 1. Validate CSRF state
        cookie_state = request.cookies.get(STATE_COOKIE_NAME)
        if not cookie_state or cookie_state != state:
            logger.warning(f"[{request_id}] State mismatch. Expected {cookie_state!r}, got {state!r}")
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Invalid or expired state parameter. Please try logging in again.",
            )

        # 2. Exchange code for tokens
        try:
            logger.info(f"[{request_id}] Exchanging auth code for tokens...")
            tokens = await auth_service.exchange_code_for_tokens(code)
            oidc_access_token = tokens.get("access_token")
            if not oidc_access_token:
                raise ValueError("No access token returned")
            logger.info(f"[{request_id}] Token exchange successful")
        except Exception as exc:
            logger.error(f"[{request_id}] Token exchange failed: {exc}", exc_info=True)
            raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY,
                                detail=f"Auth code exchange failed: {str(exc)}")

        # 3. Get userinfo
        try:
            logger.info(f"[{request_id}] Fetching userinfo from Authentik...")
            id_token = tokens.get("id_token")
            userinfo = await auth_service.get_userinfo(oidc_access_token, id_token=id_token)
            logger.info(f"[{request_id}] Userinfo retrieved - email: {userinfo.get('email', 'N/A')}")
        except Exception as exc:
            logger.error(f"[{request_id}] Userinfo fetch failed: {exc}", exc_info=True)
            raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY,
                                detail=f"Could not retrieve user info: {str(exc)}")

        # 4. Derive identity from Authentik userinfo
        try:
            email, ad_domain, ad_login, sid = auth_service.derive_ad_identity(userinfo)
            first_name = userinfo.get("given_name") or userinfo.get("name", "SSO").split()[0]
            last_name = userinfo.get("family_name") or "User"
            logger.info(f"[{request_id}] Derived Identity: {email} -> {ad_domain}\\{ad_login}")
        except Exception as exc:
            logger.error(f"[{request_id}] Identity derivation failed: {exc}", exc_info=True)
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST,
                                detail=f"Invalid user identity: {str(exc)}")

        # 4.5. MT2/AIDA network login check — FIRST call to get identities/authUserId
        # We call this BEFORE staging the user record so we can use AIDA's authUserId as our internal User.id
        try:
            logger.info(f"[{request_id}] Starting MT2/AIDA network login check (identity fetch)...")
            is_allowed, aida_user = await auth_service.verify_network_login(ad_domain, ad_login)
            
            if not is_allowed or not aida_user:
                logger.warning(f"[{request_id}] MT2/AIDA denied access for {ad_domain}\\{ad_login}")
                raise HTTPException(status_code=status.HTTP_403_FORBIDDEN,
                                    detail="Network login access denied.")
            
            auth_user_id = aida_user.get("authUserId")
            display_name = aida_user.get("displayName")
            # Fallback to Authentik email if AIDA didn't provide one
            email_address = aida_user.get("emailAddress") or email
            
            if not auth_user_id:
                logger.warning(f"[{request_id}] AIDA response missing authUserId for {email}")
                raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                                    detail="Authentication service returned incomplete user data.")
                                    
            logger.info(f"[{request_id}] MT2/AIDA identity verified: authUserId={auth_user_id}, displayName={display_name}")

        except HTTPException:
            raise
        except Exception as exc:
            logger.error(f"[{request_id}] MT2/AIDA identity check failed: {exc}", exc_info=True)
            raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY,
                                detail="Internal authentication service error.")

        # 4.6. Get-or-create the User record in DB
        # We manually set the ID to match authUserId for new users per "id as auth" requirement
        try:
            # Try lookup by ID first (since ID is our auth mapping)
            user = await session.get(User, auth_user_id)
            
            if not user:
                # If not found by ID, check by email as insurance against mapping drift
                user = await session.scalar(select(User).where(User.email == email_address))
                if user:
                    # User exists but with a different ID? 
                    # We stick with the existing record as primary keys are stable.
                    logger.warning(f"[{request_id}] User {email_address} exists with ID {user.id}, expected {auth_user_id}")
            
            is_new_user = user is None
            if is_new_user:
                logger.info(f"[{request_id}] New SSO user — creating record with ID={auth_user_id}")
                raw_password = secrets.token_urlsafe(32)
                logger.info(f"[{request_id}] Generated temporary password for new SSO user {email_address}: {raw_password}")
                user = User(
                    id=auth_user_id, # Manual ID assignment matching AIDA's authUserId
                    first_name=display_name or first_name,
                    last_name=last_name, 
                    email=email_address,
                    hashed_password=security.hash_password(raw_password),
                    role=UserRole.user, # Assign normal user role as requested
                )
                session.add(user)
                
                # Send welcome email with password
                try:
                    await EmailService.send_sso_welcome_email(
                        email=email_address,
                        first_name=display_name or first_name,
                        password=raw_password
                    )
                    logger.info(f"[{request_id}] SSO welcome email sent to {email_address}")
                except Exception as e:
                    logger.error(f"[{request_id}] Failed to send SSO welcome email to {email_address}: {e}")
            else:
                logger.info(f"[{request_id}] Existing user found (ID: {user.id})")
                # Update profile fields while preserving the DB-managed role.
                user.first_name = display_name or user.first_name
                user.email = email_address
                
            
            await session.flush()
        except Exception as exc:
            await session.rollback()
            logger.error(f"[{request_id}] DB user lookup/creation failed: {exc}", exc_info=True)
            raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                                detail="User provisioning error.")

        # 4.7. Create our internal JWT
        internal_access  = security.create_access_token(str(user.id), user.role.value)
        internal_refresh = security.create_refresh_token(str(user.id))
        logger.info(f"[{request_id}] Internal JWT created for user ID {user.id}")

        # 4.8. Register AccessToken with MT2/AIDA (SECOND call)
        try:
            logger.info(f"[{request_id}] Registering JWT with MT2/AIDA...")
            await auth_service.verify_network_login(
                ad_domain, ad_login, access_token=internal_access
            )
        except Exception as exc:
            logger.error(f"[{request_id}] MT2/AIDA JWT registration failed (non-blocking): {exc}")

        # 4.9. Commit user
        try:
            await session.commit()
            await session.refresh(user)
            logger.info(f"[{request_id}] User {user.email} committed successfully (ID: {user.id})")
        except Exception as exc:
            logger.error(f"[{request_id}] DB commit failed: {exc}", exc_info=True)
            raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                                detail="User provisioning commit error.")

        # 5. Embed pre-created tokens in a short-lived partial JWT and redirect to frontend
        try:
            expire = dt.datetime.utcnow() + dt.timedelta(minutes=5)
            to_encode = {
                "sub": email,
                "user_id": str(user.id),
                "access_token": internal_access,
                "refresh_token": internal_refresh,
                "first_name": first_name,
                "last_name": last_name,
                "exp": expire,
                "type": "partial_sso",
            }
            partial_token = jwt.encode(to_encode, settings.secret_key, algorithm="HS256")

            frontend_url = f"{settings.frontend_base_url.rstrip('/')}/sso-callback?state_token={partial_token}"
            logger.info(f"[{request_id}] Redirecting to frontend with pre-created tokens")

            response = RedirectResponse(url=frontend_url)
            response.delete_cookie(STATE_COOKIE_NAME)

            total_time = time.time() - start_time
            logger.info(f"[{request_id}] Authentik callback completed in {total_time:.3f}s")
            return response

        except Exception as exc:
            logger.error(f"[{request_id}] Redirect failed: {exc}", exc_info=True)
            raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                                detail=f"Redirect failed: {str(exc)}")

    except HTTPException:
        raise
    except Exception as exc:
        total_time = time.time() - start_time
        logger.error(f"[{request_id}] Unexpected error in callback: {exc}", exc_info=True)
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                            detail=f"Unexpected error: {str(exc)}")


class FinalizeLoginRequest(BaseModel):
    state_token: str

@router.post("/finalize-login", summary="Finalize login by checking AIDA and issuing tokens")
async def finalize_login(
    req: FinalizeLoginRequest,
    request: Request,
    session: AsyncSession = Depends(get_session)
):
    """Complete the SSO flow after redirect."""
    request_id = secrets.token_urlsafe(8)
    
    partial_token = req.state_token
    if not partial_token:
        logger.warning(f"[{request_id}] Finalize login: Missing state_token")
        return JSONResponse(
            status_code=401, 
            content={"authenticated": False, "error": "missing_sso_state"}
        )
        
    # 1. Verify token
    try:
        payload = jwt.decode(partial_token, settings.secret_key, algorithms=["HS256"])
        if payload.get("type") != "partial_sso":
            raise ValueError("Invalid token type")
        # Validate that pre-created tokens are present (new flow)
        if "access_token" not in payload or "refresh_token" not in payload:
            raise ValueError("Partial JWT missing pre-created tokens")
    except (JWTError, ValueError) as exc:
        logger.warning(f"[{request_id}] SSO token verify failed: {exc}")
        return JSONResponse(
            status_code=401, 
            content={"authenticated": False, "error": "invalid_or_expired_sso_state"}
        )
        
    # 2. Return the pre-created tokens embedded in the partial JWT
    # (User was already provisioned and MT2 was already notified in /auth/callback)
    try:
        internal_access  = payload["access_token"]
        internal_refresh = payload["refresh_token"]
        first_name       = payload.get("first_name", "SSO")
        last_name        = payload.get("last_name", "User")
        logger.info(f"[{request_id}] Returning pre-created tokens for user: {payload['sub']}")

        return JSONResponse(
            content={
                "authenticated": True,
                "access_token": internal_access,
                "refresh_token": internal_refresh,
                "first_name": first_name,
                "last_name": last_name,
            }
        )
    except Exception as exc:
        logger.error(f"[{request_id}] Token extraction from partial JWT failed: {exc}", exc_info=True)
        return JSONResponse(
            status_code=500,
            content={"authenticated": False, "error": "token_extraction_failed"}
        )


@router.get("/logout", summary="Logout redirect")
async def authentik_logout():
    """Logout hint for the frontend."""
    end_session_url = None
    try:
        config = await auth_service.get_oidc_config()
        end_session_url = config.get("end_session_endpoint")
    except Exception as e:
        logger.warning(f"Failed to get authentik end_session_endpoint: {e}")
        pass

    return {
        "message": "Logged out.",
        "authentik_logout_url": end_session_url
    }
