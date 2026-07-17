"""Tests for PDF highlight service."""
import pytest

from app.services.highlight_service import HighlightService


@pytest.mark.unit
class TestHighlightService:
    def test_init(self):
        svc = HighlightService()
        assert svc.min_similarity == HighlightService.MIN_SIMILARITY

    def test_generate_color_predefined_diagnosis(self):
        svc = HighlightService()
        color = svc.generate_color_for_field("Diagnosis")
        assert color == (0.0, 0.0, 1.0, 0.25)

    def test_generate_color_dynamic_for_unknown_field(self):
        svc = HighlightService()
        color = svc.generate_color_for_field("Custom Medical Field XYZ")
        assert len(color) == 4
        assert all(0.0 <= c <= 1.0 for c in color[:3])
        assert color[3] == 0.25

    def test_generate_color_slug_match(self):
        svc = HighlightService()
        color = svc.generate_color_for_field("catheter_type")
        assert color == (0.0, 0.8, 0.0, 0.25)
