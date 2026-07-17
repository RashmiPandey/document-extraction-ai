"""Service for calling the client's AIDA external APIs.

This service is completely separate from existing endpoints.
You can import and use it from any endpoint or background task
without modifying the existing endpoint files directly.
"""

import json
import re
import time
import uuid
from typing import Any, Dict, List, Optional

import httpx

from app.core.aida_token import (
    _get_cached_token,
    _set_cached_token,
)
from app.core.config import settings
from app.core.logging import get_logger

logger = get_logger(__name__)

# AIDA endpoint paths (from environment variables)
AIDA_LOGIN_PATH = settings.aida_login_path
AIDA_DOCUMENT_STATUS_PATH = settings.aida_document_status_path
AIDA_PROCESS_REPORT_PATH = settings.aida_process_report_path
AIDA_TEMPLATE_SYNC_PATH = settings.aida_template_sync_path


class AIDATemplateNotFoundError(Exception):
    """Exception raised when a template is not found in AIDA system."""
    def __init__(self, template_id: int, message: str = None):
        self.template_id = template_id
        self.message = message or f"Template {template_id} not found in AIDA system"
        super().__init__(self.message)


async def _login_to_aida(client: Optional[httpx.AsyncClient] = None) -> str:
    """
    Login to AIDA API and get JWT token.
    
    Args:
        client: Optional httpx.AsyncClient to reuse
        
    Returns:
        JWT token string
        
    Raises:
        httpx.HTTPError: if the login request fails
    """
    request_id = str(uuid.uuid4())
    start_time = time.time()
    url = f"{settings.aida_base_url}{AIDA_LOGIN_PATH}"
    
    login_payload = {
        "username": settings.aida_auth_username,
        "password": settings.aida_auth_password,
    }
    
    headers = {
        "accept": "application/json",
        "Content-Type": "application/json",
    }
    
    logger.info(
        f"[{request_id}] AIDA login request started. "
        f"URL: {url}, "
        f"SSL verification: {settings.aida_verify_ssl}"
    )
    
    try:
        if client:
            response = await client.post(url, headers=headers, json=login_payload)
            return await _handle_login_response(response, request_id, start_time)
        else:
            async with httpx.AsyncClient(verify=settings.aida_verify_ssl) as new_client:
                response = await new_client.post(url, headers=headers, json=login_payload)
                return await _handle_login_response(response, request_id, start_time)
            
    except httpx.HTTPError as e:
        total_time = time.time() - start_time
        logger.error(
            f"[{request_id}] AIDA login failed with HTTP error. "
            f"Error: {e}, "
            f"Total time: {total_time:.3f}s"
        )
        raise
    except Exception as e:
        total_time = time.time() - start_time
        logger.error(
            f"[{request_id}] AIDA login failed with unexpected error. "
            f"Error: {e}, "
            f"Total time: {total_time:.3f}s"
        )
        raise


async def _handle_login_response(response: httpx.Response, request_id: str, start_time: float) -> str:
    """Helper to handle AIDA login response and cache token."""
    response.raise_for_status()
    result = response.json()
    
    # Log response details (without exposing token)
    response_time = time.time() - start_time
    logger.info(
        f"[{request_id}] AIDA login response received. "
        f"Status: {response.status_code}, "
        f"Response time: {response_time:.3f}s"
    )
    
    # Extract token from response
    token = result.get("access_token") or result.get("token") or result.get("jwt")
    if not token:
        if isinstance(result, str):
            token = result
        else:
            raise ValueError(f"Login response missing token. Response: {result}")
    
    # Extract expiration if available (default to 1 hour)
    expires_in = result.get("expires_in", 3600)
    
    # Cache the token
    _set_cached_token(token, expires_in)
    
    total_time = time.time() - start_time
    logger.info(
        f"[{request_id}] AIDA login completed successfully. "
        f"Token length: {len(token)} characters, "
        f"Expires in: {expires_in} seconds, "
        f"Total time: {total_time:.3f}s"
    )
    
    return token


async def get_aida_auth_header_async(client: Optional[httpx.AsyncClient] = None) -> dict:
    """
    Get Authorization header for AIDA API calls.
    Automatically handles login and token caching.
    
    Args:
        client: Optional httpx.AsyncClient to reuse for login if needed
        
    Returns:
        Dict with Authorization header
    """
    request_id = str(uuid.uuid4())
    start_time = time.time()
    
    logger.debug(f"[{request_id}] AIDA auth header request started")
    
    # Check cache first
    cached_token = _get_cached_token()
    if cached_token:
        cache_time = time.time() - start_time
        logger.debug(
            f"[{request_id}] AIDA auth header from cache. "
            f"Token length: {len(cached_token)} characters, "
            f"Cache lookup time: {cache_time:.3f}s"
        )
        return {"Authorization": f"Bearer {cached_token}"}
    
    # No valid cached token, login to get a new one
    logger.info(f"[{request_id}] No cached AIDA token found, initiating login")
    token = await _login_to_aida(client=client)
    
    total_time = time.time() - start_time
    logger.info(
        f"[{request_id}] AIDA auth header obtained via login. "
        f"Token length: {len(token)} characters, "
        f"Total time: {total_time:.3f}s"
    )
    
    return {"Authorization": f"Bearer {token}"}


