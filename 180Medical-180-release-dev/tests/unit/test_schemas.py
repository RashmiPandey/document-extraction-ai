"""Unit tests for Pydantic schemas."""
from datetime import datetime, timezone

import pytest
from pydantic import ValidationError

from app.db.models import UserRole
from app.schemas.transaction import FileItemSchema, TransactionCreatePayload, TransactionInfoSchema
from app.schemas.user import SuperUserUpdate, UserCreate


@pytest.mark.unit
class TestUserSchemas:
    def test_user_create_valid_password(self):
        user = UserCreate(
            first_name="Jane",
            last_name="Doe",
            email="jane@example.com",
            password="SecurePass1!",
        )
        assert user.email == "jane@example.com"

    def test_user_create_weak_password(self):
        with pytest.raises(ValidationError):
            UserCreate(
                first_name="Jane",
                last_name="Doe",
                email="jane@example.com",
                password="weak",
            )

    def test_superuser_update_aliases(self):
        payload = SuperUserUpdate(AuthUserId=5, SuperUser=True)
        assert payload.auth_user_id == 5
        assert payload.super_user is True


@pytest.mark.unit
class TestTransactionSchemas:
    def test_file_item_valid_template_ids(self):
        item = FileItemSchema(
            DocumentId=1,
            FileOrdinal=1,
            DocumentLocation="/path",
            Priority=1,
            TemplateIds="11,12",
        )
        assert item.TemplateIds == "11,12"

    def test_file_item_invalid_template_ids(self):
        with pytest.raises(ValidationError):
            FileItemSchema(
                DocumentId=1,
                FileOrdinal=1,
                DocumentLocation="/path",
                Priority=1,
                TemplateIds="bad",
            )

    def test_transaction_payload_parses_json_strings(self):
        now = datetime.now(timezone.utc).isoformat()
        payload = TransactionCreatePayload(
            TransactionInfo=f'{{"TransactionId":"T1","TransactionStartedAt":"{now}","TotalBlocks":1,"TotalFiles":1}}',
            Blocks=[],
            UserInfo='{"UserId":1,"UserName":"u","UserEmail":"u@x.com"}',
        )
        assert payload.TransactionInfo.TransactionId == "T1"
        assert payload.UserInfo.UserEmail == "u@x.com"

    def test_transaction_payload_invalid_json_string(self):
        with pytest.raises(ValidationError):
            TransactionCreatePayload(
                TransactionInfo="not-json",
                Blocks=[],
                UserInfo='{"UserId":1,"UserName":"u","UserEmail":"u@x.com"}',
            )

    def test_transaction_info_schema(self):
        info = TransactionInfoSchema(
            TransactionId="TXN",
            TransactionStartedAt=datetime.now(timezone.utc),
            TotalBlocks=1,
            TotalFiles=2,
        )
        assert info.TotalFiles == 2
