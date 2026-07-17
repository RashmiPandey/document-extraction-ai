"""Unit tests for shared utility helpers."""
import pytest

from app.utils.common import is_item_active


@pytest.mark.unit
class TestIsItemActive:
    def test_camel_case_active(self):
        assert is_item_active({"isActive": True}) is True

    def test_snake_case_inactive(self):
        assert is_item_active({"is_active": False}) is False

    def test_defaults_to_active_when_field_missing(self):
        assert is_item_active({"name": "item"}) is True

    def test_camel_case_takes_precedence(self):
        assert is_item_active({"isActive": True, "is_active": False}) is True