async def post_aida_document_status(
    body: Dict[str, Any], 
    client: Optional[httpx.AsyncClient] = None
) -> Dict[str, Any]:
    """
    Call the client's AIDA /api/aida/documentStatus endpoint.
    """
    request_id = str(uuid.uuid4())
    start_time = time.time()
    url = f"{settings.aida_base_url}{AIDA_DOCUMENT_STATUS_PATH}"
    
    # Normalize input and log request summary
    body_dict = body if isinstance(body, dict) else {}
    if "transaction_id" in body_dict and "total_expected_blocks" in body_dict:
        payload_summary = {
            "transaction_id": body_dict.get("transaction_id"),
            "total_expected_blocks": body_dict.get("total_expected_blocks"),
            "received_blocks": body_dict.get("received_blocks"),
            "missing_blocks": body_dict.get("missing_blocks"),
            "total_expected_files": body_dict.get("total_expected_files"),
            "received_files": body_dict.get("received_files"),
            "file_status_counts": {
                "completed": len((body_dict.get("file_status_counts") or {}).get("completed", [])),
                "failed": len((body_dict.get("file_status_counts") or {}).get("failed", [])),
                "in_progress": len((body_dict.get("file_status_counts") or {}).get("in_progress", [])),
            },
            "received_file_ids_count": len(body_dict.get("received_file_ids", []))
        }
    else:
        payload_summary = {
            "file_id": body_dict.get("file", {}).get("file_id"),
            "status": body_dict.get("file", {}).get("status"),
            "document_id": body_dict.get("summary", {}).get("document_id"),
            "error_message": body_dict.get("file", {}).get("error_message"),
        }
    
    logger.info(
        f"[{request_id}] AIDA documentStatus request started. "
        f"URL: {url}, "
        f"Payload summary: {payload_summary}, "
        f"Full payload: {body_dict}"
    )
    
    try:
        # Get auth header dynamically
        auth_header = await get_aida_auth_header_async(client=client)
        
        headers = {
            "accept": "application/json",
            "Content-Type": "application/json",
            **auth_header,
        }
        
        if client:
            response = await client.post(url, headers=headers, json=body)
            return await _handle_post_response(response, request_id, start_time, "documentStatus")
        else:
            async with httpx.AsyncClient(verify=settings.aida_verify_ssl) as new_client:
                response = await new_client.post(url, headers=headers, json=body)
                return await _handle_post_response(response, request_id, start_time, "documentStatus")
            
    except Exception as e:
        total_time = time.time() - start_time
        logger.error(f"[{request_id}] AIDA documentStatus failed: {e} (Time: {total_time:.3f}s)")
        raise


async def post_aida_process_report(
    body: Dict[str, Any], 
    client: Optional[httpx.AsyncClient] = None
) -> Dict[str, Any]:
    """
    Call the client's AIDA /api/aida/processReport endpoint.
    """
    request_id = str(uuid.uuid4())
    start_time = time.time()
    url = f"{settings.aida_base_url}{AIDA_PROCESS_REPORT_PATH}"
    
    payload_summary = {
        "file_id": body.get("file_id") if isinstance(body, dict) else None,
        "transaction_id": body.get("transaction_id") if isinstance(body, dict) else None,
        "document_id": body.get("document_id") if isinstance(body, dict) else None,
        "source": body.get("source") if isinstance(body, dict) else None,
        "success": body.get("success") if isinstance(body, dict) else None,
        "error_message": body.get("error_message") if isinstance(body, dict) else None,
        "final_json": body.get("merged_data") if isinstance(body, dict) else None,
    }
    logger.info(
        f"[{request_id}] AIDA processReport request started. "
        f"URL: {url}, "
        f"Payload summary: {payload_summary}"
    )
    
    try:
        auth_header = await get_aida_auth_header_async(client=client)
        
        headers = {
            "accept": "application/json",
            "Content-Type": "application/json",
            **auth_header,
        }
        
        if client:
            response = await client.post(url, headers=headers, json=body)
            return await _handle_post_response(response, request_id, start_time, "processReport")
        else:
            async with httpx.AsyncClient(verify=settings.aida_verify_ssl) as new_client:
                response = await new_client.post(url, headers=headers, json=body)
                return await _handle_post_response(response, request_id, start_time, "processReport")
            
    except Exception as e:
        total_time = time.time() - start_time
        logger.error(f"[{request_id}] AIDA processReport failed: {e} (Time: {total_time:.3f}s)")
        raise


