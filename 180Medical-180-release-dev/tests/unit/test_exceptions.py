"""Unit tests for custom application exceptions."""
import pytest

from app.core.exceptions import (
    AgentError,
    AppException,
    AuthenticationError,
    AuthorizationError,
    NotFoundError,
    ProcessingError,
    ValidationError,
)


@pytest.mark.unit
class TestAppExceptions:
    def test_base_exception_fields(self):
        exc = AppException("Something failed", status_code=418, details={"key": "val"})
        assert exc.message == "Something failed"
        assert exc.status_code == 418
        assert exc.details == {"key": "val"}

    @pytest.mark.parametrize(
        "exc_cls,expected_status,default_message",
        [
            (AuthenticationError, 401, "Authentication failed"),
            (AuthorizationError, 403, "Insufficient permissions"),
            (NotFoundError, 404, "Resource not found"),
            (ValidationError, 422, "Validation failed"),
            (ProcessingError, 500, "Processing failed"),
        ],
    )
    def test_specialized_exceptions(self, exc_cls, expected_status, default_message):
        exc = exc_cls()
        assert exc.status_code == expected_status
        assert exc.message == default_message

    def test_agent_error_includes_agent_name(self):
        exc = AgentError("ocr", "timeout")
        assert "ocr" in exc.message
        assert exc.status_code == 500
