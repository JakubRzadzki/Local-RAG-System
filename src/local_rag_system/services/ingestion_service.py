"""Document ingestion: extract, chunk, store and queue for embedding."""

import asyncio
import hashlib
from collections.abc import Callable

from local_rag_system.exceptions import (
    DocumentNotFoundError,
    DuplicateDocumentError,
    FileTooLargeError,
)
from local_rag_system.repositories.chunk_repository import ChunkRepository
from local_rag_system.repositories.document_repository import DocumentRepository
from local_rag_system.repositories.records import ChunkPreview, DocumentRecord, NewChunk
from local_rag_system.services.chunking_service import chunk_text
from local_rag_system.services.text_extraction_service import Section, extract_sections


def _split(sections: list[Section], size: int, overlap: int) -> list[NewChunk]:
    pieces = (
        (text, section.page)
        for section in sections
        for text in chunk_text(section.text, size, overlap)
    )
    return [
        NewChunk(chunk_index=i, content=text, page=page) for i, (text, page) in enumerate(pieces)
    ]


class IngestionService:
    """Turns an uploaded file into searchable chunks."""

    def __init__(
        self,
        documents: DocumentRepository,
        chunks: ChunkRepository,
        embedding_model: str,
        max_upload_bytes: int,
        on_queued: Callable[[], None],
    ) -> None:
        self._documents = documents
        self._chunks = chunks
        self._embedding_model = embedding_model
        self._max_upload_bytes = max_upload_bytes
        self._on_queued = on_queued

    async def ingest(
        self,
        filename: str,
        content_type: str,
        data: bytes,
        chunk_size: int,
        chunk_overlap: int,
    ) -> DocumentRecord:
        """Store a file's chunks and return at once; vectors are computed in the background."""
        if len(data) > self._max_upload_bytes:
            raise FileTooLargeError(
                f"File exceeds the {self._max_upload_bytes // (1024 * 1024)} MB limit."
            )

        sections = await extract_sections(filename, data)
        # Hash the extracted text, not the bytes, so the same document saved with
        # different line endings (or a BOM) is still recognised as a duplicate.
        content_hash = hashlib.sha256(
            "\n".join(section.text for section in sections).encode()
        ).hexdigest()
        existing = await self._documents.find_by_hash(content_hash)
        if existing is not None:
            raise DuplicateDocumentError(
                f"This file was already uploaded as '{existing.filename}'. "
                "Delete that document first to index it again with different settings."
            )

        # CPU-bound for large files, so keep it off the event loop.
        new_chunks = await asyncio.to_thread(_split, sections, chunk_size, chunk_overlap)
        document = await self._documents.create_with_chunks(
            filename,
            content_type,
            len(data),
            chunk_size,
            chunk_overlap,
            content_hash,
            self._embedding_model,
            new_chunks,
        )
        self._on_queued()
        return document

    async def list_documents(self) -> list[DocumentRecord]:
        return await self._documents.list_all()

    async def get_preview(self, document_id: int) -> tuple[DocumentRecord, list[ChunkPreview]]:
        """Return a document together with all of its stored chunks."""
        document = await self._require(document_id)
        return document, await self._chunks.list_by_document(document_id)

    async def delete_document(self, document_id: int) -> None:
        if not await self._documents.delete(document_id):
            raise DocumentNotFoundError(f"Document {document_id} not found.")

    async def _require(self, document_id: int) -> DocumentRecord:
        document = await self._documents.get(document_id)
        if document is None:
            raise DocumentNotFoundError(f"Document {document_id} not found.")
        return document
