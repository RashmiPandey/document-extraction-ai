"""Unit tests for prompt registry."""
from unittest.mock import MagicMock, patch

import pytest

from app.prompts.registry import PromptRegistry, get_medical_extraction_prompt


@pytest.mark.unit
class TestPromptRegistry:
    def test_get_known_version_returns_instance(self):
        result = PromptRegistry.get_prompt_class("v2")
        assert hasattr(result, "get_prompt")

    def test_unknown_version_falls_back_to_v2(self):
        with patch("app.prompts.registry.logger"):
            result = PromptRegistry.get_prompt_class("not-real")
        assert hasattr(result, "get_prompt")

    @patch("app.prompts.registry.PromptRegistry.get_prompt_class")
    def test_facade_delegates(self, mock_get_class):
        strategy = MagicMock()
        strategy.get_prompt.return_value = "facade-prompt"
        mock_get_class.return_value = strategy

        out = get_medical_extraction_prompt(
            template={"Field": "x"},
            new_pages_text="page",
            context_section="ctx",
            current_page_range="1-1",
            total_pages=1,
            template_fields_text="Field",
        )
        assert out == "facade-prompt"
        strategy.get_prompt.assert_called_once()
