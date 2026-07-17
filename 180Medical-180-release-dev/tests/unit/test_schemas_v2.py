"""Unit tests for v2 transaction schemas."""
from datetime import datetime, timezone

import pytest
from pydantic import ValidationError

from app.schemas.v2.transaction import FileItemSchema, TransactionCreateRequest, TransactionPayload


@pytest.mark.unit
class TestV2TransactionSchemas:
    def test_file_item_template_ids_list(self):
        item = FileItemSchema(
            DocumentId=1,
            FileOrdinal=1,
            DocumentLocation="/doc",
            Priority=1,
            TemplateIds=[11, 12],
        )
        assert item.TemplateIds == [11, 12]

    def test_file_item_empty_template_ids_raises(self):
        with pytest.raises(ValidationError):
            FileItemSchema(
                DocumentId=1,
                FileOrdinal=1,
                DocumentLocation="/doc",
                Priority=1,
                TemplateIds=[],
            )

    def test_transaction_create_request(self):
        now = datetime.now(timezone.utc)
        payload = TransactionPayload(
            TransactionInfo={
                "TransactionId": "T2",
                "TransactionStartedAt": now,
                "BlockNumber": 1,
                "TotalBlocks": 1,
                "TotalFiles": 1,
            },
            Files=[
                {
                    "DocumentId": 1,
                    "FileOrdinal": 1,
                    "DocumentLocation": "/f",
                    "Priority": 1,
                    "TemplateIds": "10",
                }
            ],
        )
        req = TransactionCreateRequest(transactionId="T2", payload=payload)
        assert req.transactionId == "T2"
