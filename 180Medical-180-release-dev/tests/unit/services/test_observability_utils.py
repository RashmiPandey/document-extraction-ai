"""Tests for observability utility functions."""
import pytest

from app.services import observability as obs_module


@pytest.mark.unit
class TestObservabilityUtilities:
    def test_generate_session_id(self):
        sid = obs_module.generate_session_id()
        assert isinstance(sid, str)
        assert len(sid) > 10

    def test_trace_id_context(self):
        obs_module.set_trace_id("trace-abc")
        assert obs_module.get_current_trace_id() == "trace-abc"

    def test_session_context_manager(self):
        with obs_module.observability.session_context("session-123"):
            assert obs_module.get_session_context() == "session-123"

    def test_record_error_without_client_does_not_raise(self):
        original = obs_module.observability.client
        obs_module.observability.client = None
        try:
            obs_module.record_error("test", "UnitTest", "message")
        finally:
            obs_module.observability.client = original

    def test_get_trace_url_without_client(self):
        original = obs_module.observability.client
        obs_module.observability.client = None
        try:
            assert obs_module.get_trace_url("trace-id") is None
        finally:
            obs_module.observability.client = original

    @pytest.mark.asyncio
    async def test_trace_endpoint_decorator_passes_through(self):
        @obs_module.trace_endpoint("test_op")
        async def sample(x: int) -> int:
            return x + 1

        assert await sample(2) == 3
