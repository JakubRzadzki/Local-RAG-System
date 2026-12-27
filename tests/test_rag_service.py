"""RagService with fake collaborators: score threshold and persistence."""

import asyncio
from collections.abc import AsyncIterator, Mapping, Sequence
from datetime import UTC, datetime

from local_rag_system.repositories.records import ConversationRecord, RetrievedChunk
from local_rag_system.schemas.chat import (
    ChatMessage,
    ChatRequest,
    DoneEvent,
    ErrorEvent,
    SourcesEvent,
)
from local_rag_system.services.rag_service import RagService


def _chunk(index: int, score: float) -> RetrievedChunk:
    return RetrievedChunk(index, 1, "a.txt", index, None, f"text {index}", score)


class FakeChunks:
    async def search(
        self, embedding: list[float], top_k: int, document_ids: Sequence[int] | None = None
    ) -> list[RetrievedChunk]:
        return [_chunk(0, 0.8), _chunk(1, 0.55)]


class FakeConversations:
    def __init__(self) -> None:
        self.messages: list[tuple[str, str]] = []

    async def create(self, title: str, model: str) -> ConversationRecord:
        now = datetime.now(UTC)
        return ConversationRecord(1, title, model, now, now)

    async def add_message(
        self, conversation_id: int, role: str, content: str, sources: object = ()
    ) -> None:
        self.messages.append((role, content))


class FakeOllama:
    async def capabilities(self, model: str) -> tuple[str, ...]:
        return ()

    async def stream_chat(
        self,
        model: str,
        messages: Sequence[Mapping[str, str]],
        temperature: float,
        think: bool | None,
    ) -> AsyncIterator[str]:
        yield "Hi"
        yield " there"

    async def chat_once(
        self,
        model: str,
        messages: Sequence[Mapping[str, str]],
        think: bool | None,
        max_tokens: int,
    ) -> str:
        return "Which planet is the largest?"


class FakeEmbeddings:
    def __init__(self) -> None:
        self.queries: list[str] = []

    async def embed_query(self, query: str) -> list[float]:
        self.queries.append(query)
        return [0.0]


def _service(
    conversations: FakeConversations,
    min_score: float,
    embeddings: FakeEmbeddings | None = None,
    ollama: FakeOllama | None = None,
    budget: int = 100_000,
) -> RagService:
    return RagService(
        FakeChunks(),  # type: ignore[arg-type]
        conversations,  # type: ignore[arg-type]
        ollama or FakeOllama(),  # type: ignore[arg-type]
        embeddings or FakeEmbeddings(),  # type: ignore[arg-type]
        None,  # type: ignore[arg-type]
        budget,
        min_score,
    )


def _request() -> ChatRequest:
    return ChatRequest(model="m", messages=[ChatMessage(role="user", content="hello?")])


async def test_chunks_below_the_minimum_score_are_dropped() -> None:
    service = _service(FakeConversations(), min_score=0.6)
    events = [e async for e in service.stream_answer(_request())]
    sources = next(e for e in events if isinstance(e, SourcesEvent)).sources
    assert [s.chunk_index for s in sources] == [0]


async def test_nothing_is_dropped_when_threshold_is_zero() -> None:
    service = _service(FakeConversations(), min_score=0.0)
    events = [e async for e in service.stream_answer(_request())]
    sources = next(e for e in events if isinstance(e, SourcesEvent)).sources
    assert len(sources) == 2


async def test_user_message_and_full_answer_are_saved() -> None:
    conversations = FakeConversations()
    service = _service(conversations, min_score=0.6)
    _ = [e async for e in service.stream_answer(_request())]
    assert conversations.messages == [("user", "hello?"), ("assistant", "Hi there")]


async def test_follow_up_retrieves_with_the_rewritten_query_but_saves_the_original() -> None:
    embeddings, conversations = FakeEmbeddings(), FakeConversations()
    request = ChatRequest(
        model="m",
        messages=[
            ChatMessage(role="user", content="Which planet has the strongest winds?"),
            ChatMessage(role="assistant", content="Neptune."),
            ChatMessage(role="user", content="and the largest?"),
        ],
    )

    _ = [e async for e in _service(conversations, 0.0, embeddings).stream_answer(request)]

    assert embeddings.queries == ["Which planet is the largest?"]
    assert conversations.messages[0] == ("user", "and the largest?")


async def test_first_question_is_embedded_unchanged() -> None:
    embeddings = FakeEmbeddings()
    service = _service(FakeConversations(), 0.0, embeddings)

    _ = [e async for e in service.stream_answer(_request())]

    assert embeddings.queries == ["hello?"]


class SlowConversations(FakeConversations):
    """Saving takes a few event loop steps, like a real database round trip."""

    async def add_message(
        self, conversation_id: int, role: str, content: str, sources: object = ()
    ) -> None:
        for _ in range(5):
            await asyncio.sleep(0)
        await super().add_message(conversation_id, role, content, sources)


class HangingOllama(FakeOllama):
    async def stream_chat(
        self,
        model: str,
        messages: Sequence[Mapping[str, str]],
        temperature: float,
        think: bool | None,
    ) -> AsyncIterator[str]:
        yield "partial"
        await asyncio.sleep(60)


async def test_partial_answer_survives_repeated_cancellation() -> None:
    conversations = SlowConversations()
    service = _service(conversations, 0.0, ollama=HangingOllama())
    got_token = asyncio.Event()

    async def consume() -> None:
        async for event in service.stream_answer(_request()):
            if event.type == "token":
                got_token.set()

    client = asyncio.create_task(consume())
    await got_token.wait()
    # The server (anyio) repeats the cancellation on every loop step until the task ends.
    while not client.done():
        client.cancel()
        await asyncio.sleep(0)
    for _ in range(20):
        await asyncio.sleep(0)

    assert conversations.messages[-1] == ("assistant", "partial")


async def test_long_history_is_trimmed_and_reported() -> None:
    history = [
        ChatMessage(role="user" if i % 2 == 0 else "assistant", content=f"{i} " + "x" * 3000)
        for i in range(20)
    ]
    question = ChatMessage(role="user", content="And what is the final answer to all of this?")
    request = ChatRequest(model="m", messages=[*history, question])

    events = [
        e async for e in _service(FakeConversations(), 0.0, budget=7000).stream_answer(request)
    ]

    sources = next(e for e in events if isinstance(e, SourcesEvent))
    assert 0 < sources.dropped_messages < 20
    assert isinstance(events[-1], DoneEvent)


async def test_too_long_question_is_reported_as_an_error() -> None:
    request = ChatRequest(model="m", messages=[ChatMessage(role="user", content="x" * 90_000)])
    events = [
        e async for e in _service(FakeConversations(), 0.0, budget=7000).stream_answer(request)
    ]
    assert isinstance(events[-1], ErrorEvent)
    assert "too long" in events[-1].message


async def test_citation_without_a_source_is_reported() -> None:
    class Citing(FakeOllama):
        async def stream_chat(
            self,
            model: str,
            messages: Sequence[Mapping[str, str]],
            temperature: float,
            think: bool | None,
        ) -> AsyncIterator[str]:
            yield "Yes [1], and [7]."

    service = _service(FakeConversations(), 0.0, ollama=Citing())
    events = [e async for e in service.stream_answer(_request())]
    assert events[-1] == DoneEvent(invalid_citations=[7])
