"""Smoke tests for all registered medical extraction prompt versions."""
import inspect

import pytest

from app.prompts.registry import PromptRegistry


BASE_KWARGS = {
    "template": {"Diagnosis": "value"},
    "new_pages_text": "Patient has urinary retention.",
    "context_section": "Prior context.",
    "current_page_range": "1-1",
    "total_pages": 1,
    "template_fields_text": "Diagnosis",
    "template_context": "Urology template",
}


@pytest.mark.unit
@pytest.mark.parametrize("version", list(PromptRegistry._versions.keys()))
def test_prompt_version_returns_non_empty_string(version):
    prompt_cls = PromptRegistry._versions[version]
    sig = inspect.signature(prompt_cls.get_prompt)
    kwargs = {k: v for k, v in BASE_KWARGS.items() if k in sig.parameters}
    prompt = prompt_cls().get_prompt(**kwargs)
    assert isinstance(prompt, str)
    assert len(prompt) > 50
