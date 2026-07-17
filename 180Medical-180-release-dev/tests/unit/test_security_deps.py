"""Unit tests for security FastAPI dependencies."""
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException

from app.core.security import (
    get_current_active_superuser,
    get_current_user,
    get_current_user_role,
)
from app.schemas.auth import TokenPayload


@pytest.mark.unit
class TestSecurityDependencies:
    @pytest.mark.asyncio
    async def test_get_current_user_returns_sub(self):
        token = TokenPayload(sub="99", type="access", role="user")
        assert await get_current_user(token) == "99"

    @pytest.mark.asyncio
    async def test_get_current_user_role_missing_role(self):
        token = TokenPayload(sub="1", type="access", role=None)
        with pytest.raises(HTTPException) as exc:
            await get_current_user_role(token)
        assert exc.value.status_code == 401

    @pytest.mark.asyncio
    async def test_get_current_active_superuser_forbidden(self):
        with pytest.raises(HTTPException) as exc:
            await get_current_active_superuser(role="user")
        assert exc.value.status_code == 403

    @pytest.mark.asyncio
    async def test_get_current_active_superuser_ok(self):
        assert await get_current_active_superuser(role="superuser") == "superuser"
