"""Plain data records returned by repositories."""

from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True, slots=True)
class DocumentRecord:
    id: int
    filename: str
    content_type: str
    size_bytes: int
    chunk_count: int
    chunk_size: int
    chunk_overlap: int
    created_at: datetime
    status: str = "ready"  # processing | ready | failed
    embedded_count: int = 0
    error: str | None = None


@dataclass(frozen=True, slots=True)
class NewChunk:
    chunk_index: int
    content: str
    page: int | None
    embedding: list[float] | None = None  # None: computed later in the background


@dataclass(frozen=True, slots=True)
class PendingChunk:
    """A stored chunk that has no vector yet."""

    id: int
    content: str


@dataclass(frozen=True, slots=True)
class RetrievedChunk:
    chunk_id: int
    document_id: int
    filename: str
    chunk_index: int
    page: int | None
    content: str
    score: float


@dataclass(frozen=True, slots=True)
class OllamaModelRecord:
    name: str
    size_bytes: int
    family: str
    parameter_size: str
    quantization: str
    capabilities: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class ConversationRecord:
    id: int
    title: str
    model: str
    created_at: datetime
    updated_at: datetime


@dataclass(frozen=True, slots=True)
class MessageRecord:
    id: int
    conversation_id: int
    role: str
    content: str
    sources: list[dict[str, object]]
    created_at: datetime


@dataclass(frozen=True, slots=True)
class ChunkPreview:
    chunk_index: int
    page: int | None
    content: str


@dataclass(frozen=True, slots=True)
class WebResult:
    title: str
    url: str
    snippet: str
