"""PostgreSQL connection pool and schema management."""

import logging

import psycopg
from pgvector.psycopg import register_vector_async
from psycopg_pool import AsyncConnectionPool

from local_rag_system.config import Settings

logger = logging.getLogger(__name__)


async def _configure(conn: psycopg.AsyncConnection) -> None:
    await register_vector_async(conn)


async def ensure_extension(settings: Settings) -> None:
    """Create the ``vector`` extension; it must exist before the pool registers the type."""
    async with await psycopg.AsyncConnection.connect(
        settings.database_url, autocommit=True
    ) as conn:
        await conn.execute("CREATE EXTENSION IF NOT EXISTS vector")


def create_pool(settings: Settings) -> AsyncConnectionPool:
    """Build an (unopened) async connection pool."""
    return AsyncConnectionPool(
        settings.database_url,
        min_size=1,
        max_size=10,
        configure=_configure,
        open=False,
    )


async def init_schema(pool: AsyncConnectionPool, settings: Settings) -> None:
    """Create tables and indexes; additive ALTERs keep older databases working."""
    async with pool.connection() as conn:
        await conn.execute(
            """
            CREATE TABLE IF NOT EXISTS documents (
                id SERIAL PRIMARY KEY,
                filename TEXT NOT NULL,
                created_at TIMESTAMPTZ DEFAULT now()
            )"""
        )
        for column in (
            "content_type TEXT NOT NULL DEFAULT 'text/plain'",
            "size_bytes INT NOT NULL DEFAULT 0",
            "chunk_count INT NOT NULL DEFAULT 0",
            "chunk_size INT NOT NULL DEFAULT 800",
            "chunk_overlap INT NOT NULL DEFAULT 100",
            "content_hash TEXT",
            "embedding_model TEXT",
            "status TEXT NOT NULL DEFAULT 'ready'",
            "embedded_count INT NOT NULL DEFAULT 0",
            "error TEXT",
        ):
            await conn.execute(f"ALTER TABLE documents ADD COLUMN IF NOT EXISTS {column}")

        await conn.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS documents_content_hash_idx "
            "ON documents (content_hash)"
        )

        await conn.execute(
            f"""
            CREATE TABLE IF NOT EXISTS chunks (
                id SERIAL PRIMARY KEY,
                document_id INT REFERENCES documents(id) ON DELETE CASCADE,
                chunk_index INT NOT NULL,
                content TEXT NOT NULL,
                embedding VECTOR({settings.vector_dim})
            )"""
        )
        await conn.execute("ALTER TABLE chunks ADD COLUMN IF NOT EXISTS page INT")
        await _sync_embeddings(conn, settings)
        await conn.execute(
            """
            CREATE INDEX IF NOT EXISTS chunks_embedding_idx
            ON chunks USING hnsw (embedding vector_cosine_ops)"""
        )
        await conn.execute(
            "CREATE INDEX IF NOT EXISTS chunks_document_idx ON chunks (document_id)"
        )

        await conn.execute(
            """
            CREATE TABLE IF NOT EXISTS conversations (
                id SERIAL PRIMARY KEY,
                title TEXT NOT NULL,
                model TEXT NOT NULL,
                created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
                updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
            )"""
        )
        await conn.execute(
            """
            CREATE TABLE IF NOT EXISTS messages (
                id SERIAL PRIMARY KEY,
                conversation_id INT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
                role TEXT NOT NULL,
                content TEXT NOT NULL,
                sources JSONB NOT NULL DEFAULT '[]',
                created_at TIMESTAMPTZ NOT NULL DEFAULT now()
            )"""
        )
        await conn.execute(
            "CREATE INDEX IF NOT EXISTS messages_conversation_idx "
            "ON messages (conversation_id, id)"
        )


async def _sync_embeddings(conn: psycopg.AsyncConnection, settings: Settings) -> None:
    """Queue every document whose vectors do not come from the configured model.

    Vectors of different models are not comparable, even when they have the same length, and
    Postgres would accept the mixture. The chunk text is stored, so the background worker can
    recompute the vectors without a new upload. Failed documents get another try as well.
    """
    # Older databases declared the column NOT NULL; now NULL means "not embedded yet".
    await conn.execute("ALTER TABLE chunks ALTER COLUMN embedding DROP NOT NULL")
    cur = await conn.execute(
        "SELECT atttypmod FROM pg_attribute "
        "WHERE attrelid = 'chunks'::regclass AND attname = 'embedding'"
    )
    row = await cur.fetchone()
    assert row is not None
    if row[0] != settings.vector_dim:
        await conn.execute("DROP INDEX IF EXISTS chunks_embedding_idx")
        await conn.execute(
            f"ALTER TABLE chunks ALTER COLUMN embedding TYPE VECTOR({settings.vector_dim}) "
            "USING NULL"
        )
        await conn.execute("UPDATE documents SET embedding_model = NULL")

    model = settings.embedding_model_id
    await conn.execute(
        "UPDATE chunks SET embedding = NULL FROM documents d "
        "WHERE d.id = document_id AND d.embedding_model IS DISTINCT FROM %s",
        (model,),
    )
    cur = await conn.execute(
        "UPDATE documents SET embedding_model = %s, embedded_count = 0, "
        "status = 'processing', error = NULL WHERE embedding_model IS DISTINCT FROM %s",
        (model, model),
    )
    if cur.rowcount:
        logger.warning("Re-indexing %d documents with %r", cur.rowcount, model)
    await conn.execute(
        "UPDATE documents SET status = 'processing', error = NULL WHERE status = 'failed'"
    )
