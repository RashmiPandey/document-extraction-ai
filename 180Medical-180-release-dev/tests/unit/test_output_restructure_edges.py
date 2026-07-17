"""Additional branch coverage for output restructuring."""
import pytest

from app.utils.output_restructure import analyze_template_structure


@pytest.mark.unit
class TestAnalyzeTemplateStructureEdges:
    def test_skips_invalid_category_entries(self):
        template = {
            "EmptyList": [],
            "NotAList": "x",
            "NoParameters": [{"isActive": True}],
            "Inactive": [{"isActive": False, "parameters": [{"name": "A"}]}],
        }
        template_type, category_map = analyze_template_structure(template)
        assert template_type == "simple"
        assert category_map == {}

    def test_skips_inactive_parameters(self):
        template = {
            "Only": [
                {
                    "isActive": True,
                    "parameters": [
                        {"name": " Active ", "isActive": True},
                        {"name": "Off", "is_active": False},
                    ],
                }
            ]
        }
        _, category_map = analyze_template_structure(template)
        assert category_map["Only"] == ["Active"]
