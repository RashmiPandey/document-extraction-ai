"""Unit tests for color utilities."""
import pytest

from app.utils.color_utils import hex_to_rgba_tuple


@pytest.mark.unit
class TestHexToRgbaTuple:
    def test_valid_hex_with_hash(self):
        assert hex_to_rgba_tuple("#FF8000", 0.5) == pytest.approx((1.0, 128 / 255, 0.0, 0.5))

    def test_valid_hex_without_hash(self):
        assert hex_to_rgba_tuple("00FF00") == pytest.approx((0.0, 1.0, 0.0, 0.4))

    def test_invalid_length_returns_none(self):
        assert hex_to_rgba_tuple("#FFF") is None

    def test_empty_or_non_string_returns_none(self):
        assert hex_to_rgba_tuple("") is None
        assert hex_to_rgba_tuple(None) is None
        assert hex_to_rgba_tuple(123) is None
