import pytest

from local_rag_system.exceptions import QuestionTooLongError
from local_rag_system.repositories.records import RetrievedChunk
from local_rag_system.schemas.chat import ChatMessage
from local_rag_system.services.context_budget import estimate_tokens, fit_to_context
from local_rag_system.services.prompt_builder import build_messages

BUDGET = 7000


def _history(turns: int, size: int) -> list[ChatMessage]:
    messages = []
    for i in range(turns):
        messages.append(ChatMessage(role="user", content=f"q{i} " + "x" * size))
        messages.append(ChatMessage(role="assistant", content=f"a{i} " + "x" * size))
    return [*messages, ChatMessage(role="user", content="last question")]


def _chunks(count: int, size: int) -> list[RetrievedChunk]:
    return [
        RetrievedChunk(i, 1, "a.txt", i, None, "y" * size, 0.9 - i / 100) for i in range(count)
    ]


def test_everything_is_kept_when_it_fits() -> None:
    history = _history(2, 50)
    fitted = fit_to_context(history, _chunks(2, 100), None, BUDGET)
    assert fitted.history == history
    assert fitted.dropped_messages == 0


def test_oldest_messages_go_first_and_the_result_fits() -> None:
    history = _history(20, 1500)
    fitted = fit_to_context(history, _chunks(4, 800), None, BUDGET)

    assert fitted.dropped_messages > 0
    assert fitted.history == history[fitted.dropped_messages :]
    assert fitted.history[0].role == "user"
    assert len(fitted.chunks) == 4
    prompt = build_messages(fitted.history, fitted.chunks, fitted.web_results)
    assert sum(estimate_tokens(m["content"]) for m in prompt) <= BUDGET


def test_weakest_chunks_go_when_the_sources_alone_are_too_big() -> None:
    fitted = fit_to_context(_history(0, 0), _chunks(20, 4000), None, BUDGET)
    assert 0 < len(fitted.chunks) < 20
    assert [c.chunk_index for c in fitted.chunks] == list(range(len(fitted.chunks)))


def test_a_question_that_cannot_fit_is_an_error() -> None:
    with pytest.raises(QuestionTooLongError):
        fit_to_context([ChatMessage(role="user", content="x" * 50_000)], [], None, BUDGET)
