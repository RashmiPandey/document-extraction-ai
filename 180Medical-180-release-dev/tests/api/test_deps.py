"""API tests for FastAPI dependencies."""
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException

from app.api.deps import get_current_db_user, require_superuser
from app.db.models import User, UserRole


@pytest.mark.api
class TestApiDeps:
    @pytest.mark.asyncio
    async def test_get_current_db_user_not_found(self, mock_async_session):
        mock_async_session.scalar = AsyncMock(return_value=None)
        with pytest.raises(HTTPException) as exc:
            await get_current_db_user(user_id="1", session=mock_async_session)
        assert exc.value.status_code == 404

    @pytest.mark.asyncio
    async def test_require_superuser_forbidden(self, mock_async_session):
        user = User(id=1, first_name="A", last_name="B", email="a@b.com",
                    hashed_password="x", role=UserRole.user)
        mock_async_session.scalar = AsyncMock(return_value=user)
        with pytest.raises(HTTPException) as exc:
            await require_superuser(user_id="1", session=mock_async_session)
        assert exc.value.status_code == 403

    @pytest.mark.asyncio
    async def test_require_superuser_success(self, mock_async_session):
        user = User(id=1, first_name="A", last_name="B", email="a@b.com",
                    hashed_password="x", role=UserRole.superuser)
        mock_async_session.scalar = AsyncMock(return_value=user)
        result = await require_superuser(user_id="1", session=mock_async_session)
        assert result.role == UserRole.superuser
