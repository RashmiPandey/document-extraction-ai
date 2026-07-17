"""API tests for public health and root endpoints."""
import pytest


@pytest.mark.api
class TestPublicEndpoints:
    def test_root_returns_api_info(self, client):
        response = client.get("/")
        assert response.status_code == 200
        body = response.json()
        assert body["message"] == "180Medical API"
        assert body["status"] == "running"
        assert "docs" in body

    def test_health_check(self, client):
        response = client.get("/health")
        assert response.status_code == 200
        body = response.json()
        assert body["status"] == "healthy"
        assert body["version"] == "1.0.0"

    def test_legacy_authentik_login_redirect(self, client):
        response = client.get("/auth/login", follow_redirects=False)
        assert response.status_code == 307
        assert response.headers["location"].startswith("/api/v1/auth/login")

    def test_legacy_authentik_callback_redirect(self, client):
        response = client.get(
            "/auth/callback?code=abc&state=xyz",
            follow_redirects=False,
        )
        assert response.status_code == 302
        assert "/api/v1/auth/callback" in response.headers["location"]
        assert "code=abc" in response.headers["location"]
