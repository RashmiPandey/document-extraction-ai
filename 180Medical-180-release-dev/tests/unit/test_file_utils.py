"""Unit tests for file utilities."""
import os
from unittest.mock import patch

import pytest

from app.utils import file_utils


@pytest.mark.unit
class TestFileUtils:
    def test_generate_secure_filename_is_uuid(self):
        name = file_utils.generate_secure_filename()
        assert len(name) == 36
        assert name.count("-") == 4

    def test_get_file_extension(self):
        assert file_utils.get_file_extension("Report.PDF") == ".pdf"

    def test_is_allowed_file_type(self):
        assert file_utils.is_allowed_file_type("a.pdf", [".pdf", ".png"]) is True
        assert file_utils.is_allowed_file_type("a.exe", [".pdf"]) is False

    @patch("app.utils.file_utils.datetime")
    def test_get_date_based_path(self, mock_dt):
        mock_dt.now.return_value.strftime.return_value = "2026-05-29"
        assert file_utils.get_date_based_path() == os.path.join("documents", "2026-05-29")

    def test_ensure_directory_exists(self, tmp_path):
        target = tmp_path / "nested" / "dir"
        file_utils.ensure_directory_exists(str(target))
        assert target.is_dir()

    def test_get_file_size_mb(self):
        assert file_utils.get_file_size_mb(1024 * 1024) == pytest.approx(1.0)
