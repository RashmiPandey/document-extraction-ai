"""Tests for Authentik auth service."""
import base64
import json
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.services.authentik_auth_service import AuthentikAuthService


@pytest.mark.unit
class TestAuthentikStaticHelpers:
    def test_get_redirect_uri(self):
        with patch("app.services.authentik_auth_service.settings") as cfg:
            cfg.app_base_url = "https://app.example.com"
            assert AuthentikAuthService.get_redirect_uri() == "https://app.example.com/auth/callback"

    def test_decode_id_token_claims(self):
        payload = {"sub": "user-1", "email": "a@b.com"}
        b64 = base64.urlsafe_b64encode(json.dumps(payload).encode()).decode().rstrip("=")
        token = f"header.{b64}.sig"
        claims = AuthentikAuthService.decode_id_token_claims(token)
        assert claims["email"] == "a@b.com"

    def test_decode_invalid_token_returns_none(self):
        assert AuthentikAuthService.decode_id_token_claims("not-a-jwt") is None

    def test_derive_ad_identity_from_email(self):
        with patch("app.services.authentik_auth_service.settings") as cfg:
            cfg.ad_login_domain = "CORP"
            email, domain, login, sid = AuthentikAuthService.derive_ad_identity(
                {"email": "Jane.Doe@corp.com", "sid": "S-1"}
            )
            assert email == "jane.doe@corp.com"
            assert domain == "CORP"
            assert login == "jane.doe"
            assert sid == "S-1"

    def test_derive_ad_identity_domain_login_format(self):
        with patch("app.services.authentik_auth_service.settings") as cfg:
            cfg.ad_login_domain = "CORP"
            _, domain, login, _ = AuthentikAuthService.derive_ad_identity(
                {"preferred_username": "CORP\\jdoe"}
            )
            assert domain == "CORP"
            assert login == "jdoe"

    def test_derive_ad_identity_missing_identity_raises(self):
        with pytest.raises(ValueError, match="No identity"):
            AuthentikAuthService.derive_ad_identity({})


@pytest.mark.unit
class TestAuthentikOidc:
    @pytest.mark.asyncio
    async def test_build_authorization_url(self):
        AuthentikAuthService._oidc_config_cache = {
            "authorization_endpoint": "https://auth.example.com/authorize",
        }
        with patch("app.services.authentik_auth_service.settings") as cfg:
            cfg.app_base_url = "https://app.example.com"
            cfg.authentik_client_id = "client-id"
            url = await AuthentikAuthService.build_authorization_url("state-xyz")
            assert "https://auth.example.com/authorize" in url
            assert "state=state-xyz" in url
            assert "client_id=client-id" in url
        AuthentikAuthService._oidc_config_cache = None

    @pytest.mark.asyncio
    async def test_get_oidc_config_uses_cache(self):
        AuthentikAuthService._oidc_config_cache = {"issuer": "cached"}
        assert await AuthentikAuthService.get_oidc_config() == {"issuer": "cached"}
        AuthentikAuthService._oidc_config_cache = None
