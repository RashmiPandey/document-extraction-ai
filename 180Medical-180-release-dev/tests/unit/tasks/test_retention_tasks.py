"""Unit tests for extraction retention cleanup."""

import os
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

# Ensure required settings are available before importing application modules.
os.environ.setdefault("AIDA_AUTH_PASSWORD", "test-password")

from app.core.config import _coerce_optional_int
from app.tasks import retention_tasks


@pytest.mark.unit
class TestRetentionConfigHelpers:
    def test_blank_string_becomes_none(self):
        assert _coerce_optional_int("   ") is None

    def test_numeric_string_is_parsed(self):
        assert _coerce_optional_int("90") == 90

    def test_negative_value_is_rejected(self):
        with pytest.raises(ValueError, match="greater than or equal to 0"):
            _coerce_optional_int("-1")


@pytest.mark.unit
class TestRetentionTaskHelpers:
    def test_retention_cutoff_uses_days(self):
        reference = datetime(2026, 6, 3, 12, 0, tzinfo=timezone.utc)
        cutoff = retention_tasks._get_retention_cutoff(retention_days=20, now=reference)
        assert cutoff == datetime(2026, 5, 14, 12, 0, tzinfo=timezone.utc)

    def test_purge_expired_files_processes_multiple_batches(self, monkeypatch):
        session = MagicMock()
        responses = [[1, 2], [3], []]
        deleted_batches = []

        def fake_get_expired_file_ids(*_args, **_kwargs):
            return responses.pop(0)

        def fake_delete_file_batch(_session, file_ids):
            deleted_batches.append(list(file_ids))
            return len(file_ids)

        monkeypatch.setattr(retention_tasks, "_get_expired_file_ids", fake_get_expired_file_ids)
        monkeypatch.setattr(retention_tasks, "_delete_file_batch", fake_delete_file_batch)

        deleted_files, batches_processed = retention_tasks._purge_expired_files(
            session=session,
            cutoff=datetime(2026, 6, 1, tzinfo=timezone.utc),
            batch_size=2,
        )

        assert deleted_files == 3
        assert batches_processed == 2
        assert deleted_batches == [[1, 2], [3]]

    def test_cleanup_task_skips_when_disabled(self, monkeypatch):
        fake_settings = SimpleNamespace(extraction_retention_days=None)
        session_factory = MagicMock()

        monkeypatch.setattr(retention_tasks, "settings", fake_settings)
        monkeypatch.setattr(retention_tasks, "SessionLocal", session_factory)

        result = retention_tasks.cleanup_expired_extraction_data_task()

        assert result == {
            "status": "disabled",
            "retention_days": None,
            "deleted_files": 0,
            "batches_processed": 0,
        }
        session_factory.assert_not_called()
