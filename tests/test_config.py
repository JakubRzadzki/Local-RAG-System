import pytest
from pydantic import ValidationError

from local_rag_system.config import Settings


def test_known_embedding_model_brings_its_own_profile() -> None:
    settings = Settings(embedding_model="nomic-embed-text:latest")
    assert settings.effective_min_score == 0.6
    assert settings.min_score_is_calibrated
    assert settings.vector_dim == 768
    assert settings.query_prefix == "search_query: "
    assert settings.embedding_model_id == "nomic-embed-text"


def test_unknown_embedding_model_needs_a_dimension() -> None:
    with pytest.raises(ValidationError, match="RAG_EMBEDDING_DIM"):
        Settings(embedding_model="mxbai-embed-large")


def test_unknown_embedding_model_applies_no_threshold_and_no_prefix() -> None:
    settings = Settings(embedding_model="mxbai-embed-large", embedding_dim=1024)
    assert settings.effective_min_score == 0.0
    assert not settings.min_score_is_calibrated
    assert settings.document_prefix == ""


def test_explicit_values_win_over_the_profile() -> None:
    settings = Settings(
        embedding_model="embeddinggemma", min_score=0.45, embedding_query_prefix=""
    )
    assert settings.effective_min_score == 0.45
    assert settings.query_prefix == ""


def test_answer_reserve_must_leave_room_for_the_prompt() -> None:
    with pytest.raises(ValidationError, match="answer_reserve_tokens"):
        Settings(num_ctx=4096, answer_reserve_tokens=4000)
