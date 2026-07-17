"""Unit tests for AIDA token cache."""
import time
from unittest.mock import patch

import pytest

from app.core.aida_token import TokenCache, get_aida_auth_header


@pytest.mark.unit
class TestTokenCache:
    def test_set_and_get_valid_token(self):
        cache = TokenCache()
        cache.set("token-abc", expires_in_seconds=3600)
        assert cache.get() == "token-abc"

    def test_expired_token_returns_none(self):
        cache = TokenCache()
        with patch("app.core.aida_token.time") as mock_time:
            mock_time.time.side_effect = [1000.0, 1000.0, 4000.0]
            cache.set("expired", expires_in_seconds=60)
            assert cache.get() is None

    def test_clear(self):
        cache = TokenCache()
        cache.set("t", expires_in_seconds=600)
        cache.clear()
        assert cache.get() is None

    def test_get_aida_auth_header_placeholder(self):
        assert get_aida_auth_header()["Authorization"].startswith("Bearer")
