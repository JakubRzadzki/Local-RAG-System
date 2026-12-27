"""Orchestration of the retrieval-augmented generation pipeline."""

import asyncio
import contextlib
import logging
from collections.abc import AsyncIterator

from local_rag_system.exceptions import ConversationNotFoundError, RagError, WebSearchError
from local_rag_system.repositories.chunk_repository import ChunkRepository
from local_rag_system.repositories.conversation_repository import ConversationRepository
from local_rag_system.repositories.ollama_repository import OllamaRepository
from local_rag_system.repositories.records import WebResult
from local_rag_system.repositories.web_search_repository import WebSearchRepository
from local_rag_system.schemas.chat import (
    ChatEvent,
    ChatRequest,
    ConversationEvent,
    DoneEvent,
    ErrorEvent,
    PingEvent,
    SourceOut,
    SourcesEvent,
    TokenEvent,
)
from local_rag_system.services.citations import invalid_citations
from local_rag_system.services.context_budget import fit_to_context
from local_rag_system.services.conversation_service import make_title
from local_rag_system.services.embedding_service import EmbeddingService
from local_rag_system.services.prompt_builder import build_messages
from local_rag_system.services.query_rewriter import QueryRewriter

logger = logging.getLogger(__name__)

HEARTBEAT_SECONDS = 10.0
WEB_RESULTS = 5


async def with_heartbeat(
    events: AsyncIterator[ChatEvent], interval: float
) -> AsyncIterator[ChatEvent]:
    """Pass events through, emitting a :class:`PingEvent` whenever ``interval`` s pass quietly.

    Loading a large model can take minutes without producing output; pings keep proxies
    and browsers from treating the idle connection as dead.
    """
    pending: asyncio.Future[ChatEvent] = asyncio.ensure_future(anext(events))
    try:
        while True:
            done, _ = await asyncio.wait({pending}, timeout=interval)
            if not done:
                yield PingEvent()
                continue
            try:
                event = pending.result()
            except StopAsyncIteration:
                return
            yield event
            pending = asyncio.ensure_future(anext(events))
    finally:
        # Stop the pending step and wait for it, so the generator unwinds (and runs its own
        # cleanup, e.g. saving a partial answer) before we close it.
        pending.cancel()
        with contextlib.suppress(asyncio.CancelledError, StopAsyncIteration, Exception):
            await pending
        with contextlib.suppress(RuntimeError):
            await events.aclose()  # type: ignore[attr-defined]


