from __future__ import annotations

import inspect
from collections.abc import AsyncIterator, Iterable
from functools import lru_cache
from typing import Any, cast

from anthropic import AsyncAnthropic
from anthropic.resources.messages import AsyncMessages
from anthropic.types import MessageParam
from openai import AsyncOpenAI
from tenacity import (
    AsyncRetrying,
    retry_if_exception_type,
    stop_after_attempt,
    wait_exponential,
)

from rag.core.config import settings
from rag.core.logging import get_logger

log = get_logger(__name__)


class LLMError(Exception):
    pass


# anthropic 1.x dropped `temperature` from the whole Messages surface, so
# `messages.create`/`messages.stream` raise TypeError when it is passed. The
# dependency is only floored (`anthropic>=0.40`), so an image may resolve either
# major. Probe the installed signature once instead of hard-coding a range, and
# let the provider default stand in on 1.x where the knob no longer exists.
_MESSAGES_ACCEPT_TEMPERATURE = "temperature" in inspect.signature(AsyncMessages.create).parameters

if not _MESSAGES_ACCEPT_TEMPERATURE:
    log.warning("anthropic.messages has no temperature parameter; using the provider default")


def _sampling(temperature: float) -> dict[str, Any]:
    """Return the sampling kwargs this SDK version actually accepts."""
    if not _MESSAGES_ACCEPT_TEMPERATURE:
        return {}
    return {"temperature": temperature}


def _msg_params(messages: list[dict[str, Any]]) -> Iterable[MessageParam]:
    """The SDK types `messages` as `MessageParam`; ours stay dict-shaped."""
    return cast("Iterable[MessageParam]", messages)


@lru_cache(maxsize=1)
def anthropic_client() -> AsyncAnthropic:
    if not settings.anthropic_api_key:
        raise LLMError("ANTHROPIC_API_KEY not set")
    return AsyncAnthropic(api_key=settings.anthropic_api_key)


@lru_cache(maxsize=1)
def openai_client() -> AsyncOpenAI:
    if not settings.openai_api_key:
        raise LLMError("OPENAI_API_KEY not set")
    return AsyncOpenAI(api_key=settings.openai_api_key)


_RETRY = AsyncRetrying(
    stop=stop_after_attempt(4),
    wait=wait_exponential(multiplier=1, min=1, max=20),
    retry=retry_if_exception_type((TimeoutError, ConnectionError)),
    reraise=True,
)


async def embed_texts(texts: list[str]) -> list[list[float]]:
    if not texts:
        return []
    client = openai_client()
    async for attempt in _RETRY:
        with attempt:
            resp = await client.embeddings.create(
                model=settings.openai_embedding_model,
                input=texts,
            )
            return [d.embedding for d in resp.data]
    raise LLMError("embed_texts retries exhausted")


async def embed_query(text: str) -> list[float]:
    out = await embed_texts([text])
    return out[0]


async def claude_message(
    system: str,
    messages: list[dict[str, Any]],
    *,
    max_tokens: int = 1024,
    temperature: float = 0.2,
) -> str:
    client = anthropic_client()
    async for attempt in _RETRY:
        with attempt:
            resp = await client.messages.create(
                model=settings.anthropic_model,
                system=system,
                messages=_msg_params(messages),
                max_tokens=max_tokens,
                **_sampling(temperature),
            )
            # `getattr` rather than `block.text`: the content union is wider than
            # TextBlock and the filter above is what narrows it at runtime.
            return "".join(
                str(getattr(block, "text", ""))
                for block in resp.content
                if getattr(block, "type", "") == "text"
            )
    raise LLMError("claude_message retries exhausted")


async def claude_stream(
    system: str,
    messages: list[dict[str, Any]],
    *,
    max_tokens: int = 1024,
    temperature: float = 0.2,
) -> AsyncIterator[str]:
    client = anthropic_client()
    async with client.messages.stream(
        model=settings.anthropic_model,
        system=system,
        messages=_msg_params(messages),
        max_tokens=max_tokens,
        **_sampling(temperature),
    ) as stream:
        async for text in stream.text_stream:
            yield text
