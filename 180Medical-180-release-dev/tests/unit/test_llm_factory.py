"""Unit tests for LLM service factory."""
from unittest.mock import MagicMock, patch

import pytest

from app.services.llm.factory import LLMServiceFactory, get_llm_service


@pytest.mark.unit
class TestLLMServiceFactory:
    def setup_method(self):
        LLMServiceFactory.reset_singleton()

    def teardown_method(self):
        LLMServiceFactory.reset_singleton()

    @patch("app.services.llm.factory.OllamaLLMService")
    @patch("app.services.llm.factory.observability")
    def test_create_ollama_provider(self, mock_obs, mock_ollama_cls):
        mock_obs.get_current_trace_id.return_value = "trace-1"
        mock_obs.generate_session_id.return_value = "session-1"
        instance = MagicMock()
        instance.validate_config.return_value = True
        mock_ollama_cls.return_value = instance

        service = LLMServiceFactory.create(provider="ollama", base_url="http://x", model="m")
        assert service is instance
        mock_ollama_cls.assert_called_once()

    @patch("app.services.llm.factory.VLLMLLMService")
    @patch("app.services.llm.factory.observability")
    def test_create_vllm_provider(self, mock_obs, mock_vllm_cls):
        mock_obs.get_current_trace_id.return_value = None
        mock_obs.generate_session_id.return_value = "s"
        instance = MagicMock()
        instance.validate_config.return_value = True
        mock_vllm_cls.return_value = instance

        service = LLMServiceFactory.create(provider="vllm")
        assert service is instance

    def test_unsupported_provider_raises(self):
        with pytest.raises(ValueError, match="Unsupported LLM provider"):
            LLMServiceFactory.create(provider="unknown")

    @patch("app.services.llm.factory.OllamaLLMService")
    @patch("app.services.llm.factory.observability")
    def test_invalid_config_raises(self, mock_obs, mock_ollama_cls):
        mock_obs.get_current_trace_id.return_value = None
        mock_obs.generate_session_id.return_value = "s"
        instance = MagicMock()
        instance.validate_config.return_value = False
        mock_ollama_cls.return_value = instance
        with pytest.raises(ValueError, match="Invalid configuration"):
            LLMServiceFactory.create(provider="ollama")

    @patch("app.services.llm.factory.LLMServiceFactory.create")
    def test_get_llm_service_delegates_to_create(self, mock_create):
        mock_create.return_value = MagicMock()
        get_llm_service(provider="ollama")
        mock_create.assert_called_once()

    @patch("app.services.llm.factory.LLMServiceFactory.create")
    def test_singleton_returns_same_instance(self, mock_create):
        mock_create.return_value = MagicMock()
        a = LLMServiceFactory.get_singleton()
        b = LLMServiceFactory.get_singleton()
        assert a is b
        mock_create.assert_called_once()
