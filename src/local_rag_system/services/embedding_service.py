"""Embedding of documents and queries with the configured Ollama model."""

from collections.abc import Sequence

from local_rag_system.config import Settings
from local_rag_system.exceptions import EmbeddingDimensionError
from local_rag_system.repositories.ollama_repository import OllamaRepository


class EmbeddingService:
    """Applies task prefixes and batches requests to the embedding model."""

    def __init__(self, ollama: OllamaRepository, settings: Settings) -> None:
        self._ollama = ollama
        self._settings = settings

    async def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        prefix = self._settings.document_prefix
        batch_size = self._settings.embedding_batch_size
        vectors: list[list[float]] = []
        for start in range(0, len(texts), batch_size):
            vectors.extend(
                await self._embed([prefix + text for text in texts[start : start + batch_size]])
            )
        return vectors

    async def embed_query(self, query: str) -> list[float]:
        (vector,) = await self._embed([self._settings.query_prefix + query])
        return vector

    async def _embed(self, texts: list[str]) -> list[list[float]]:
        vectors = await self._ollama.embed(self._settings.embedding_model, texts)
        for vector in vectors:
            if len(vector) != self._settings.vector_dim:
                raise EmbeddingDimensionError(
                    f"'{self._settings.embedding_model}' returned {len(vector)}-dimensional "
                    f"vectors, but {self._settings.vector_dim} is configured. "
                    "Set RAG_EMBEDDING_DIM."
                )
        return vectors
