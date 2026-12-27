"""Document DTOs."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class DocumentOut(BaseModel):
    """A document that has been stored; it is searchable as far as it is embedded."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    filename: str
    content_type: str
    size_bytes: int
    chunk_count: int
    chunk_size: int
    chunk_overlap: int
    created_at: datetime
    status: Literal["processing", "ready", "failed"]
    embedded_count: int = Field(description="Chunks that can already be searched.")
    error: str | None = Field(description="Why indexing failed or is waiting.")


class ChunkPreviewOut(BaseModel):
    chunk_index: int
    page: int | None
    content: str


class DocumentPreviewOut(BaseModel):
    """A document with all its stored chunks, in reading order."""

    document: DocumentOut
    chunks: list[ChunkPreviewOut]
