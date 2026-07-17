"""Tests for vLLM provider."""
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.services.llm.vllm_provider import VLLMLLMService


@pytest.mark.unit
class TestVLLMLLMService:
    def test_provider_metadata(self):
        mock_openai_cls = MagicMock()
        with patch("openai.AsyncOpenAI", mock_openai_cls):
            svc = VLLMLLMService(base_url="http://vllm/v1", model="gpt")
            assert svc.get_provider_name() == "vllm"
            assert svc.requires_api_key() is False

    @pytest.mark.asyncio
    @patch("app.services.llm.vllm_provider.observability")
    async def test_generate_uses_openai_client(self, mock_obs):
        mock_obs.client = None
        mock_obs.get_current_trace_id.return_value = None
        mock_obs.get_session_context.return_value = None

        choice = MagicMock()
        choice.message.content = "vllm response"
        completion = MagicMock()
        completion.choices = [choice]
        completion.usage = MagicMock(prompt_tokens=1, completion_tokens=2, total_tokens=3)

        mock_client = AsyncMock()
        mock_client.chat.completions.create = AsyncMock(return_value=completion)
        mock_openai_cls = MagicMock(return_value=mock_client)

        with patch("openai.AsyncOpenAI", mock_openai_cls):
            svc = VLLMLLMService(base_url="http://vllm/v1", model="gpt")
            text = await svc.generate("user prompt", system_prompt="system")
            assert text == "vllm response"

