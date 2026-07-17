"""Tests for Llama / base LLM service."""
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.services.llama_service import LlamaService, estimate_tokens


@pytest.mark.unit
class TestEstimateTokens:
    def test_estimate_tokens(self):
        assert estimate_tokens("abcd") == 1
        assert estimate_tokens("") == 0


@pytest.mark.unit
class TestLlamaService:
    def test_init_defaults(self):
        with patch("app.services.llama_service.settings") as cfg:
            cfg.llm_base_url = "http://llm:11434"
            cfg.llm_model = "test-model"
            svc = LlamaService()
            assert svc.base_url == "http://llm:11434"
            assert svc.model == "test-model"
            assert svc.get_provider_name() == "llama"

    @pytest.mark.asyncio
    @patch("app.services.llama_service.observability")
    async def test_generate_success(self, mock_obs):
        mock_obs.client = None
        mock_obs.get_current_trace_id.return_value = None
        mock_obs.get_session_context.return_value = None

        mock_response = MagicMock()
        mock_response.json.return_value = {
            "response": "  generated text  ",
            "prompt_eval_count": 10,
            "eval_count": 5,
        }
        mock_response.raise_for_status = MagicMock()

        with patch("app.services.llama_service.settings") as cfg:
            cfg.llm_base_url = "http://llm:11434"
            cfg.llm_model = "m"
            svc = LlamaService()

            with patch("httpx.AsyncClient") as mock_client_cls:
                client = AsyncMock()
                client.__aenter__.return_value = client
                client.post = AsyncMock(return_value=mock_response)
                mock_client_cls.return_value = client

                result = await svc.generate("Hello")
                assert result == "generated text"
