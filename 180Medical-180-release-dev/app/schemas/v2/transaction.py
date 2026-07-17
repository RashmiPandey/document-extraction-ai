from pydantic import BaseModel, Field, validator
from typing import List, Optional, Union
import json
from datetime import datetime
from app.utils.template_selection import parse_template_ids


class TransactionInfoSchema(BaseModel):
    TransactionId: str
    TransactionStartedAt: Union[datetime, str]
    BlockNumber: Union[int, str]
    TotalBlocks: Union[int, str]
    TotalFiles: Union[int, str]


class FileItemSchema(BaseModel):
    DocumentId: Union[int, str]
    FileOrdinal: Union[int, str]
    DocumentLocation: str
    Priority: Union[int, str]
    TemplateIds: Union[int, str, List[Union[int, str]]]

    @validator("TemplateIds")
    def validate_template_ids(cls, v):
        try:
            parsed = parse_template_ids(v)
            if not parsed:
                raise ValueError("TemplateIds is empty")
        except Exception as exc:
            raise ValueError("TemplateIds must be a valid template_id or list of template_ids") from exc
        return v


class UserInfoSchema(BaseModel):
    UserId: Union[int, str]
    UserName: str
    UserEmail: str


class TransactionPayload(BaseModel):
    TransactionInfo: TransactionInfoSchema
    Files: List[FileItemSchema]
    UserInfo: Optional[UserInfoSchema] = None


class SingleTransactionRequest(BaseModel):
    transactionId: str
    payload: TransactionPayload


class TransactionCreateRequest(BaseModel):
    transactionId: str
    payload: TransactionPayload
