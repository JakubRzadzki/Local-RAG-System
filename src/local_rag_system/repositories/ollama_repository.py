"""Thin wrapper around the official async ``ollama`` client."""

import logging
from collections.abc import AsyncIterator, Iterator, Mapping, Sequence
from contextlib import contextmanager

import httpx
from ollama import AsyncClient, ChatResponse, ResponseError

from local_rag_system.exceptions import (
    ModelNotFoundError,
    OllamaResponseError,
    OllamaTimeoutError,
    OllamaUnavailableError,
)
from local_rag_system.repositories.records import OllamaModelRecord

logger = logging.getLogger(__name__)


@contextmanager
def _domain_errors(model: str = "") -> Iterator[None]:
    """Translate client and network errors into domain exceptions."""
    try:
        yield
    except ResponseError as exc:
        if exc.status_code == 404 and model:
            raise ModelNotFoundError(
                f"Model '{model}' is not installed. Run: ollama pull {model}"
            ) from exc
        raise OllamaResponseError(exc.error) from exc
    except httpx.TimeoutException as exc:
        raise OllamaTimeoutError(
            "Ollama did not respond in time. Check that it is not stuck, or raise "
            "RAG_OLLAMA_TIMEOUT_SECONDS if the model needs longer to load."
        ) from exc
    except (httpx.HTTPError, ConnectionError) as exc:
        raise OllamaUnavailableError(str(exc) or "Cannot reach Ollama.") from exc


class OllamaRepository:
    """All communication with the local Ollama server lives here."""

    def __init__(self, client: AsyncClient, num_ctx: int) -> None:
        self._client = client
        # Used for every chat call: Ollama reloads a model when its context size changes.
        self._num_ctx = num_ctx

    async def list_models(self) -> list[OllamaModelRecord]:
        with _domain_errors():
            listing = await self._client.list()
            records: list[OllamaModelRecord] = []
            for model in listing.models:
                if not model.model:
                    continue
                details = model.details
                records.append(
                    OllamaModelRecord(
                        name=model.model,
                        size_bytes=model.size or 0,
                        family=(details.family if details else None) or "",
                        parameter_size=(details.parameter_size if details else None) or "",
                        quantization=(details.quantization_level if details else None) or "",
                        capabilities=await self._capabilities(model.model),
                    )
                )
            return records

    async def capabilities(self, model: str) -> tuple[str, ...]:
        with _domain_errors(model):
            return await self._capabilities(model)

    async def _capabilities(self, model: str) -> tuple[str, ...]:
        info = await self._client.show(model)
        return tuple(info.capabilities or ())

    async def embed(self, model: str, texts: Sequence[str]) -> list[list[float]]:
        with _domain_errors(model):
            response = await self._client.embed(model=model, input=list(texts))
        return [list(vector) for vector in response.embeddings]

    async def stream_chat(
        self,
        model: str,
        messages: Sequence[Mapping[str, str]],
        temperature: float,
        think: bool | None,
    ) -> AsyncIterator[str]:
        """Yield the assistant's answer token by token."""
        with _domain_errors(model):
            stream = await self._client.chat(
                model=model,
                messages=list(messages),
                stream=True,
                think=think,
                options={"temperature": temperature, "num_ctx": self._num_ctx},
            )
            async for part in stream:
                if part.message.content:
                    yield part.message.content
                if part.done:
                    self._log_usage(model, part)

    async def chat_once(
        self,
        model: str,
        messages: Sequence[Mapping[str, str]],
        think: bool | None,
        max_tokens: int,
    ) -> str:
        """Run a short, deterministic, non-streaming completion."""
        with _domain_errors(model):
            response = await self._client.chat(
                model=model,
                messages=list(messages),
                think=think,
                options={
                    "temperature": 0.0,
                    "num_predict": max_tokens,
                    "num_ctx": self._num_ctx,
                },
            )
        return response.message.content or ""

    def _log_usage(self, model: str, part: ChatResponse) -> None:
        """Log real token counts, so an overflowing context is visible instead of silent."""
        prompt, answer = part.prompt_eval_count or 0, part.eval_count or 0
        full = prompt + answer >= self._num_ctx
        logger.log(
            logging.WARNING if full else logging.INFO,
            "%s: prompt %d + answer %d tokens of num_ctx %d%s",
            model,
            prompt,
            answer,
            self._num_ctx,
            " - context is full, raise RAG_NUM_CTX" if full else "",
        )
