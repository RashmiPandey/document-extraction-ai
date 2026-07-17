"""Unit tests for OCR validation helpers."""
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from app.services.ocr_validation import ValidationError, check_ocr_quality, validate_ocr


@pytest.mark.unit
class TestValidateOcr:
    def test_unsupported_mime_type(self):
        file_obj = SimpleNamespace(mime_type="text/plain", file_path="/tmp/x.pdf")
        with pytest.raises(ValidationError, match="Unsupported"):
            validate_ocr(file_obj)

    @patch("app.services.ocr_validation.os.path.exists", return_value=False)
    def test_missing_file(self, _exists):
        file_obj = SimpleNamespace(mime_type="application/pdf", file_path="/missing.pdf")
        with pytest.raises(ValidationError, match="missing"):
            validate_ocr(file_obj)

    @patch("app.services.ocr_validation.get_ocr_service")
    @patch("app.services.ocr_validation.os.path.exists", return_value=True)
    def test_empty_ocr_text(self, _exists, mock_get_ocr):
        mock_get_ocr.return_value.extract_text_from_pdf.return_value = [{"text": "  ", "confidence": 90}]
        file_obj = SimpleNamespace(mime_type="application/pdf", file_path="/tmp/a.pdf")
        with pytest.raises(ValidationError, match="empty text"):
            validate_ocr(file_obj)

    @patch("app.services.ocr_validation.get_ocr_service")
    @patch("app.services.ocr_validation.os.path.exists", return_value=True)
    def test_low_confidence(self, _exists, mock_get_ocr):
        mock_get_ocr.return_value.extract_text_from_pdf.return_value = [
            {"text": "hello", "confidence": 10}
        ]
        file_obj = SimpleNamespace(mime_type="application/pdf", file_path="/tmp/a.pdf")
        with pytest.raises(ValidationError, match="Low OCR confidence"):
            validate_ocr(file_obj)


@pytest.mark.unit
class TestCheckOcrQuality:
    def test_no_pages_fails(self):
        settings = SimpleNamespace(
            ocr_quality_confidence_threshold=60.0,
            ocr_quality_max_low_page_ratio=0.5,
        )
        passed, reason, avg = check_ocr_quality([], settings)
        assert passed is False
        assert "no pages" in reason.lower()

    def test_passes_good_pages(self):
        settings = SimpleNamespace(
            ocr_quality_confidence_threshold=60.0,
            ocr_quality_max_low_page_ratio=0.5,
        )
        pages = [{"page_number": 1, "confidence": 95.0}, {"page_number": 2, "confidence": 90.0}]
        passed, reason, avg = check_ocr_quality(pages, settings)
        assert passed is True
        assert reason == ""
        assert avg == pytest.approx(92.5)

    def test_fails_too_many_low_pages(self):
        settings = SimpleNamespace(
            ocr_quality_confidence_threshold=60.0,
            ocr_quality_max_low_page_ratio=0.3,
        )
        pages = [
            {"page_number": 1, "confidence": 50.0},
            {"page_number": 2, "confidence": 50.0},
            {"page_number": 3, "confidence": 95.0},
            {"page_number": 4, "confidence": 95.0},
        ]
        passed, reason, _ = check_ocr_quality(pages, settings)
        assert passed is False
        assert "max allowed" in reason

    def test_fails_low_average(self):
        settings = SimpleNamespace(
            ocr_quality_confidence_threshold=80.0,
            ocr_quality_max_low_page_ratio=0.5,
        )
        pages = [{"page_number": 1, "confidence": 50.0}]
        passed, reason, _ = check_ocr_quality(pages, settings)
        assert passed is False
        assert "below" in reason
