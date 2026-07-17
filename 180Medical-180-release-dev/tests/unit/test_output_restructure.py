"""Unit tests for output restructuring."""
import pytest

from app.utils.output_restructure import (
    analyze_template_structure,
    build_structured_output,
    restructure_to_document_output,
    restructure_to_template_format,
)


SIMPLE_TEMPLATE = {
    "Medical Necessity": [
        {
            "isActive": True,
            "parameters": [{"name": "Diagnosis"}, {"name": "Frequency"}],
        }
    ]
}

CHECKLIST_TEMPLATE = {
    "Diagnosis": [
        {"isActive": True, "parameters": [{"name": "Retention"}, {"name": "Incontinence"}]}
    ],
    "Frequency": [
        {"isActive": True, "parameters": [{"name": "Daily"}, {"name": "Weekly"}]}
    ],
}


@pytest.mark.unit
class TestOutputRestructure:
    def test_simple_template_stays_flat(self):
        flat = {"Diagnosis": "A", "Frequency": "B"}
        result = restructure_to_template_format(flat, SIMPLE_TEMPLATE)
        assert result == flat

    def test_checklist_template_becomes_structured(self):
        flat = {"Retention": "Yes", "Incontinence": "", "Daily": "", "Weekly": "Yes"}
        result = restructure_to_template_format(flat, CHECKLIST_TEMPLATE)
        assert "Diagnosis" in result
        assert result["Diagnosis"]["parameters"][0]["value"] == "Yes"

    def test_analyze_template_structure_simple(self):
        template_type, category_map = analyze_template_structure(SIMPLE_TEMPLATE)
        assert template_type == "simple"
        assert "Medical Necessity" in category_map

    def test_analyze_template_structure_checklist(self):
        template_type, _ = analyze_template_structure(CHECKLIST_TEMPLATE)
        assert template_type == "checklist"

    def test_build_structured_output_defaults_missing_values(self):
        structured = build_structured_output({"Retention": "Yes"}, {"Diagnosis": ["Retention", "Missing"]})
        values = {p["name"]: p["value"] for p in structured["Diagnosis"]["parameters"]}
        assert values["Retention"] == "Yes"
        assert values["Missing"] == ""

    def test_restructure_to_document_output(self):
        doc = restructure_to_document_output(
            {"Diagnosis": ["x"]},
            file_id=1,
            document_id="DOC",
            transaction_id="TXN",
            template_id=10,
        )
        assert doc["file_id"] == 1
        assert doc["document_output"] == {"Diagnosis": ["x"]}

    def test_unknown_template_returns_flat(self):
        assert restructure_to_template_format({"a": "1"}, {}) == {"a": "1"}
