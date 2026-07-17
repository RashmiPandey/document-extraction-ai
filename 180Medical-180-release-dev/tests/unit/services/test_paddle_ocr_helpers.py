"""Tests for PaddleOCR bbox helper functions."""
import pytest

from app.services.paddle_ocr_service import _box_to_bbox, _polygon_to_bbox, _xyxy_to_bbox


@pytest.mark.unit
class TestPaddleBboxHelpers:
    def test_polygon_to_bbox(self):
        poly = [[0, 0], [100, 0], [100, 50], [0, 50]]
        assert _polygon_to_bbox(poly) == {"x": 0, "y": 0, "width": 100, "height": 50}

    def test_xyxy_to_bbox(self):
        assert _xyxy_to_bbox([10, 20, 110, 70]) == {
            "x": 10, "y": 20, "width": 100, "height": 50,
        }

    def test_box_to_bbox_dict_passthrough(self):
        d = {"x": 1, "y": 2, "width": 3, "height": 4}
        assert _box_to_bbox(d) == d

    def test_box_to_bbox_empty(self):
        assert _box_to_bbox(None) == {"x": 0, "y": 0, "width": 0, "height": 0}
