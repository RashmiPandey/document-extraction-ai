"""Unit tests for OCR service factory."""
from unittest.mock import MagicMock, patch

import pytest

import app.services.ocr_factory as ocr_factory_module


@pytest.mark.unit
class TestOcrFactory:
    def setup_method(self):
        ocr_factory_module._ocr_service_instance = None

    def teardown_method(self):
        ocr_factory_module._ocr_service_instance = None

    @patch("app.services.ocr_service.OCRService")
    def test_tesseract_singleton(self, mock_ocr_cls):
        mock_ocr_cls.return_value = MagicMock(name="tesseract")
        with patch("app.core.config.settings") as cfg:
            cfg.ocr_provider = "tesseract"
            first = ocr_factory_module.get_ocr_service()
            second = ocr_factory_module.get_ocr_service()
            assert first is second
            mock_ocr_cls.assert_called_once()
