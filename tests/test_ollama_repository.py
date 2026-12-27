"""OllamaRepository against a fake HTTP server (httpx mock transport)."""

import json
from collections.abc import Callable

import httpx
import pytest
from ollama import AsyncClient

from local_rag_system.exceptions import (
    ModelNotFoundError,
    OllamaResponseError,
    OllamaTimeoutError,
    OllamaUnavailableError,
)
from local_rag_system.repositories.ollama_repository import OllamaRepository


def _repository(handler: Callable[[httpx.Request], httpx.Response]) -> OllamaRepository:
    client = AsyncClient(host="http://ollama", transport=httpx.MockTransport(handler))
    return OllamaRepository(client, num_ctx=8192)


async def _chat(repository: OllamaRepository) -> list[str]:
    messages = [{"role": "user", "content": "hi"}]
    return [t async for t in repository.stream_chat("m", messages, 0.2, None)]


async def test_every_chat_call_requests_the_same_context_size() -> None:
    seen: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        seen.append(body["options"]["num_ctx"])
        reply = {"message": {"role": "assistant", "content": "ok"}, "done": True}
        return httpx.Response(200, text=json.dumps(reply) + "\n")

    repository = _repository(handler)
    assert await _chat(repository) == ["ok"]
    assert await repository.chat_once("m", [], None, 10) == "ok"
    assert seen == [8192, 8192]


@pytest.mark.parametrize(("used", "level"), [(100, "INFO"), (8192, "WARNING")])
async def test_token_usage_is_logged(
    caplog: pytest.LogCaptureFixture, used: int, level: str
) -> None:
    reply = {
        "message": {"role": "assistant", "content": "ok"},
        "done": True,
        "prompt_eval_count": used,
        "eval_count": 1,
    }
    with caplog.at_level("INFO", logger="local_rag_system"):
        await _chat(_repository(lambda _: httpx.Response(200, text=json.dumps(reply))))
    (record,) = [r for r in caplog.records if r.name.startswith("local_rag_system")]
    assert record.levelname == level
    assert f"prompt {used}" in record.getMessage()


async def test_silence_becomes_a_timeout_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("", request=request)

    with pytest.raises(OllamaTimeoutError):
        await _chat(_repository(handler))


async def test_other_failures_are_translated() -> None:
    def refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    with pytest.raises(OllamaUnavailableError):
        await _repository(refuse).embed("m", ["x"])
    with pytest.raises(ModelNotFoundError, match="ollama pull m"):
        await _repository(lambda _: httpx.Response(404, json={"error": "no"})).embed("m", ["x"])
    with pytest.raises(OllamaResponseError, match="out of memory"):
        await _chat(_repository(lambda _: httpx.Response(500, json={"error": "out of memory"})))
