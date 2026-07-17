"""Tests for Ollama LLM provider."""
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.services.llm.ollama_provider import OllamaLLMService


@pytest.mark.unit
class TestOllamaLLMService:
    def test_provider_name_and_url(self):
        svc = OllamaLLMService(base_url="http://ollama:11434", model="llama3")
        assert svc.get_provider_name() == "ollama"
        assert svc.generate_url == "http://ollama:11434/api/generate"

    @pytest.mark.asyncio
    @patch("app.services.llm.ollama_provider.observability")
    async def test_generate_returns_response_text(self, mock_obs):
        mock_obs.client = None
        mock_obs.get_current_trace_id.return_value = None
        mock_obs.get_session_context.return_value = None

        mock_response = MagicMock()
        mock_response.json.return_value = {
            "response": "ollama output",
            "prompt_eval_count": 1,
            "eval_count": 2,
        }
        mock_response.raise_for_status = MagicMock()

        svc = OllamaLLMService(base_url="http://ollama:11434", model="llama3")
        with patch("httpx.AsyncClient") as mock_client_cls:
            client = AsyncMock()
            client.__aenter__.return_value = client
            client.post = AsyncMock(return_value=mock_response)
            mock_client_cls.return_value = client

            text = await svc.generate("prompt", system_prompt="sys")
            assert text == "ollama output"
