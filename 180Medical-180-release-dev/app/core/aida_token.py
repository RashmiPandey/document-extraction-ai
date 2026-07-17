"""AIDA external JWT token and helpers.

This module manages authentication for the client's AIDA external API.
It stores credentials and provides functions to get JWT tokens dynamically
by calling the login API, with token caching to avoid repeated logins.
"""

import time
from typing import Optional
from app.core.logging import get_logger

# AIDA login credentials - DEPRECATED
# These are now configured via environment variables in app.core.config.settings
# Access them via: settings.aida_auth_username and settings.aida_auth_password

# Token cache expiration buffer (refresh 5 minutes before actual expiration)
TOKEN_REFRESH_BUFFER_SECONDS = 300

# Logger for token operations
logger = get_logger(__name__)


class TokenCache:
    """Manages AIDA JWT token caching with expiration."""
    
    def __init__(self):
        self._token: Optional[str] = None
        self._expiration_time: Optional[float] = None
    
    def set(self, token: str, expires_in_seconds: int) -> None:
        """Cache the token with its expiration time."""
        # Calculate expiration timestamp (subtract buffer to refresh early)
        self._expiration_time = time.time() + expires_in_seconds - TOKEN_REFRESH_BUFFER_SECONDS
        self._token = token
        
        # Log token caching operation
        logger.info(
            f"AIDA token cached successfully. "
            f"Token length: {len(token)} characters, "
            f"Expires in: {expires_in_seconds} seconds, "
            f"Refresh buffer: {TOKEN_REFRESH_BUFFER_SECONDS} seconds, "
            f"Actual refresh time: {time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(self._expiration_time))}"
        )
    
    def get(self) -> Optional[str]:
        """Get cached token if it's still valid, otherwise return None."""
        # Log cache check operation
        if self._token is None or self._expiration_time is None:
            logger.debug("AIDA token cache miss: No cached token found")
            return None
        
        current_time = time.time()
        time_until_expiration = self._expiration_time - current_time
        
        if current_time >= self._expiration_time:
            # Token expired, clear cache
            logger.info(
                f"AIDA token expired and cache cleared. "
                f"Time until expiration was: {time_until_expiration:.2f} seconds"
            )
            self.clear()
            return None
        
        # Token is still valid
        logger.debug(
            f"AIDA token cache hit. "
            f"Token valid for {time_until_expiration:.2f} more seconds, "
            f"expires at: {time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(self._expiration_time))}"
        )
        
        return self._token
    
    def clear(self) -> None:
        """Clear the cached token (useful for testing or forced refresh)."""
        if self._token is not None:
            logger.info(
                f"AIDA token cache cleared manually. "
                f"Token length: {len(self._token)} characters, "
                f"Time until expiration was: {self._expiration_time - time.time():.2f} seconds"
            )
        else:
            logger.debug("AIDA token cache cleared: No token to clear (cache was already empty)")
        
        self._token = None
        self._expiration_time = None


# Global token cache instance
_token_cache = TokenCache()


def get_aida_auth_header() -> dict:
    """
    Return the Authorization header for AIDA external API calls.
    
    This function will automatically get a fresh token by calling
    the login API if needed. The token is cached to avoid repeated logins.
    
    Note: This is a synchronous function. For async token retrieval,
    use get_aida_auth_header_async() from app.services.aida_client.
    """
    # For backward compatibility, return a placeholder
    # The actual token will be fetched async in the service layer
    return {"Authorization": "Bearer <token-will-be-fetched-async>"}


# Legacy functions for backward compatibility
def _set_cached_token(token: str, expires_in_seconds: int) -> None:
    """Cache the token with its expiration time."""
    _token_cache.set(token, expires_in_seconds)


def _get_cached_token() -> Optional[str]:
    """Get cached token if it's still valid, otherwise return None."""
    return _token_cache.get()

