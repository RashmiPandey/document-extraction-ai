"""Unit tests for transaction status determination logic."""
import pytest

from app.utils.transaction_status import _determine_transaction_status


def _validation(is_complete: bool = True) -> dict:
    return {"is_complete": is_complete}


@pytest.mark.unit
class TestDetermineTransactionStatus:
    def test_failed_when_any_file_failed(self):
        status = _determine_transaction_status(
            completed_files=2,
            failed_files=1,
            processing_files=0,
            pending_files=0,
            total_files=3,
            expected_total_files=3,
            validation_result=_validation(),
        )
        assert status == "failed"

    def test_processing_when_files_still_processing(self):
        status = _determine_transaction_status(
            completed_files=1,
            failed_files=0,
            processing_files=2,
            pending_files=0,
            total_files=3,
            expected_total_files=3,
            validation_result=_validation(),
        )
        assert status == "processing"

    def test_completed_when_all_files_completed(self):
        status = _determine_transaction_status(
            completed_files=3,
            failed_files=0,
            processing_files=0,
            pending_files=0,
            total_files=3,
            expected_total_files=3,
            validation_result=_validation(),
        )
        assert status == "completed"

    def test_pending_when_all_files_pending(self):
        status = _determine_transaction_status(
            completed_files=0,
            failed_files=0,
            processing_files=0,
            pending_files=3,
            total_files=3,
            expected_total_files=3,
            validation_result=_validation(),
        )
        assert status == "pending"

    def test_processing_for_mixed_completed_and_pending(self):
        status = _determine_transaction_status(
            completed_files=1,
            failed_files=0,
            processing_files=0,
            pending_files=2,
            total_files=3,
            expected_total_files=3,
            validation_result=_validation(),
        )
        assert status == "processing"

    def test_pending_when_no_files(self):
        status = _determine_transaction_status(
            completed_files=0,
            failed_files=0,
            processing_files=0,
            pending_files=0,
            total_files=0,
            expected_total_files=0,
            validation_result=_validation(),
        )
        assert status == "pending"
