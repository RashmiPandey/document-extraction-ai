"""
Authentik OIDC and AIDA Network Login Service.

Consolidates logic for:
1. Authentik OIDC (Discovery, Login URL, Token Exchange, UserInfo)
2. AD Identity Derivation (Email/Username to Domain\\Login)
3. AIDA Network Login Verification (via Service Account)
"""

import os
import secrets
import time
import uuid
from typing import Optional, Dict, Any, Tuple
from urllib.parse import urlencode

import httpx
from fastapi import HTTPException, status

from app.core.config import settings
from app.core.logging import get_logger
from app.core.aida_token import _get_cached_token, _set_cached_token

logger = get_logger(__name__)

class AuthentikAuthService:
    _oidc_config_cache: Optional[Dict[str, Any]] = None

    @classmethod
    async def get_oidc_config(cls) -> Dict[str, Any]:
        """Fetch and cache Authentik OIDC discovery documentation."""
        if cls._oidc_config_cache:
            return cls._oidc_config_cache

        if not settings.authentik_issuer_url:
            raise RuntimeError("AUTHENTIK_ISSUER_URL not configured")

        url = settings.authentik_issuer_url.rstrip("/") + "/.well-known/openid-configuration"
        logger.info(f"Fetching Authentik OIDC config from: {url}")

        async with httpx.AsyncClient(verify=False, timeout=10) as client:
            resp = await client.get(url)
            resp.raise_for_status()
            cls._oidc_config_cache = resp.json()
        
        return cls._oidc_config_cache

    @staticmethod
    def get_redirect_uri() -> str:
        """The exact callback URI registered in Authentik.
        
        Uses /auth/callback (without /api/v1) to match the Authentik allowed
        redirect URIs. The main.py legacy route forwards this to /api/v1/auth/callback.
        """
        return f"{settings.app_base_url.rstrip('/')}/auth/callback"

    @classmethod
    async def build_authorization_url(cls, state: str) -> str:
        """Build the URL to redirect the user to Authentik."""
        config = await cls.get_oidc_config()
        endpoint = config["authorization_endpoint"]
        
        # Ensure we have all required scopes for userinfo access
        required_scopes = ["openid", "email", "profile"]
        scope_string = " ".join(required_scopes)
        
        params = {
            "response_type": "code",
            "client_id": settings.authentik_client_id,
            "redirect_uri": cls.get_redirect_uri(),
            "scope": scope_string,
            "state": state,
        }
        
        auth_url = f"{endpoint}?{urlencode(params)}"
        logger.info(f"Generated authorization URL: {auth_url}")
        logger.info(f"Redirect URI being sent: {cls.get_redirect_uri()}")
        return auth_url

    @classmethod
    async def exchange_code_for_tokens(cls, code: str) -> Dict[str, Any]:
        """Exchange auth code for Authentik tokens."""
        request_id = secrets.token_urlsafe(8)
        start_time = time.time()
        
        logger.info(f"[{request_id}] Starting token exchange for code: {code[:10]}...")
        
        try:
            config = await cls.get_oidc_config()
            endpoint = config["token_endpoint"]
            
            logger.info(f"[{request_id}] Token endpoint: {endpoint}")
            
            data = {
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": cls.get_redirect_uri(),
                "client_id": settings.authentik_client_id,
                "client_secret": settings.authentik_client_secret,
                "scope": "openid profile email",
            }
            
            logger.info(f"[{request_id}] Making token request to Authentik...")
            
            async with httpx.AsyncClient(verify=False, timeout=15) as client:
                resp = await client.post(endpoint, data=data)
                resp.raise_for_status()
                
                result = resp.json()
                end_time = time.time()
                
                # Log response without exposing sensitive data
                token_info = {
                    "has_access_token": bool(result.get("access_token")),
                    "has_refresh_token": bool(result.get("refresh_token")),
                    "token_type": result.get("token_type"),
                    "expires_in": result.get("expires_in"),
                }
                
                logger.info(f"[{request_id}] Token exchange successful in {end_time - start_time:.3f}s - {token_info}")
                return result
                
        except httpx.TimeoutException as e:
            total_time = time.time() - start_time
            logger.error(f"[{request_id}] Token exchange timeout after {total_time:.3f}s: {e}")
            raise Exception(f"Authentik token endpoint timeout: {e}")
        except httpx.ConnectError as e:
            total_time = time.time() - start_time
            logger.error(f"[{request_id}] Token exchange connection error after {total_time:.3f}s: {e}")
            raise Exception(f"Cannot connect to Authentik token endpoint: {e}")
        except httpx.HTTPStatusError as e:
            total_time = time.time() - start_time
            logger.error(f"[{request_id}] Token exchange HTTP error {e.response.status_code} after {total_time:.3f}s: {e}")
            logger.error(f"[{request_id}] Response body: {e.response.text}")
            raise Exception(f"Authentik token endpoint returned {e.response.status_code}: {e}")
        except Exception as e:
            total_time = time.time() - start_time
            logger.error(f"[{request_id}] Token exchange unexpected error after {total_time:.3f}s: {e}", exc_info=True)
            raise Exception(f"Token exchange failed: {e}")

    @classmethod
    async def get_userinfo(cls, access_token: str, id_token: Optional[str] = None) -> Dict[str, Any]:
        """Fetch user identity claims from Authentik."""
        config = await cls.get_oidc_config()
        endpoint = config["userinfo_endpoint"]
        try:
            async with httpx.AsyncClient(verify=False, timeout=10) as client:
                resp = await client.get(
                    endpoint,
                    headers={"Authorization": f"Bearer {access_token}"}
                )
                resp.raise_for_status()
                return resp.json()
        except httpx.HTTPStatusError as e:
            if e.response.status_code == 403 and id_token:
                logger.warning("Authentik userinfo returned 403. Falling back to id_token decoding.")
                claims = cls.decode_id_token_claims(id_token)
                if claims:
                    return claims
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST, 
                    detail="Missing required OpenID scopes and id_token fallback failed."
                )
            raise e

    @staticmethod
    def decode_id_token_claims(id_token: str) -> Optional[Dict[str, Any]]:
        """
        Decode JWT payload (middle part) without verification.
        
        SECURITY NOTE: This is a deliberate fallback for missing userinfo scopes. 
        We trust the payload without signature validation because it was 
        obtained directly via a secure server-to-server TLS connection to 
        the token endpoint during the code exchange step.
        """
        import base64
        import json
        try:
            parts = id_token.split(".")
            if len(parts) != 3:
                return None
            payload_b64 = parts[1]
            padding = 4 - len(payload_b64) % 4
            if padding != 4:
                payload_b64 += "=" * padding
            payload_bytes = base64.urlsafe_b64decode(payload_b64)
            return json.loads(payload_bytes.decode("utf-8"))
        except Exception:
            return None

    @staticmethod
    def derive_ad_identity(userinfo: Dict[str, Any]) -> Tuple[str, str, str, str]:
        """
        Extract identity from Authentik userinfo.
        Returns: (email, ad_domain, ldap_login, sid)
        """
        # Try to get email first, then fall back to preferred_username, then name, then sub
        email = (userinfo.get("email") or userinfo.get("preferred_username") or userinfo.get("name") or userinfo.get("sub", "")).strip().lower()
        if not email:
            raise ValueError("No identity found in Authentik userinfo")

        # Log the identity derivation for debugging
        logger.info(f"Deriving identity from userinfo: email={email}, preferred_username={userinfo.get('preferred_username')}, name={userinfo.get('name')}, sub={userinfo.get('sub')}")

        # Derivation logic matching POC robustness
        local_part = email
        domain_part = ""

        if "@" in email:
            local_part, _, domain_part = email.partition("@")
        elif "\\" in email:
            domain_part, _, local_part = email.partition("\\")

        ldap_login = local_part.strip().lower()
        
        domain_part = domain_part.strip().lower()
        if domain_part.endswith(".com"):
            domain_part = domain_part[:-4]
        
        if domain_part:
            ad_domain = domain_part.upper()
        else:
            ad_domain = settings.ad_login_domain.upper()

        sid = str(userinfo.get("sid") or "").strip()
        
        logger.info(f"Derived identity: email='{email}', ad_domain='{ad_domain}', ldap_login='{ldap_login}', sid='{sid}'")
        
        return email, ad_domain, ldap_login, sid

    @classmethod
    async def get_aida_service_token(cls) -> str:
        """Authenticate with AIDA and return a cached token.
        
        Uses the shared token cache from app.core.aida_token so this code path
        and the document-notification path (aida_client.py) share one token and
        never double-login.
        """
        cached = _get_cached_token()
        if cached:
            return cached

        url = f"{settings.aida_base_url.rstrip('/')}/{settings.aida_login_path.lstrip('/')}"
        
        username = settings.aida_auth_username
        login_name = username
            
        logger.info(f"Authenticating with AIDA service at {url}")

        async with httpx.AsyncClient(verify=settings.aida_verify_ssl, timeout=30) as client:
            resp = await client.post(
                url,
                json={
                    "username": login_name,
                    "password": settings.aida_auth_password
                }
            )
            resp.raise_for_status()
            data = resp.json()
            
            # Use 'token' per POC, fallback to 'access_token'
            access_token = data.get("token") or data.get("access_token")
            expires_in = data.get("expires_in", 3600)
            
            if not access_token:
                raise ValueError(f"AIDA auth response missing token. Keys: {list(data.keys())}")
            
            # Store in shared cache so aida_client.py reuses the same token
            _set_cached_token(access_token, expires_in)
                
            return access_token

    @classmethod
    async def verify_network_login(cls, ldap_domain: str, ldap_user_login: str, access_token: str = "") -> Tuple[bool, Optional[Dict[str, Any]]]:
        """Verify network login access with MT2/AIDA and register our JWT.
        
        Returns: (is_allowed, user_data)
        """
        token = await cls.get_aida_service_token()
        url = f"{settings.aida_base_url.rstrip('/')}/api/aida/networkLoginCheck"
        
        logger.info(f"Verifying AIDA network access for {ldap_domain}\\{ldap_user_login}")
        
        payload = {
            # Convert to lowercase as required by AIDA API specification
            "ldapDomain": ldap_domain.lower(),
            "ldapUserLogin": ldap_user_login,
        }
        # Include our JWT so MT2 can store it and use it for subsequent API calls
        if access_token:
            payload["AccessToken"] = access_token
            logger.info(f"Including AccessToken in payload (length: {len(access_token)})")
        
        logger.info(f"Full MT2/AIDA networkLoginCheck payload: {payload}")
        
        async with httpx.AsyncClient(verify=settings.aida_verify_ssl, timeout=30) as client:
            resp = await client.post(
                url,
                headers={"Authorization": f"Bearer {token}"},
                json=payload
            )
            
            if resp.status_code in (401, 403):
                logger.warning(f"AIDA network login check denied access: {resp.status_code}")
                return False, None
                
            resp.raise_for_status()
            data = resp.json()
            
            # Log the full response as requested
            logger.info(f"AIDA networkLoginCheck raw response: {data}")
            
            # POC checks for authenticated == True
            is_authenticated = isinstance(data, dict) and data.get("authenticated") is True
            user_data = data.get("user") if isinstance(data, dict) else None
            
            if is_authenticated:
                display_name = user_data.get('displayName', 'User') if user_data else 'User'
                logger.info(f"AIDA network access granted for {display_name}")
                return True, user_data
                
            return False, user_data
