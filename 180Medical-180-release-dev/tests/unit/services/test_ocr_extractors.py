"""Tests for OCR text extractors."""
import pytest

from app.services.ocr.extractors import get_text_extractor
from app.services.ocr.extractors.line_extractor import LineLevelExtractor, _box_to_bbox
from app.services.ocr.extractors.word_extractor import WordLevelExtractor


@pytest.mark.unit
class TestBoxToBbox:
    def test_rectangle_tuple(self):
        assert _box_to_bbox([0, 0, 100, 50]) == {"x": 0, "y": 0, "width": 100, "height": 50}

    def test_polygon(self):
        bbox = _box_to_bbox([[0, 0], [10, 0], [10, 5], [0, 5]])
        assert bbox["width"] == 10
        assert bbox["height"] == 5

    def test_none_returns_zeros(self):
        assert _box_to_bbox(None) == {"x": 0, "y": 0, "width": 0, "height": 0}


@pytest.mark.unit
class TestGetTextExtractor:
    def test_word_extractor(self):
        ext = get_text_extractor("word")
        assert isinstance(ext, WordLevelExtractor)
        assert ext.requires_return_word_box is True

    def test_line_extractor(self):
        ext = get_text_extractor("line")
        assert isinstance(ext, LineLevelExtractor)
        assert ext.requires_return_word_box is False

    def test_unknown_defaults_to_word(self):
        ext = get_text_extractor("invalid")
        assert isinstance(ext, WordLevelExtractor)


@pytest.mark.unit
class TestLineLevelExtractor:
    def test_extract_from_simple_output(self):
        page = type("Page", (), {
            "dt_polys": [[[0, 0], [50, 0], [50, 10], [0, 10]]],
            "rec_texts": ["Hello world"],
            "rec_scores": [0.95],
        })()
        entries = LineLevelExtractor().extract([page])
        assert len(entries) == 1
        assert entries[0]["text"] == "Hello world"
        assert entries[0]["confidence"] == 95


@pytest.mark.unit
class TestWordLevelExtractor:
    def test_extract_word_level(self):
        page = type("Page", (), {
            "rec_texts": ["Hello"],
            "rec_scores": [0.9],
            "text_word": [["Hello"]],
            "text_word_boxes": [[[0, 0, 40, 12]]],
            "dt_polys": [],
        })()
        entries = WordLevelExtractor().extract([page])
        assert len(entries) == 1
        assert entries[0]["text"] == "Hello"
