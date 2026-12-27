"""Keeps the prompt within the model's context window.

Ollama silently discards the oldest messages when a prompt is too long. Doing it here
instead makes the choice deliberate and lets the UI tell the user about it.
"""

from collections.abc import Sequence
from dataclasses import dataclass

from local_rag_system.exceptions import QuestionTooLongError
from local_rag_system.repositories.records import RetrievedChunk, WebResult
from local_rag_system.schemas.chat import ChatMessage
from local_rag_system.services.prompt_builder import build_messages

# Deliberately pessimistic: English averages ~4 characters per token, Polish ~3.
CHARS_PER_TOKEN = 3
TOKENS_PER_MESSAGE = 8


@dataclass(frozen=True, slots=True)
class FittedContext:
    """What is left of the conversation and sources after fitting them to the budget."""

    history: list[ChatMessage]
    chunks: list[RetrievedChunk]
    web_results: list[WebResult] | None
    dropped_messages: int


def estimate_tokens(text: str) -> int:
    """Upper-end estimate; the exact count needs the model's own tokenizer."""
    return len(text) // CHARS_PER_TOKEN + TOKENS_PER_MESSAGE


def fit_to_context(
    history: Sequence[ChatMessage],
    chunks: Sequence[RetrievedChunk],
    web_results: Sequence[WebResult] | None,
    budget: int,
) -> FittedContext:
    """Keep the question, then the best sources, then as many recent messages as fit.

    Raises:
        QuestionTooLongError: if the question does not fit even on its own.
    """
    *earlier, question = history
    kept_chunks = list(chunks)
    kept_web = None if web_results is None else list(web_results)

    while True:
        used = sum(
            estimate_tokens(m["content"])
            for m in build_messages([question], kept_chunks, kept_web)
        )
        if used <= budget:
            break
        if kept_chunks:
            kept_chunks.pop()  # sorted by score, so the weakest goes first
        elif kept_web:
            kept_web.pop()
        else:
            raise QuestionTooLongError(
                "The question is too long for the context window. Shorten it or raise RAG_NUM_CTX."
            )

    start = len(earlier)
    while start > 0:
        used += estimate_tokens(earlier[start - 1].content)
        if used > budget:
            break
        start -= 1
    # Do not open the history with an answer whose question was dropped.
    while 0 < start < len(earlier) and earlier[start].role == "assistant":
        start += 1
    return FittedContext([*earlier[start:], question], kept_chunks, kept_web, start)
