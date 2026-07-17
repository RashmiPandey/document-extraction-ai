"""Unit tests for email service."""
from unittest.mock import AsyncMock, patch

import pytest
from aiosmtplib import SMTPException

from app.services.email_service import EmailService


@pytest.mark.unit
class TestEmailService:
    @pytest.mark.asyncio
    async def test_send_email_disabled(self):
        with patch("app.services.email_service.settings") as mock_settings:
            mock_settings.enable_email = False
            await EmailService.send_email("a@b.com", "Subj", "<p>x</p>", "x")

    @pytest.mark.asyncio
    async def test_send_registration_email_disabled(self):
        with patch("app.services.email_service.settings") as mock_settings:
            mock_settings.enable_email = False
            await EmailService.send_registration_email("a@b.com", "Pat")

    @pytest.mark.asyncio
    async def test_send_email_success(self):
        with patch("app.services.email_service.settings") as mock_settings:
            mock_settings.enable_email = True
            mock_settings.from_email = "noreply@test.com"
            mock_settings.smtp_server = "smtp.test.com"
            mock_settings.smtp_port = 587
            mock_settings.smtp_username = "user"
            mock_settings.smtp_password = "pass"

            smtp_instance = AsyncMock()
            smtp_instance.__aenter__.return_value = smtp_instance
            smtp_instance.__aexit__.return_value = None

            with patch("app.services.email_service.SMTP", return_value=smtp_instance):
                await EmailService.send_email("to@test.com", "Hi", "<b>Hi</b>", "Hi")

            smtp_instance.login.assert_awaited_once()
            smtp_instance.send_message.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_send_password_reset_email_disabled(self):
        with patch("app.services.email_service.settings") as mock_settings:
            mock_settings.enable_email = False
            await EmailService.send_password_reset_email("a@b.com", "http://reset")

    @pytest.mark.asyncio
    async def test_send_password_reset_email_enabled(self):
        with patch("app.services.email_service.EmailService.send_email", new_callable=AsyncMock) as mock_send:
            with patch("app.services.email_service.settings") as mock_settings:
                mock_settings.enable_email = True
                await EmailService.send_password_reset_email("a@b.com", "http://reset")
                mock_send.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_send_email_smtp_failure(self):
        with patch("app.services.email_service.settings") as mock_settings:
            mock_settings.enable_email = True
            mock_settings.from_email = "noreply@test.com"
            mock_settings.smtp_server = "smtp.test.com"
            mock_settings.smtp_port = 587
            mock_settings.smtp_username = None
            mock_settings.smtp_password = None

            smtp_instance = AsyncMock()
            smtp_instance.__aenter__.return_value = smtp_instance
            smtp_instance.send_message.side_effect = SMTPException("fail")

            with patch("app.services.email_service.SMTP", return_value=smtp_instance):
                with pytest.raises(SMTPException):
                    await EmailService.send_email("to@test.com", "Hi", "<b>Hi</b>", "Hi")
