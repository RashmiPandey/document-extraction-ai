"""Tests for medical extraction prompts bridge module."""
import pytest

from app.services import medical_extraction_prompts
from app.prompts.registry import get_medical_extraction_prompt as registry_fn


@pytest.mark.unit
def test_bridge_exports_registry_function():
    assert medical_extraction_prompts.get_medical_extraction_prompt is registry_fn
