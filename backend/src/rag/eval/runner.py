from __future__ import annotations

import asyncio
import json
import subprocess
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from rag.core.logging import get_logger
from rag.db import SessionLocal
from rag.eval.faithfulness import answer_faithfulness
from rag.eval.metrics import RetrievalResult, aggregate
from rag.eval.ragas_runner import run_ragas
from rag.eval.test_set import TestCase, load_test_set
from rag.generation.answer import generate_answer
from rag.models import EvalRun
from rag.retrieval.hybrid import retrieve
from rag.retrieval.scope import ADMIN_ROLE

log = get_logger(__name__)


@dataclass
class _CaseResult:
    question: str
    expected: list[str]
    retrieved: list[str]
    answer: str
    faithfulness: float


def _git_sha() -> str | None:
    try:
        # git is intentionally resolved through PATH: the image installs it without
        # a fixed prefix, and the SHA is optional metadata, so a missing git just
        # yields None rather than failing the eval run.
        return (
            subprocess.check_output(
                ["git", "rev-parse", "--short", "HEAD"],  # noqa: S607
                stderr=subprocess.DEVNULL,
            )
            .decode()
            .strip()
        )
    except Exception:
        return None


async def _run_case(
    session: AsyncSession,
    case: TestCase,
    top_k: int,
    org_id: UUID,
) -> _CaseResult:
    # The eval harness is a system-level process, not a signed-in user, so it
    # runs with admin visibility inside the one organization under test.
    chunks = await retrieve(session, case.question, org_id=org_id, role=ADMIN_ROLE, top_k=top_k)
    # Uploads have no arXiv id, so they cannot participate in an arXiv-id-keyed
    # metric. Dropping them keeps the denominator honest instead of scoring a
    # retrieved document as a miss against an expected-id set.
    retrieved = [c.arxiv_id for c in chunks if c.arxiv_id is not None]
    answer, lookup = await generate_answer(case.question, chunks)
    faith = await answer_faithfulness(answer, lookup) if answer else 0.0
    log.info(
        "eval_case",
        q=case.question[:80],
        expected=case.expected_arxiv_ids,
        retrieved=retrieved,
        faithfulness=round(faith, 3),
    )
    return _CaseResult(
        question=case.question,
        expected=case.expected_arxiv_ids,
        retrieved=retrieved,
        answer=answer,
        faithfulness=faith,
    )


async def run_eval(
    test_set_path: Path,
    out_dir: Path,
    *,
    org_id: UUID,
    top_k: int = 5,
    use_ragas: bool = True,
) -> dict[str, object]:
    """Benchmark retrieval and generation over one organization's corpus.

    `org_id` is required: results are now org-scoped, so a cross-tenant run would
    report near-zero recall rather than a meaningful metric.
    """
    cases = load_test_set(test_set_path)
    if not cases:
        raise FileNotFoundError(
            f"no test cases found at {test_set_path}. "
            "Add a JSONL file with one {'question': ..., 'expected_arxiv_ids': [...]} per line."
        )

    async with SessionLocal() as session:
        case_results = await asyncio.gather(*(_run_case(session, c, top_k, org_id) for c in cases))

    retrieval_results = [
        RetrievalResult(
            retrieved_arxiv_ids=cr.retrieved,
            expected_arxiv_ids=set(cr.expected),
        )
        for cr in case_results
    ]
    custom = aggregate(retrieval_results, top_k)
    faithfulness_mean = sum(cr.faithfulness for cr in case_results) / max(len(case_results), 1)

    ragas = None
    if use_ragas:
        # RAGAS needs a single ground truth string per question; concatenate expected paper IDs.
        ragas = await run_ragas(
            questions=[cr.question for cr in case_results],
            answers=[cr.answer for cr in case_results],
            contexts=[cr.retrieved for cr in case_results],
            ground_truths=[", ".join(cr.expected) for cr in case_results],
        )

    metrics: dict[str, object] = {
        "n": custom["n"],
        "precision_at_5": round(custom["precision_at_k"], 4),
        "recall_at_5": round(custom["recall_at_k"], 4),
        "mrr": round(custom["mrr"], 4),
        "faithfulness": round(faithfulness_mean, 4),
        "ragas_context_precision": None if ragas is None else ragas.context_precision,
        "ragas_context_recall": None if ragas is None else ragas.context_recall,
        "ragas_answer_relevancy": None if ragas is None else ragas.answer_relevancy,
        "ragas_faithfulness": None if ragas is None else ragas.faithfulness,
    }

    await asyncio.to_thread(out_dir.mkdir, parents=True, exist_ok=True)
    timestamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    git_sha = _git_sha()
    # Annotated because `dict` is invariant: an inferred
    # `dict[str, int | str | ...]` would not be assignable to the declared
    # `dict[str, object]` return type.
    payload: dict[str, object] = {
        "created_at": timestamp,
        "git_sha": git_sha,
        "top_k": top_k,
        "metrics": metrics,
        "cases": [asdict(cr) for cr in case_results],
    }
    json_path = out_dir / f"eval-{timestamp}.json"
    json_path.write_text(json.dumps(payload, indent=2))

    latest = out_dir / "latest.json"
    latest.write_text(json.dumps(payload, indent=2))

    async with SessionLocal() as session:
        session.add(
            EvalRun(
                org_id=org_id,
                git_sha=git_sha,
                config_json=json.dumps({"top_k": top_k}),
                metrics_json=json.dumps(metrics),
            )
        )
        await session.commit()

    log.info("eval_done", **{k: v for k, v in metrics.items() if v is not None})
    return payload
