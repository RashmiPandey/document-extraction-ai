"""Unit tests for text normalization."""
import pytest

from app.utils.text_utils import normalize_text_for_matching


@pytest.mark.unit
class TestNormalizeTextForMatching:
    def test_empty_string(self):
        assert normalize_text_for_matching("") == ""

    def test_lowercase_and_whitespace(self):
        assert normalize_text_for_matching("  Hello   World  ") == "hello world"

    def test_html_entities(self):
        assert normalize_text_for_matching("a &gt; b") == "a b"

    def test_punctuation_removed(self):
        assert normalize_text_for_matching("Dr. Smith, MD.") == "dr smith md"

    def test_unicode_nfkc(self):
        # Fullwidth digits normalize under NFKC
        result = normalize_text_for_matching("１２３")
        assert "123" in result.replace(" ", "")
