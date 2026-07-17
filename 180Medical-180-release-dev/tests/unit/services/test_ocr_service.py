"""Tests for Tesseract OCR service."""
from unittest.mock import MagicMock, patch

import pytest
from PIL import Image

from app.services.ocr_service import OCRService


@pytest.mark.unit
class TestOCRServiceHelpers:
    def test_calculate_average_confidence(self):
        data = {"conf": ["90", "80", "-1", "invalid", "70"]}
        avg = OCRService._calculate_average_confidence(data)
        assert avg == pytest.approx(80.0)

    def test_calculate_average_confidence_empty(self):
        assert OCRService._calculate_average_confidence({"conf": []}) == 0.0

    @patch("app.core.config.settings")
    @patch("app.services.ocr_service.multiprocessing.cpu_count", return_value=4)
    def test_init_sets_workers(self, _cpu, mock_settings):
        mock_settings.ocr_omp_thread_limit = 1
        mock_settings.ocr_dpi = 200
        mock_settings.ocr_max_workers = 4
        svc = OCRService()
        assert svc.max_workers >= 1
        assert svc.dpi == 200

    @patch("app.services.ocr_service.OCRService._extract_tesseract_page_data")
    def test_get_page_confidence(self, mock_extract):
        mock_extract.return_value = (Image.new("RGB", (10, 10)), {"conf": ["95", "85"]})
        svc = OCRService()
        assert svc.get_page_confidence(Image.new("RGB", (10, 10))) == pytest.approx(90.0)

    @patch("app.core.config.settings")
    def test_extract_text_from_pdf_missing_file(self, cfg):
        cfg.ocr_omp_thread_limit = 1
        cfg.ocr_dpi = 200
        cfg.ocr_max_workers = 2
        svc = OCRService()
        with pytest.raises(FileNotFoundError):
            svc.extract_text_from_pdf("/path/does/not/exist.pdf")
