"""Unit tests for template ID parsing."""
import pytest

from app.utils.template_selection import ensure_template_ids, parse_template_ids


@pytest.mark.unit
class TestParseTemplateIds:
    def test_none_returns_empty(self):
        assert parse_template_ids(None) == []

    def test_single_int(self):
        assert parse_template_ids(11) == [11]

    def test_comma_separated_string(self):
        assert parse_template_ids("11, 12, 11") == [11, 12]

    def test_json_array_string(self):
        assert parse_template_ids("[11, 12]") == [11, 12]

    def test_list_input(self):
        assert parse_template_ids([11, "12"]) == [11, 12]

    def test_invalid_raises(self):
        with pytest.raises(ValueError, match="Invalid template id"):
            parse_template_ids("abc")

    def test_non_positive_raises(self):
        with pytest.raises(ValueError, match="positive"):
            parse_template_ids(0)


@pytest.mark.unit
class TestEnsureTemplateIds:
    def test_prefers_parsed_list(self):
        assert ensure_template_ids(5, "11,12") == [11, 12]

    def test_falls_back_to_primary(self):
        assert ensure_template_ids(7, None) == [7]

    def test_empty_when_no_primary(self):
        assert ensure_template_ids(None, None) == []

    def test_invalid_bracket_string_raises(self):
        with pytest.raises(ValueError, match="Invalid template id"):
            parse_template_ids("[not-json")

    def test_non_list_non_string_coerced(self):
        assert parse_template_ids(3.0) == [3]