class RagService:
    """retrieve -> build prompt -> stream the answer, persisting the conversation."""

    def __init__(
        self,
        chunks: ChunkRepository,
        conversations: ConversationRepository,
        ollama: OllamaRepository,
        embeddings: EmbeddingService,
        web_search: WebSearchRepository,
        prompt_budget: int,
        min_score: float = 0.0,
    ) -> None:
        self._prompt_budget = prompt_budget
        self._min_score = min_score
        # asyncio keeps only weak references to tasks; this keeps running saves alive.
        self._saves: set[asyncio.Task[None]] = set()
        self._rewriter = QueryRewriter(ollama)
        self._web_search = web_search
        self._chunks = chunks
        self._conversations = conversations
        self._ollama = ollama
        self._embeddings = embeddings

    def stream_answer(self, request: ChatRequest) -> AsyncIterator[ChatEvent]:
        """Stream the answer, interleaved with keep-alive pings while waiting."""
        return with_heartbeat(self._generate(request), HEARTBEAT_SECONDS)

    async def _generate(self, request: ChatRequest) -> AsyncIterator[ChatEvent]:
        """Yield conversation, sources, token and done events.

        Failures are reported in-band as an :class:`ErrorEvent` because the HTTP
        status has already been sent once streaming begins. A partially streamed
        answer (e.g. the user pressed stop) is still saved to the conversation.
        """
        answer: list[str] = []
        sources: list[SourceOut] = []
        conversation_id: int | None = None
        try:
            capabilities = await self._ollama.capabilities(request.model)
            # Thinking models stall before the first token; disable it where supported.
            think = False if "thinking" in capabilities else None

            query = request.messages[-1].content
            conversation_id, title = await self._open_conversation(request, query)
            yield ConversationEvent(id=conversation_id, title=title)
            await self._conversations.add_message(conversation_id, "user", query)

            # Short follow-ups ("and the second one?") are rewritten into standalone
            # queries for retrieval and web search; the prompt still shows the original.
            search_query = await self._rewriter.rewrite(request.model, request.messages, think)
            query_vector = await self._embeddings.embed_query(search_query)
            found = await self._chunks.search(
                query_vector, request.options.top_k, request.options.document_ids
            )
            relevant = [chunk for chunk in found if chunk.score >= self._min_score]
            web_found, web_failed = await self._search_web(request, search_query)
            context = fit_to_context(request.messages, relevant, web_found, self._prompt_budget)
            retrieved, web_results = context.chunks, context.web_results
            if context.dropped_messages:
                logger.info("Left out the %d oldest messages", context.dropped_messages)
            sources = [
                SourceOut(
                    index=number,
                    document_id=chunk.document_id,
                    filename=chunk.filename,
                    chunk_index=chunk.chunk_index,
                    page=chunk.page,
                    score=round(chunk.score, 4),
                    content=chunk.content,
                )
                for number, chunk in enumerate(retrieved, start=1)
            ]
            sources.extend(
                SourceOut(
                    index=len(retrieved) + number,
                    kind="web",
                    filename=result.title or result.url,
                    url=result.url,
                    content=result.snippet,
                )
                for number, result in enumerate(web_results or [], start=1)
            )
            yield SourcesEvent(sources=sources, dropped_messages=context.dropped_messages)

            messages = build_messages(context.history, retrieved, web_results, web_failed)
            async for token in self._ollama.stream_chat(
                request.model, messages, request.options.temperature, think
            ):
                answer.append(token)
                yield TokenEvent(content=token)
            yield DoneEvent(invalid_citations=invalid_citations("".join(answer), len(sources)))
        except RagError as exc:
            yield ErrorEvent(message=_describe(exc))
        except Exception:
            logger.exception("Unexpected error while answering")
            yield ErrorEvent(message="Unexpected error while generating the answer.")
        finally:
            if conversation_id is not None and answer:
                # When the client disconnects, the server cancels this coroutine again at every
                # await. Without the shield the insert below would be cancelled half-way.
                save = asyncio.create_task(
                    self._save_answer(conversation_id, "".join(answer), sources)
                )
                self._saves.add(save)
                save.add_done_callback(self._saves.discard)
                await asyncio.shield(save)

    async def _search_web(
        self, request: ChatRequest, query: str
    ) -> tuple[list[WebResult] | None, bool]:
        """Return ``(results, failed)``; ``results`` is ``None`` when web search is off."""
        if not request.options.web_search:
            return None, False
        try:
            return await self._web_search.search(query, WEB_RESULTS), False
        except WebSearchError:
            logger.warning("Web search failed", exc_info=True)
            return [], True

    async def _open_conversation(self, request: ChatRequest, query: str) -> tuple[int, str]:
        if request.conversation_id is None:
            created = await self._conversations.create(make_title(query), request.model)
            return created.id, created.title
        existing = await self._conversations.get(request.conversation_id)
        if existing is None:
            raise ConversationNotFoundError(f"Conversation {request.conversation_id} not found.")
        return existing.id, existing.title

    async def _save_answer(
        self, conversation_id: int, content: str, sources: list[SourceOut]
    ) -> None:
        try:
            await self._conversations.add_message(
                conversation_id,
                "assistant",
                content,
                [source.model_dump() for source in sources],
            )
        except Exception:
            logger.exception("Could not save the assistant message")


def _describe(exc: RagError) -> str:
    return f"{type(exc).__name__}: {exc}" if str(exc) else type(exc).__name__
