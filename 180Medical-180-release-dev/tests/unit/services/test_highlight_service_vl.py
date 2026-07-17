"""Tests for VL highlight service."""
import pytest

from app.services.highlight_service_vl import COORD_GRID, FUZZY_THRESHOLD, HighlightServiceVL


@pytest.mark.unit
class TestHighlightServiceVL:
    def test_constants(self):
        assert COORD_GRID == 999
        assert FUZZY_THRESHOLD == 90

    def test_init(self):
        svc = HighlightServiceVL()
        assert svc.fuzzy_threshold == FUZZY_THRESHOLD

    def test_generate_color_predefined(self):
        svc = HighlightServiceVL()
        assert svc.generate_color_for_field("diagnosis") == (0.0, 0.0, 1.0, 0.3)

    def test_normalize_for_match(self):
        svc = HighlightServiceVL()
        assert svc._normalize_for_match("  Hello, World!  ") == "hello world"
