"""Tests for AIDA HTTP client (mocked)."""
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest

from app.services.aida_client import (
    AIDATemplateNotFoundError,
    _handle_login_response,
    get_aida_auth_header_async,
    post_aida_document_status,
    post_aida_template_sync,
)


@pytest.mark.unit
class TestAidaLogin:
    @pytest.mark.asyncio
    async def test_handle_login_response_caches_token(self):
        response = MagicMock()
        response.status_code = 200
        response.json.return_value = {"access_token": "jwt-token", "expires_in": 3600}

        with patch("app.services.aida_client._set_cached_token") as mock_cache:
            token = await _handle_login_response(response, "req-1", 0.0)
            assert token == "jwt-token"
            mock_cache.assert_called_once_with("jwt-token", 3600)

    @pytest.mark.asyncio
    async def test_handle_login_missing_token_raises(self):
        response = MagicMock()
        response.status_code = 200
        response.json.return_value = {"error": "no token"}
        response.raise_for_status = MagicMock()

        with pytest.raises(ValueError, match="missing token"):
            await _handle_login_response(response, "req-1", 0.0)

    @pytest.mark.asyncio
    @patch("app.services.aida_client._get_cached_token", return_value="cached-jwt")
    async def test_get_auth_header_uses_cache(self, _cache):
        header = await get_aida_auth_header_async()
        assert header == {"Authorization": "Bearer cached-jwt"}

    @pytest.mark.asyncio
    @patch("app.services.aida_client._login_to_aida", new_callable=AsyncMock, return_value="new-jwt")
    @patch("app.services.aida_client._get_cached_token", return_value=None)
    async def test_get_auth_header_logs_in_when_cache_empty(self, _cache, _login):
        header = await get_aida_auth_header_async()
        assert header == {"Authorization": "Bearer new-jwt"}


@pytest.mark.unit
class TestAidaPostEndpoints:
    @pytest.mark.asyncio
    @patch("app.services.aida_client.get_aida_auth_header_async", new_callable=AsyncMock)
    @patch("app.services.aida_client._handle_post_response", new_callable=AsyncMock)
    async def test_post_document_status(self, mock_handle, mock_auth):
        mock_auth.return_value = {"Authorization": "Bearer x"}
        mock_handle.return_value = {"ok": True}

        client = AsyncMock()
        client.post = AsyncMock(return_value=MagicMock())
        result = await post_aida_document_status({"file": {"file_id": 1}}, client=client)
        assert result == {"ok": True}
        client.post.assert_awaited_once()

    @pytest.mark.asyncio
    @patch("app.services.aida_client.get_aida_auth_header_async", new_callable=AsyncMock)
    async def test_template_sync_raises_template_not_found(self, mock_auth):
        mock_auth.return_value = {"Authorization": "Bearer x"}

        response = MagicMock()
        response.status_code = 500
        response.text = "AIDAProcessTemplateId 8 not found in database"

        http_error = httpx.HTTPStatusError(
            "error", request=MagicMock(), response=response
        )

        with patch("app.services.aida_client.httpx.AsyncClient") as mock_client_cls:
            instance = AsyncMock()
            instance.__aenter__.return_value = instance
            instance.post = AsyncMock(side_effect=http_error)
            mock_client_cls.return_value = instance

            with pytest.raises(AIDATemplateNotFoundError) as exc:
                await post_aida_template_sync({"templates": [{"id": 8}]})
            assert exc.value.template_id == 8
