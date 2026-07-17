"""OCR factory provider branch coverage."""
from unittest.mock import MagicMock, patch

import pytest

import app.services.ocr_factory as ocr_factory_module


@pytest.mark.unit
class TestOcrFactoryProviders:
    def setup_method(self):
        ocr_factory_module._ocr_service_instance = None

    def teardown_method(self):
        ocr_factory_module._ocr_service_instance = None

    @patch("app.services.paddle_ocr_service.PaddleOCRService")
    def test_paddle_provider(self, mock_cls):
        mock_cls.return_value = MagicMock()
        with patch("app.core.config.settings") as cfg:
            cfg.ocr_provider = "paddle"
            svc = ocr_factory_module.get_ocr_service()
            assert svc is mock_cls.return_value

    @patch("app.services.paddle_vl_service.PaddleVLService")
    def test_paddle_vl_provider(self, mock_cls):
        mock_cls.return_value = MagicMock()
        with patch("app.core.config.settings") as cfg:
            cfg.ocr_provider = "paddle_vl"
            ocr_factory_module._ocr_service_instance = None
            svc = ocr_factory_module.get_ocr_service()
            assert svc is mock_cls.return_value
