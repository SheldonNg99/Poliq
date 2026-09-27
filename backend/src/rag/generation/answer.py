from __future__ import annotations

import json
from collections.abc import AsyncIterator
from dataclasses import dataclass, field

from rag.core.llm import claude_message, claude_stream
from rag.core.logging import get_logger
from rag.generation.citations import parse_markers, resolve_citations
from rag.generation.guardrails import score_grounding
from rag.generation.prompts import SYSTEM_PROMPT, build_user_message
from rag.schemas import ChunkOut, CitationOut, GroundingScore

log = get_logger(__name__)

NO_SOURCES_ANSWER = "I have no retrieved sources to answer from."


@dataclass
class AnswerResult:
    """Everything a finished generation produced, for the caller to persist.

    The answer text used to exist only as the concatenation of the `token`
    deltas, which the browser reassembled and the server then threw away, so a
    chat could not be recorded. The caller now owns one of these and hands it to
    `stream_answer`, which fills it in as it goes.

    It is owned by the caller rather than returned, because an async generator
    cannot hand back a value on the failure path: if the model errors halfway
    through, the `return` never runs. Mutating a caller's object keeps a partial
    answer reachable so the failure can be recorded alongside it.
    """

    answer: str = ""
    citations: list[CitationOut] = field(default_factory=list)
    grounding: list[GroundingScore] = field(default_factory=list)


async def stream_answer(
    query: str,
    chunks: list[ChunkOut],
    result: AnswerResult | None = None,
) -> AsyncIterator[dict[str, str]]:
    """Yield SSE events: many `token` events, then one `citations` event, then `grounding`.

    Caller is expected to wrap with `sources` (first) and `done` (last) events,
    and to pass an `AnswerResult` when the exchange is to be recorded: the events
    alone are not enough, because the full answer is never sent as one value.
    """
    out = result if result is not None else AnswerResult()
    if not chunks:
        out.answer = NO_SOURCES_ANSWER
        yield {
            "event": "token",
            "data": json.dumps({"text": out.answer}),
        }
        yield {"event": "citations", "data": json.dumps({"citations": []})}
        yield {"event": "grounding", "data": json.dumps({"grounding": []})}
        return

    user_msg, lookup = build_user_message(query, chunks)

    collected: list[str] = []
    async for delta in claude_stream(
        SYSTEM_PROMPT,
        [{"role": "user", "content": user_msg}],
        max_tokens=900,
        temperature=0.2,
    ):
        collected.append(delta)
        out.answer += delta
        yield {"event": "token", "data": json.dumps({"text": delta})}

    citations = resolve_citations(parse_markers(out.answer), lookup)
    out.citations = citations
    yield {
        "event": "citations",
        "data": json.dumps({"citations": [c.model_dump(mode="json") for c in citations]}),
    }

    grounding = await score_grounding(out.answer, lookup)
    out.grounding = grounding
    yield {
        "event": "grounding",
        "data": json.dumps({"grounding": [g.model_dump(mode="json") for g in grounding]}),
    }

    log.info(
        "answer_complete",
        len=len(out.answer),
        citations=len(citations),
        grounded=sum(1 for g in grounding if g.grounded),
        total_claims=len(grounding),
    )


async def generate_answer(
    query: str,
    chunks: list[ChunkOut],
) -> tuple[str, dict[str, ChunkOut]]:
    """Non-streaming variant for evals and scripted use. Returns (answer_text, marker_lookup)."""
    if not chunks:
        return "", {}
    user_msg, lookup = build_user_message(query, chunks)
    answer = await claude_message(
        SYSTEM_PROMPT,
        [{"role": "user", "content": user_msg}],
        max_tokens=900,
        temperature=0.2,
    )
    return answer, lookup
