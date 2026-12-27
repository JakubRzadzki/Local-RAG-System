"""IngestionService with fake repositories: size limit, duplicates, order of operations."""

from datetime import UTC, datetime

import pytest

from local_rag_system.exceptions import DuplicateDocumentError, FileTooLargeError
from local_rag_system.repositories.records import DocumentRecord, NewChunk
from local_rag_system.services.ingestion_service import IngestionService


class FakeDocuments:
    def __init__(self, existing: DocumentRecord | None = None) -> None:
        self.existing = existing
        self.created: list[tuple[str, str, list[NewChunk]]] = []

    async def find_by_hash(self, content_hash: str) -> DocumentRecord | None:
        return self.existing

    async def create_with_chunks(
        self,
        filename: str,
        content_type: str,
        size_bytes: int,
        chunk_size: int,
        chunk_overlap: int,
        content_hash: str,
        embedding_model: str,
        chunks: list[NewChunk],
    ) -> DocumentRecord:
        self.created.append((filename, content_hash, chunks))
        return _record(filename)


def _record(filename: str) -> DocumentRecord:
    return DocumentRecord(1, filename, "text/plain", 1, 1, 800, 100, datetime.now(UTC))


def _service(
    documents: FakeDocuments, queued: list[bool] | None = None, limit: int = 1000
) -> IngestionService:
    signals = [] if queued is None else queued
    return IngestionService(
        documents,  # type: ignore[arg-type]
        None,  # type: ignore[arg-type]
        "model",
        limit,
        lambda: signals.append(True),
    )


async def test_file_over_the_limit_is_rejected_before_any_work() -> None:
    documents = FakeDocuments()
    service = _service(documents, limit=10)

    with pytest.raises(FileTooLargeError):
        await service.ingest("a.txt", "text/plain", b"x" * 11, 800, 100)

    assert documents.created == []


async def test_duplicate_is_rejected_without_queueing() -> None:
    documents = FakeDocuments(existing=_record("first.txt"))
    queued: list[bool] = []
    service = _service(documents, queued)

    with pytest.raises(DuplicateDocumentError, match="first.txt"):
        await service.ingest("copy.txt", "text/plain", b"hello world", 800, 100)

    assert documents.created == []
    assert queued == []


async def test_new_file_is_stored_without_vectors_and_queued() -> None:
    documents = FakeDocuments()
    queued: list[bool] = []
    service = _service(documents, queued)

    await service.ingest("a.txt", "text/plain", b"hello world", 800, 100)

    ((filename, content_hash, chunks),) = documents.created
    assert filename == "a.txt"
    assert len(content_hash) == 64
    assert [(c.content, c.embedding) for c in chunks] == [("hello world", None)]
    assert queued == [True]


async def test_same_text_with_different_line_endings_has_the_same_hash() -> None:
    first, second = FakeDocuments(), FakeDocuments()
    text = b"First paragraph.\n\nSecond paragraph."

    await _service(first).ingest("a.txt", "text/plain", text, 800, 100)
    await _service(second).ingest("b.txt", "text/plain", text.replace(b"\n", b"\r\n"), 800, 100)

    assert first.created[0][1] == second.created[0][1]
