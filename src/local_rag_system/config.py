"""Application settings, overridable through ``RAG_*`` environment variables."""

from dataclasses import dataclass
from functools import lru_cache
from typing import Self

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


@dataclass(frozen=True, slots=True)
class EmbeddingProfile:
    """What the app must know about an embedding model to use it correctly."""

    dim: int
    document_prefix: str = ""
    query_prefix: str = ""
    # Cosine similarity below which a chunk is not used; None = not measured.
    min_score: float | None = None


# Prefixes come from the model cards. Thresholds were measured with evals/run.py; similarity
# scales differ between models, so a threshold is only valid for the model it was measured on.
EMBEDDING_PROFILES: dict[str, EmbeddingProfile] = {
    "embeddinggemma": EmbeddingProfile(
        768, "title: none | text: ", query_prefix="task: search result | query: ", min_score=0.25
    ),
    "nomic-embed-text": EmbeddingProfile(768, "search_document: ", "search_query: ", 0.6),
}


class Settings(BaseSettings):
    """Runtime configuration for the backend."""

    model_config = SettingsConfigDict(env_prefix="RAG_", env_file=".env", extra="ignore")

    database_url: str = "postgresql://postgres:postgres@127.0.0.1:5432/rag"
    ollama_host: str = "http://localhost:11434"
    # Longest silence accepted from Ollama. Loading a large model produces no output for
    # minutes, so this must stay well above the cold start of your biggest model.
    ollama_timeout_seconds: float = Field(default=300.0, gt=0)

    # Context window requested from Ollama. Its own default can be as low as 4k tokens, and
    # it silently cuts the oldest messages when a prompt does not fit.
    num_ctx: int = Field(default=8192, ge=4096)
    # Part of the window kept free for the answer.
    answer_reserve_tokens: int = Field(default=1024, ge=128)

    embedding_model: str = "embeddinggemma"
    embedding_batch_size: int = Field(default=32, ge=1)
    # Leave these unset to use the model's entry in EMBEDDING_PROFILES. pgvector can only
    # build an HNSW index for up to 2000 dimensions.
    embedding_dim: int | None = Field(default=None, ge=1, le=2000)
    embedding_document_prefix: str | None = None
    embedding_query_prefix: str | None = None
    min_score: float | None = Field(default=None, ge=0.0, le=1.0)

    default_chunk_size: int = 800
    default_chunk_overlap: int = 100
    max_upload_bytes: int = 20 * 1024 * 1024

    # Origins whose pages may call the API. Browsers on any other origin are refused for
    # requests that change data (see middleware.py). 5173: Vite, 8080: nginx, 8000: /docs.
    cors_origins: list[str] = Field(
        default_factory=lambda: [
            f"http://{host}:{port}"
            for port in (5173, 8080, 8000)
            for host in ("localhost", "127.0.0.1")
        ]
    )

    @model_validator(mode="after")
    def _check_consistency(self) -> Self:
        if self.embedding_dim is None and self._profile is None:
            raise ValueError(
                f"unknown embedding model '{self.embedding_model}': set RAG_EMBEDDING_DIM "
                "to the length of its vectors"
            )
        if self.answer_reserve_tokens > self.num_ctx // 2:
            raise ValueError("answer_reserve_tokens must be at most half of num_ctx")
        return self

    @property
    def _profile(self) -> EmbeddingProfile | None:
        return EMBEDDING_PROFILES.get(self.embedding_model.split(":")[0])

    @property
    def embedding_model_id(self) -> str:
        """Model name as stored with the vectors (``x`` and ``x:latest`` are the same)."""
        return self.embedding_model.removesuffix(":latest")

    @property
    def vector_dim(self) -> int:
        if self.embedding_dim is not None:
            return self.embedding_dim
        assert self._profile is not None  # guaranteed by _check_consistency
        return self._profile.dim

    @property
    def document_prefix(self) -> str:
        if self.embedding_document_prefix is not None:
            return self.embedding_document_prefix
        return self._profile.document_prefix if self._profile else ""

    @property
    def query_prefix(self) -> str:
        if self.embedding_query_prefix is not None:
            return self.embedding_query_prefix
        return self._profile.query_prefix if self._profile else ""

    @property
    def min_score_is_calibrated(self) -> bool:
        """Whether a threshold is configured or was measured for the embedding model."""
        return self.min_score is not None or (
            self._profile is not None and self._profile.min_score is not None
        )

    @property
    def effective_min_score(self) -> float:
        """The threshold to apply: explicit, measured for the model, or 0 (no filtering)."""
        if self.min_score is not None:
            return self.min_score
        return (self._profile.min_score if self._profile else None) or 0.0

    @property
    def prompt_budget_tokens(self) -> int:
        """Tokens available for the whole prompt."""
        return self.num_ctx - self.answer_reserve_tokens


@lru_cache
def get_settings() -> Settings:
    """Return the cached application settings."""
    return Settings()
