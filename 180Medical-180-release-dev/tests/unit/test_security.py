"""Unit tests for JWT and password security helpers."""
import pytest
from jose import jwt

from app.core.security import (
    create_access_token,
    create_refresh_token,
    decode_token,
    hash_password,
    hash_token,
    verify_password,
)


@pytest.mark.unit
class TestPasswordHashing:
    def test_hash_and_verify_password(self):
        hashed = hash_password("MySecurePass1!")
        assert hashed != "MySecurePass1!"
        assert verify_password("MySecurePass1!", hashed) is True
        assert verify_password("WrongPass1!", hashed) is False


@pytest.mark.unit
class TestJwtTokens:
    def test_create_and_decode_access_token(self):
        token = create_access_token("user-123", role="admin")
        payload = decode_token(token)
        assert payload is not None
        assert payload.sub == "user-123"
        assert payload.type == "access"
        assert payload.role == "admin"

    def test_create_and_decode_refresh_token(self):
        token = create_refresh_token("user-456")
        payload = decode_token(token)
        assert payload is not None
        assert payload.sub == "user-456"
        assert payload.type == "refresh"

    def test_decode_invalid_token_returns_none(self):
        assert decode_token("not-a-valid-jwt") is None

    def test_decode_tampered_token_returns_none(self):
        token = create_access_token("user-789")
        tampered = token[:-4] + "xxxx"
        assert decode_token(tampered) is None

    def test_access_token_uses_hs256(self):
        token = create_access_token("user-abc")
        header = jwt.get_unverified_header(token)
        assert header["alg"] == "HS256"


@pytest.mark.unit
class TestTokenHashing:
    def test_hash_token_is_deterministic(self):
        assert hash_token("same-token") == hash_token("same-token")

    def test_hash_token_differs_for_different_tokens(self):
        assert hash_token("token-a") != hash_token("token-b")
