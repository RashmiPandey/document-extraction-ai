from pydantic import BaseModel, Field, validator
from typing import List, Optional, Union, Any
import json
from datetime import datetime
from app.utils.template_selection import parse_template_ids


class TransactionInfoSchema(BaseModel):
    TransactionId: str
    TransactionStartedAt: datetime
    TotalBlocks: int
    TotalFiles: int


class FileItemSchema(BaseModel):
    DocumentId: int
    FileOrdinal: int
    DocumentLocation: str
    Priority: int
    TemplateIds: Union[str, int, List[Union[str, int]]]

    @validator("TemplateIds")
    def validate_template_ids(cls, v):
        try:
            parsed = parse_template_ids(v)
            if not parsed:
                raise ValueError("TemplateIds must contain at least one template_id")
        except Exception as exc:
            raise ValueError("TemplateIds must be a valid template_id or list of template_ids") from exc
        return v


class BlockSchema(BaseModel):
    BlockNumber: int
    BatchSize: int
    Files: List[FileItemSchema]


class UserInfoSchema(BaseModel):
    UserId: int
    UserName: str
    UserEmail: str


class TransactionCreatePayload(BaseModel):
    TransactionInfo: TransactionInfoSchema
    Blocks: List[BlockSchema]
    UserInfo: UserInfoSchema

    @validator("TransactionInfo", "UserInfo", pre=True)
    def parse_json_string(cls, v):
        if isinstance(v, str):
            try:
                return json.loads(v)
            except json.JSONDecodeError:
                return v
        return v
