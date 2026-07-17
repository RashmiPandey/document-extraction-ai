"""API tests for global exception handlers."""
import pytest

from app.core.exceptions import NotFoundError


@pytest.mark.api
class TestExceptionHandlers:
    def test_validation_error_returns_400(self, client):
        response = client.post(
            "/api/v1/auth/login",
            json={"email": "not-an-email", "password": "x"},
        )
        assert response.status_code == 400
        assert "detail" in response.json()

    def test_app_exception_handler(self, app, client):
        from app.main import app as fastapi_app

        @fastapi_app.get("/test-not-found", include_in_schema=False)
        async def _raise_not_found():
            raise NotFoundError("Item missing")

        response = client.get("/test-not-found")
        assert response.status_code == 404
        assert response.json()["detail"] == "Item missing"
