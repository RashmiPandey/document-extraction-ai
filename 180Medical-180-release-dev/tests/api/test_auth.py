"""API tests for authentication endpoints."""
import asyncio
from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.core import security
from app.db.models import User, UserRole


def _make_user(**overrides):
    user = User(
        id=1,
        first_name="Test",
        last_name="User",
        email="test@example.com",
        hashed_password=security.hash_password("SecurePass1!"),
        role=UserRole.user,
        created_at=datetime.now(timezone.utc),
    )
    for key, value in overrides.items():
        setattr(user, key, value)
    return user


def _consume_asyncio_create_task(coro):
    """Close coroutines passed to asyncio.create_task so tests do not warn."""
    if asyncio.iscoroutine(coro):
        coro.close()
    return MagicMock()


@pytest.mark.api
class TestAuthEndpoints:
    def test_signup_duplicate_email(self, client_with_db):
        client, session = client_with_db
        session.scalar = AsyncMock(return_value=_make_user())

        response = client.post(
            "/api/v1/auth/signup",
            json={
                "first_name": "A",
                "last_name": "B",
                "email": "test@example.com",
                "password": "SecurePass1!",
            },
        )
        assert response.status_code == 400
        assert "already exists" in response.json()["detail"].lower()

    @patch(
        "app.api.v1.endpoints.auth.asyncio.create_task",
        side_effect=_consume_asyncio_create_task,
    )
    def test_signup_success(self, _create_task, client_with_db):
        client, session = client_with_db
        session.scalar = AsyncMock(return_value=None)

        async def _refresh(obj):
            obj.id = 42
            obj.created_at = datetime.now(timezone.utc)
            if obj.role is None:
                obj.role = UserRole.user

        session.refresh.side_effect = _refresh

        response = client.post(
            "/api/v1/auth/signup",
            json={
                "first_name": "New",
                "last_name": "User",
                "email": "new@example.com",
                "password": "SecurePass1!",
            },
        )
        assert response.status_code == 201
        assert response.json()["email"] == "new@example.com"
        session.commit.assert_awaited()

    def test_login_invalid_credentials(self, client_with_db):
        client, session = client_with_db
        session.scalar = AsyncMock(return_value=None)

        response = client.post(
            "/api/v1/auth/login",
            json={"email": "test@example.com", "password": "WrongPass1!"},
        )
        assert response.status_code == 401

    def test_login_success(self, client_with_db):
        client, session = client_with_db
        user = _make_user()
        session.scalar = AsyncMock(return_value=user)

        response = client.post(
            "/api/v1/auth/login",
            json={"email": "test@example.com", "password": "SecurePass1!"},
        )
        assert response.status_code == 200
        body = response.json()
        assert "access_token" in body
        assert body["first_name"] == "Test"

    def test_refresh_invalid_token(self, client_with_db):
        client, _ = client_with_db
        response = client.post(
            "/api/v1/auth/refresh",
            json={"refresh_token": "invalid-token"},
        )
        assert response.status_code == 401

    def test_refresh_success(self, client_with_db):
        client, session = client_with_db
        user = _make_user()
        session.scalar = AsyncMock(return_value=user)
        refresh = security.create_refresh_token(str(user.id))

        response = client.post("/api/v1/auth/refresh", json={"refresh_token": refresh})
        assert response.status_code == 200
        assert "access_token" in response.json()

    def test_reset_request_unknown_email(self, client_with_db):
        client, session = client_with_db
        session.scalar = AsyncMock(return_value=None)

        response = client.post(
            "/api/v1/auth/reset-request",
            json={"email": "missing@example.com"},
        )
        assert response.status_code == 400

    def test_reset_request_success(self, client_with_db):
        client, session = client_with_db
        session.scalar = AsyncMock(return_value=_make_user())

        response = client.post(
            "/api/v1/auth/reset-request",
            json={"email": "test@example.com"},
        )
        assert response.status_code == 200

    def test_reset_password_invalid_token(self, client_with_db):
        client, _ = client_with_db
        response = client.post(
            "/api/v1/auth/reset-password",
            json={"reset_token": "bad", "new_password": "NewSecure1!"},
        )
        assert response.status_code == 400
