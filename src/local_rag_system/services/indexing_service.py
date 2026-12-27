"""Background embedding of stored chunks.

Uploads only store text; this worker computes the vectors. All progress lives in the
database, so indexing resumes after a restart, and changing the embedding model is nothing
more than clearing the old vectors (see ``database.py``).
"""

import asyncio
import contextlib
import logging

from local_rag_system.exceptions import (
    ModelNotFoundError,
    OllamaTimeoutError,
    OllamaUnavailableError,
    RagError,
)
from local_rag_system.repositories.chunk_repository import ChunkRepository
from local_rag_system.repositories.document_repository import DocumentRepository
from local_rag_system.services.embedding_service import EmbeddingService

logger = logging.getLogger(__name__)

# Problems the user can fix while the app is running: keep the document queued and retry.
RETRYABLE = (OllamaUnavailableError, OllamaTimeoutError, ModelNotFoundError)


class IndexingService:
    """Embeds pending chunks, one batch at a time."""

    def __init__(
        self,
        documents: DocumentRepository,
        chunks: ChunkRepository,
        embeddings: EmbeddingService,
        batch_size: int,
        retry_seconds: float = 10.0,
    ) -> None:
        self._documents = documents
        self._chunks = chunks
        self._embeddings = embeddings
        self._batch_size = batch_size
        self._retry_seconds = retry_seconds
        self._wake = asyncio.Event()

    def notify(self) -> None:
        """Tell the worker that new chunks are waiting."""
        self._wake.set()

    async def run(self) -> None:
        """Process pending documents until cancelled."""
        while True:
            self._wake.clear()  # before looking for work, so no notification is lost
            try:
                if not await self.step():
                    await self._wake.wait()
            except RETRYABLE as exc:
                logger.warning("Indexing paused, will retry: %s", exc)
                await self._pause()
            except Exception:
                logger.exception("Indexing failed unexpectedly, will retry")
                await self._pause()

    async def step(self) -> bool:
        """Embed one batch. Returns ``False`` when nothing is pending."""
        # The document with the least work left goes first, so a huge file does not hold up
        # small ones uploaded after it.
        document = await self._documents.next_processing()
        if document is None:
            return False
        pending = await self._chunks.list_pending(document.id, self._batch_size)
        if not pending:
            await self._documents.mark_ready(document.id)
            logger.info("Indexed %r (%d chunks)", document.filename, document.chunk_count)
            return True
        try:
            vectors = await self._embeddings.embed_documents([c.content for c in pending])
        except RETRYABLE as exc:
            await self._documents.set_error(document.id, str(exc))
            raise
        except RagError as exc:
            logger.error("Could not index %r: %s", document.filename, exc)
            await self._documents.mark_failed(document.id, str(exc))
            return True
        await self._chunks.store_embeddings(
            document.id, [(c.id, v) for c, v in zip(pending, vectors, strict=True)]
        )
        return True

    async def _pause(self) -> None:
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(self._wake.wait(), self._retry_seconds)
