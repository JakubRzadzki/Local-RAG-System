"""Conversation DTOs."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, computed_field

from local_rag_system.schemas.chat import SourceOut
from local_rag_system.services.citations import invalid_citations


class ConversationOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    title: str
    model: str
    created_at: datetime
    updated_at: datetime


class StoredMessageOut(BaseModel):
    id: int
    role: Literal["user", "assistant"]
    content: str
    sources: list[SourceOut]
    created_at: datetime

    @computed_field  # type: ignore[prop-decorator]
    @property
    def invalid_citations(self) -> list[int]:
        """Numbers cited in the answer that have no source."""
        if self.role == "user":
            return []
        return invalid_citations(self.content, len(self.sources))


class ConversationDetailOut(ConversationOut):
    messages: list[StoredMessageOut]


class ConversationRename(BaseModel):
    title: str = Field(min_length=1, max_length=120)
