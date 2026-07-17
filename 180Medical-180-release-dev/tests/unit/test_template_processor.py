"""Unit tests for template parameter expansion."""
import pytest

from app.utils.template_processor import (
    expand_comma_separated_parameters,
    is_comma_separated_parameter,
    split_parameter_name,
)


@pytest.mark.unit
class TestTemplateProcessor:
    def test_split_parameter_name_single(self):
        assert split_parameter_name("Single") == ["Single"]

    def test_split_parameter_name_multiple(self):
        assert split_parameter_name("QID, TID, FID") == ["QID", "TID", "FID"]

    def test_is_comma_separated_parameter(self):
        assert is_comma_separated_parameter("a, b") is True
        assert is_comma_separated_parameter("solo") is False

    def test_expand_comma_separated_parameters(self):
        template = {
            "Frequency": [
                {
                    "parameters": [{"name": "QID, TID", "isActive": True}],
                }
            ]
        }
        expanded = expand_comma_separated_parameters(template)
        names = [p["name"] for p in expanded["Frequency"][0]["parameters"]]
        assert names == ["QID", "TID"]

    def test_non_dict_items_preserved(self):
        template = {"Other": "plain"}
        assert expand_comma_separated_parameters(template)["Other"] == "plain"
