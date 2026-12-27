"""Vector storage and similarity search over document chunks."""

from collections.abc import Sequence

import numpy as np
from psycopg_pool import AsyncConnectionPool

from local_rag_system.repositories.records import (
    ChunkPreview,
    NewChunk,
    PendingChunk,
    RetrievedChunk,
)

INSERT_CHUNK = """
    INSERT INTO chunks (document_id, chunk_index, content, page, embedding)
    VALUES (%s, %s, %s, %s, %s)"""


def chunk_rows(document_id: int, chunks: Sequence[NewChunk]) -> list[tuple[object, ...]]:
    """Parameter tuples for :data:`INSERT_CHUNK`."""
    return [
        (
            document_id,
            c.chunk_index,
            c.content,
            c.page,
            None if c.embedding is None else np.array(c.embedding),
        )
        for c in chunks
    ]


class ChunkRepository:
    """Reads and writes the ``chunks`` table using pgvector."""

    def __init__(self, pool: AsyncConnectionPool) -> None:
        self._pool = pool

    async def add_many(self, document_id: int, chunks: Sequence[NewChunk]) -> None:
        async with self._pool.connection() as conn, conn.cursor() as cur:
            await cur.executemany(INSERT_CHUNK, chunk_rows(document_id, chunks))

    async def list_pending(self, document_id: int, limit: int) -> list[PendingChunk]:
        """Return up to ``limit`` chunks of a document that still need a vector."""
        async with self._pool.connection() as conn:
            cur = await conn.execute(
                "SELECT id, content FROM chunks WHERE document_id = %s AND embedding IS NULL "
                "ORDER BY chunk_index LIMIT %s",
                (document_id, limit),
            )
            return [PendingChunk(id=r[0], content=r[1]) for r in await cur.fetchall()]

    async def store_embeddings(
        self, document_id: int, vectors: Sequence[tuple[int, list[float]]]
    ) -> None:
        """Save ``(chunk id, vector)`` pairs and advance the document's progress."""
        async with self._pool.connection() as conn, conn.cursor() as cur:
            await cur.executemany(
                "UPDATE chunks SET embedding = %s WHERE id = %s",
                [(np.array(vector), chunk_id) for chunk_id, vector in vectors],
            )
            await cur.execute(
                "UPDATE documents SET embedded_count = embedded_count + %s, error = NULL "
                "WHERE id = %s",
                (len(vectors), document_id),
            )

    async def search(
        self,
        embedding: list[float],
        top_k: int,
        document_ids: Sequence[int] | None = None,
    ) -> list[RetrievedChunk]:
        """Return the ``top_k`` chunks closest to ``embedding`` by cosine similarity.

        Without a document filter the HNSW index answers the query. With a filter the
        matching chunks are selected *first* (``MATERIALIZED``) and then ranked exactly:
        an HNSW scan applies ``WHERE`` only after it has produced its ~``ef_search``
        candidates, so a filter on a small document could otherwise return nothing.
        Chunks that have not been embedded yet are skipped.
        """
        query_vec = np.array(embedding)
        if document_ids:
            sql = self._FILTERED_SQL
            params: tuple[object, ...] = (list(document_ids), query_vec, query_vec, top_k)
        else:
            sql = self._UNFILTERED_SQL
            params = (query_vec, query_vec, top_k)
        async with self._pool.connection() as conn:
            cur = await conn.execute(sql, params)
            rows = await cur.fetchall()
        return [
            RetrievedChunk(
                chunk_id=r[0],
                document_id=r[1],
                filename=r[2],
                chunk_index=r[3],
                page=r[4],
                content=r[5],
                score=float(r[6]),
            )
            for r in rows
        ]

    _UNFILTERED_SQL = """
        SELECT c.id, c.document_id, d.filename, c.chunk_index, c.page, c.content,
               1 - (c.embedding <=> %s) AS score
        FROM chunks c
        JOIN documents d ON d.id = c.document_id
        WHERE c.embedding IS NOT NULL
        ORDER BY c.embedding <=> %s
        LIMIT %s"""

    _FILTERED_SQL = """
        WITH candidates AS MATERIALIZED (
            SELECT id, document_id, chunk_index, page, content, embedding
            FROM chunks
            WHERE document_id = ANY(%s::int[]) AND embedding IS NOT NULL
        )
        SELECT c.id, c.document_id, d.filename, c.chunk_index, c.page, c.content,
               1 - (c.embedding <=> %s) AS score
        FROM candidates c
        JOIN documents d ON d.id = c.document_id
        ORDER BY c.embedding <=> %s
        LIMIT %s"""

    async def list_by_document(self, document_id: int) -> list[ChunkPreview]:
        """Return all chunks of a document in reading order."""
        async with self._pool.connection() as conn:
            cur = await conn.execute(
                "SELECT chunk_index, page, content FROM chunks "
                "WHERE document_id = %s ORDER BY chunk_index",
                (document_id,),
            )
            rows = await cur.fetchall()
        return [ChunkPreview(chunk_index=r[0], page=r[1], content=r[2]) for r in rows]
