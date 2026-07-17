"""Edge-case coverage for template processor."""
from app.utils.template_processor import expand_comma_separated_parameters


def test_expand_skips_non_dict_items_and_invalid_parameters():
    template = {
        "Cat": [
            "plain-string",
            {"parameters": ["not-a-dict", {"name": "OnlyOne"}]},
        ]
    }
    expanded = expand_comma_separated_parameters(template)
    assert expanded["Cat"][0] == "plain-string"
    assert expanded["Cat"][1]["parameters"][-1]["name"] == "OnlyOne"
