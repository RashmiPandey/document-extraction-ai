"""Unit tests for template DB helpers."""
from unittest.mock import MagicMock

import pytest

from app.utils.template_utils import get_template_name_for_file


@pytest.mark.unit
def test_get_template_name_for_file_found():
    db = MagicMock()
    db.scalar.return_value = "Urology Template"
    file_info = MagicMock(template_id=10)

    assert get_template_name_for_file(db, file_info) == "Urology Template"
    db.scalar.assert_called_once()


@pytest.mark.unit
def test_get_template_name_for_file_missing():
    db = MagicMock()
    db.scalar.return_value = None
    file_info = MagicMock(template_id=99)

    assert get_template_name_for_file(db, file_info) == "Unknown Template"
