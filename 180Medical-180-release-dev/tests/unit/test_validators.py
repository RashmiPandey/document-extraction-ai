"""Unit tests for password validation."""
import pytest

from app.utils.validators import PasswordValidator


@pytest.mark.unit
class TestPasswordValidator:
    def test_valid_password(self):
        ok, errors = PasswordValidator.validate("SecurePass1!")
        assert ok is True
        assert errors == []

    def test_missing_lowercase(self):
        ok, errors = PasswordValidator.validate("SECUREPASS1!")
        assert ok is False
        assert "at least one lowercase letter" in errors

    def test_missing_uppercase(self):
        ok, errors = PasswordValidator.validate("securepass1!")
        assert ok is False
        assert "at least one uppercase letter" in errors

    def test_missing_digit(self):
        ok, errors = PasswordValidator.validate("SecurePass!")
        assert ok is False
        assert "at least one number" in errors

    def test_missing_special_character(self):
        ok, errors = PasswordValidator.validate("SecurePass1")
        assert ok is False
        assert "at least one special character" in errors[0]

    @pytest.mark.parametrize("weak", PasswordValidator.COMMON_WEAK)
    def test_common_weak_passwords(self, weak):
        ok, errors = PasswordValidator.validate(weak)
        assert ok is False
        assert any("commonly used weak password" in e for e in errors)
