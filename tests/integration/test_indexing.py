"""Background indexing and re-indexing against a real database."""

import asyncio

import pytest
from psycopg_pool import AsyncConnectionPool

from local_rag_system.config import Settings
from local_rag_system.database import init_schema
from local_rag_system.exceptions import (
    EmbeddingDimensionError,
    OllamaUnavailableError,
    RagError,
)
from local_rag_system.repositories.chunk_repository import ChunkRepository
from local_rag_system.repositories.document_repository import DocumentRepository
from local_rag_system.repositories.records import DocumentRecord, NewChunk
from local_rag_system.services.indexing_service import IndexingService


class FakeEmbeddings:
    def __init__(self, dim: int = 768) -> None:
        self.dim = dim
        self.error: RagError | None = None
        self.batches: list[list[str]] = []

    async def embed_documents(self, texts: list[str]) -> list[list[float]]:
        if self.error is not None:
            raise self.error
        self.batches.append(texts)
        return [[1.0] + [0.0] * (self.dim - 1) for _ in texts]


def _indexer(pool: AsyncConnectionPool, embeddings: FakeEmbeddings) -> IndexingService:
    return IndexingService(
        DocumentRepository(pool),
        ChunkRepository(pool),
        embeddings,  # type: ignore[arg-type]
        batch_size=2,
        retry_seconds=0.01,
    )


async def _add(
    pool: AsyncConnectionPool, name: str, chunks: int, model: str = "embeddinggemma"
) -> int:
    document = await DocumentRepository(pool).create_with_chunks(
        name,
        "text/plain",
        1,
        800,
        100,
        name,
        model,
        [NewChunk(i, f"{name} {i}", None) for i in range(chunks)],
    )
    assert document.status == "processing"
    return document.id


async def _get(pool: AsyncConnectionPool, document_id: int) -> DocumentRecord:
    document = await DocumentRepository(pool).get(document_id)
    assert document is not None
    return document


async def _drain(indexer: IndexingService) -> None:
    while await indexer.step():
        pass


async def test_document_becomes_searchable_batch_by_batch(pool: AsyncConnectionPool) -> None:
    doc = await _add(pool, "a", 3)
    indexer = _indexer(pool, FakeEmbeddings())
    query = [1.0] + [0.0] * 767

    assert await ChunkRepository(pool).search(query, 10) == []
    assert await ChunkRepository(pool).search(query, 10, [doc]) == []
    await indexer.step()
    assert (await _get(pool, doc)).embedded_count == 2
    assert len(await ChunkRepository(pool).search(query, 10)) == 2

    await _drain(indexer)
    assert (await _get(pool, doc)).status == "ready"
    assert len(await ChunkRepository(pool).search(query, 10, [doc])) == 3


async def test_small_document_is_not_blocked_by_a_large_one(pool: AsyncConnectionPool) -> None:
    await _add(pool, "big", 10)
    await _add(pool, "small", 1)
    embeddings = FakeEmbeddings()
    await _indexer(pool, embeddings).step()
    assert embeddings.batches == [["small 0"]]


async def test_worker_recovers_when_ollama_comes_back(pool: AsyncConnectionPool) -> None:
    doc = await _add(pool, "a", 1)
    embeddings = FakeEmbeddings()
    embeddings.error = OllamaUnavailableError("down")
    worker = asyncio.create_task(_indexer(pool, embeddings).run())
    try:
        async with asyncio.timeout(5):
            while (await _get(pool, doc)).error is None:
                await asyncio.sleep(0.01)
            waiting = await _get(pool, doc)
            assert (waiting.status, waiting.error) == ("processing", "down")

            embeddings.error = None
            while (await _get(pool, doc)).status != "ready":
                await asyncio.sleep(0.01)
        assert (await _get(pool, doc)).error is None
    finally:
        worker.cancel()


async def test_permanent_error_fails_the_document_and_a_restart_retries_it(
    pool: AsyncConnectionPool,
) -> None:
    doc = await _add(pool, "a", 1)
    embeddings = FakeEmbeddings()
    embeddings.error = EmbeddingDimensionError("wrong size")
    await _drain(_indexer(pool, embeddings))
    failed = await _get(pool, doc)
    assert (failed.status, failed.error) == ("failed", "wrong size")

    await init_schema(pool, Settings())
    assert (await _get(pool, doc)).status == "processing"


@pytest.mark.parametrize(("model", "dim"), [("same-size-model", 768), ("other-size-model", 1024)])
async def test_changing_the_model_reindexes_from_the_stored_text(
    pool: AsyncConnectionPool, model: str, dim: int
) -> None:
    doc = await _add(pool, "a", 3)
    await _drain(_indexer(pool, FakeEmbeddings()))
    query = [1.0] + [0.0] * (dim - 1)
    try:
        await init_schema(pool, Settings(embedding_model=model, embedding_dim=dim))

        # Vectors of the old model are gone, so they can never be mixed with new ones.
        assert (await _get(pool, doc)).status == "processing"
        assert await ChunkRepository(pool).search(query, 10) == []

        await _drain(_indexer(pool, FakeEmbeddings(dim)))
        assert (await _get(pool, doc)).status == "ready"
        assert len(await ChunkRepository(pool).search(query, 10)) == 3
    finally:
        await init_schema(pool, Settings())  # restore the column for the other tests


async def test_restart_with_the_same_model_keeps_the_vectors(pool: AsyncConnectionPool) -> None:
    doc = await _add(pool, "a", 2)
    await _drain(_indexer(pool, FakeEmbeddings()))
    await init_schema(pool, Settings())
    unchanged = await _get(pool, doc)
    assert (unchanged.status, unchanged.embedded_count) == ("ready", 2)
