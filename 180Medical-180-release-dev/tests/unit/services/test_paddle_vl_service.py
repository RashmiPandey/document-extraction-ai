"""Tests for PaddleOCR VL service."""
from unittest.mock import MagicMock, patch

import pytest

from app.services.paddle_vl_service import COORD_GRID, PaddleVLService


@pytest.mark.unit
class TestPaddleVLService:
    def test_coord_grid_constant(self):
        assert COORD_GRID == 999

    @patch("app.services.paddle_vl_service.OpenAI")
    @patch("app.core.config.settings")
    def test_init_reads_settings(self, mock_settings, mock_openai):
        mock_settings.ocr_dpi = 300
        mock_settings.vl_api_url = "http://vl/v1"
        mock_settings.vl_model_name = "vl-model"
        mock_settings.vl_api_key = "key"
        mock_settings.vl_max_tokens = 4096
        mock_settings.vl_parallel_pages = 2
        mock_settings.ocr_paddle_parallel_pages = 2
        mock_settings.ocr_provider = "paddle_vl"

        svc = PaddleVLService()
        assert svc.dpi == 300
        assert svc.api_url == "http://vl/v1"
        assert svc.model_name == "vl-model"
        mock_openai.assert_called_once()
