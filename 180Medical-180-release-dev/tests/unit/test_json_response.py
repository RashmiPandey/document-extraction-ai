"""Unit tests for LLM JSON extraction helpers."""
import json
import pytest

from app.utils.json_response import extract_json_text


@pytest.mark.unit
class TestExtractJsonText:
    def test_plain_json_object(self):
        raw = '{"name": "patient", "age": 30}'
        assert json.loads(extract_json_text(raw)) == {"name": "patient", "age": 30}

    def test_json_in_markdown_fence(self):
        raw = 'Here is the result:\n```json\n{"ok": true}\n```\nThanks.'
        assert json.loads(extract_json_text(raw)) == {"ok": True}

    def test_json_in_generic_fence(self):
        raw = '```\n{"status": "done"}\n```'
        assert json.loads(extract_json_text(raw)) == {"status": "done"}

    def test_json_with_surrounding_prose(self):
        raw = 'Analysis complete. {"count": 2} End of response.'
        assert json.loads(extract_json_text(raw)) == {"count": 2}

    def test_empty_string_returns_empty(self):
        assert extract_json_text("") == ""

    def test_none_coerced_to_empty(self):
        assert extract_json_text(None) == ""