async def _handle_post_response(
    response: httpx.Response, 
    request_id: str, 
    start_time: float, 
    op_name: str
) -> Dict[str, Any]:
    """Helper to handle AIDA POST responses."""
    response.raise_for_status()
    result = response.json()
    end_time = time.time()
    logger.info(
        f"[{request_id}] AIDA {op_name} request successful. "
        f"Status: {response.status_code}, "
        f"Time: {end_time - start_time:.3f}s, "
        f"Response: {result}"
    )
    return result

async def post_aida_template_sync(body: Dict[str, Any]) -> Dict[str, Any]:
    """
    Call the client's AIDA /api/aida/templates/sync endpoint.

    Args:
        body: JSON-serializable dict to send as the request body.
              Format: {"templates": [{ "id": 0, ... }]}

    Returns:
        Parsed JSON response from the AIDA API.

    Raises:
        httpx.HTTPError: if the HTTP request fails or returns 4xx/5xx.
    """
    request_id = str(uuid.uuid4())
    start_time = time.time()
    url = f"{settings.aida_base_url}{AIDA_TEMPLATE_SYNC_PATH}"
    
    # Log request without sensitive data
    # Extract template info for logging if possible
    templates = body.get("templates", []) if isinstance(body, dict) else []
    template_summary = [
        {
            "id": t.get("id"),
            "name": t.get("name"),
            "isActive": t.get("isActive")
        }
        for t in templates if isinstance(t, dict)
    ]
    logger.info(
        f"[{request_id}] AIDA template sync request started. "
        f"URL: {url}, "
        f"SSL verification: {settings.aida_verify_ssl}, "
        f"Template count: {len(templates)}, "
        f"Templates: {template_summary}"
    )
    
    try:
        # Get auth header dynamically (will login if needed)
        auth_header = await get_aida_auth_header_async()
        
        headers = {
            "accept": "application/json",
            "Content-Type": "application/json",
            **auth_header,
        }
        
        auth_time = time.time() - start_time
        logger.debug(
            f"[{request_id}] AIDA auth header obtained. "
            f"Auth time: {auth_time:.3f}s, "
            f"Headers: {list(headers.keys())}"
        )

        async with httpx.AsyncClient(verify=settings.aida_verify_ssl) as client:
            response = await client.post(url, headers=headers, json=body)
            response.raise_for_status()
            
            result = response.json()
            end_time = time.time()
            logger.info(
                f"[{request_id}] AIDA template sync request successful. "
                f"Status: {response.status_code}, "
                f"Time: {end_time - start_time:.3f}s, "
                f"Response: {result}"
            )
            
            return result
            
    except httpx.HTTPError as e:
        total_time = time.time() - start_time
        
        # Try to capture response body for debugging
        error_detail = str(e)
        response_text = None
        try:
            if hasattr(e, 'response') and e.response is not None:
                response_text = e.response.text
                error_detail = f"{e}, Response body: {response_text}"
        except Exception as e:
            logger.warning(f"[AIDA] Failed to capture response text: {e}")
        
        # Check if this is a "template not found" error (500 with specific message)
        if hasattr(e, 'response') and e.response is not None:
            if e.response.status_code == 500 and response_text:
                # Check if error message indicates template not found
                response_lower = response_text.lower()
                if "not found" in response_lower and "aidaprocesstemplate" in response_lower:
                    # Try to extract template ID from error message first
                    template_id = None
                    # Look for pattern like "AIDAProcessTemplateId 8" or "AIDAProcessTemplateId: 8"
                    match = re.search(r'aidaprocesstemplateid[:\s]+(\d+)', response_lower)
                    if match:
                        template_id = int(match.group(1))
                    else:
                        # Fallback: extract from templates in request
                        template_ids = [t.get("id") for t in templates if isinstance(t, dict) and t.get("id")]
                        if template_ids:
                            template_id = template_ids[0]  # Use first template ID
                    
                    if template_id is not None:
                        logger.warning(
                            f"[{request_id}] AIDA template {template_id} not found in AIDA system. "
                            f"This is expected if the template was deleted or never created in AIDA. "
                            f"Skipping sync for this template. "
                            f"Total time: {total_time:.3f}s"
                        )
                        raise AIDATemplateNotFoundError(template_id, f"Template {template_id} not found in AIDA system")
            
        logger.error(
            f"[{request_id}] AIDA template sync request failed with HTTP error. "
            f"Error: {error_detail}, "
            f"Total time: {total_time:.3f}s"
        )
        raise
    except Exception as e:
        total_time = time.time() - start_time
        logger.error(
            f"[{request_id}] AIDA template sync request failed with unexpected error. "
            f"Error: {e}, "
            f"Total time: {total_time:.3f}s"
        )
        raise
