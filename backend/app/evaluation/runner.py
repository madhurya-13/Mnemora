"""Evaluation orchestration and persistence.

Synthetic data is written to a dedicated, throw-away evaluation user and removed
afterwards, so evaluation can never read or pollute a real user's memories or
graph. Run metadata and case results are stored for the dashboard under the
requesting owner.
"""

from __future__ import annotations

import logging
import secrets
import time
from datetime import datetime, timezone
from uuid import UUID

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.config import settings
from app.evaluation.datasets import DATASET_VERSION, SUITE_NAMES
from app.evaluation.suites import SUITE_RUNNERS, CaseOutcome, SuiteOutcome
from app.models.evaluation import EvaluationCaseResult, EvaluationRun
from app.models.memory import MemoryVectorOutbox
from app.models.user import User

logger = logging.getLogger(__name__)


class EvaluationError(RuntimeError):
    pass


def _create_evaluation_user(db: Session) -> User:
    user = User(
        guest_session_hash=f"evaluation-{secrets.token_hex(32)}",
        username="Evaluation",
        role="guest",
        is_active=True,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


def _cleanup_evaluation_user(db: Session, user_id: UUID) -> None:
    try:
        db.execute(delete(MemoryVectorOutbox).where(MemoryVectorOutbox.user_id == user_id))
        user = db.get(User, user_id)
        if user is not None:
            db.delete(user)
        db.commit()
    except Exception as error:  # cleanup failure is logged, never hidden
        db.rollback()
        logger.warning("Evaluation cleanup incomplete (%s).", type(error).__name__)


def _persist_case(db: Session, run_id: UUID, owner_id: UUID, outcome: CaseOutcome) -> None:
    db.add(
        EvaluationCaseResult(
            run_id=run_id,
            user_id=owner_id,
            name=outcome.name[:160],
            case_key=outcome.case_key[:120],
            status=outcome.status,
            score=outcome.score,
            latency_ms=outcome.latency_ms,
            expected=outcome.expected or {},
            observed=outcome.observed or {},
            detail=outcome.detail,
        )
    )


async def run_suite(db: Session, owner_id: UUID, suite: str, *, mode: str = "auto") -> UUID:
    if suite not in SUITE_RUNNERS:
        raise EvaluationError(f"Unknown evaluation suite: {suite}")
    if not settings.evaluation_enabled:
        raise EvaluationError("Evaluation is disabled (EVALUATION_ENABLED=false).")

    run = EvaluationRun(
        user_id=owner_id,
        suite=suite,
        mode=mode,
        status="running",
        dataset_name=DATASET_VERSION,
        metrics={},
        config={
            "suite": suite,
            "mode": mode,
            "dataset": DATASET_VERSION,
            "provider_configured": bool(settings.google_api_key.strip()),
        },
    )
    db.add(run)
    db.commit()
    db.refresh(run)

    evaluation_user = _create_evaluation_user(db)
    started = time.perf_counter()
    outcome: SuiteOutcome | None = None
    error_message: str | None = None
    try:
        outcome = await SUITE_RUNNERS[suite](db, evaluation_user.user_id)
    except Exception as error:
        db.rollback()
        error_message = f"{type(error).__name__}: {str(error)[:240]}"
        logger.exception("Evaluation suite %s failed (%s).", suite, type(error).__name__)
    finally:
        _cleanup_evaluation_user(db, evaluation_user.user_id)

    run = db.get(EvaluationRun, run.run_id)
    if run is None:
        return run_id_fallback(run)
    run.duration_ms = round((time.perf_counter() - started) * 1000, 2)
    run.completed_at = datetime.now(timezone.utc)

    if outcome is None:
        run.status = "failed"
        run.error = error_message or "Evaluation failed."
        run.cases_total = 0
    else:
        run.cases_total = len(outcome.cases)
        run.cases_passed = sum(1 for case in outcome.cases if case.status == "passed")
        run.cases_failed = sum(1 for case in outcome.cases if case.status == "failed")
        run.cases_skipped = sum(1 for case in outcome.cases if case.status == "skipped")
        run.metrics = {**outcome.metrics, "notes": outcome.notes}
        run.status = "partial" if run.cases_skipped else "completed"
        run.error = None
        for case in outcome.cases[: settings.evaluation_max_cases]:
            _persist_case(db, run.run_id, owner_id, case)
    db.commit()
    return run.run_id


def run_id_fallback(run: EvaluationRun) -> UUID:
    """The run row was deleted concurrently; surface a clear error instead of crashing."""
    raise EvaluationError("The evaluation run disappeared before it could be recorded.")


async def run_suites(db: Session, owner_id: UUID, suites: list[str] | None = None, *, mode: str = "auto") -> list[UUID]:
    selected = suites or list(SUITE_NAMES)
    unknown = [suite for suite in selected if suite not in SUITE_RUNNERS]
    if unknown:
        raise EvaluationError(f"Unknown evaluation suite(s): {', '.join(unknown)}")
    return [await run_suite(db, owner_id, suite, mode=mode) for suite in selected]


def run_payload(db: Session, run: EvaluationRun, *, include_cases: bool = False) -> dict:
    payload = {
        "run_id": str(run.run_id),
        "suite": run.suite,
        "mode": run.mode,
        "status": run.status,
        "dataset_name": run.dataset_name,
        "cases_total": run.cases_total,
        "cases_passed": run.cases_passed,
        "cases_failed": run.cases_failed,
        "cases_skipped": run.cases_skipped,
        "duration_ms": run.duration_ms,
        "metrics": run.metrics or {},
        "config": run.config or {},
        "notes": run.error,
        "created_at": run.created_at.isoformat() if run.created_at else None,
        "completed_at": run.completed_at.isoformat() if run.completed_at else None,
    }
    if include_cases:
        rows = db.scalars(
            select(EvaluationCaseResult)
            .where(EvaluationCaseResult.run_id == run.run_id)
            .order_by(EvaluationCaseResult.created_at)
        ).all()
        payload["cases"] = [
            {
                "case_id": str(row.case_id),
                "name": row.name,
                "case_key": row.case_key,
                "status": row.status,
                "score": row.score,
                "latency_ms": row.latency_ms,
                "expected": row.expected,
                "observed": row.observed,
                "detail": row.detail,
            }
            for row in rows
        ]
    return payload


def summary_payload(db: Session, owner_id: UUID) -> dict:
    runs = db.scalars(
        select(EvaluationRun)
        .where(EvaluationRun.user_id == owner_id)
        .order_by(EvaluationRun.created_at.desc())
        .limit(60)
    ).all()
    latest: dict[str, dict] = {}
    history: dict[str, list[dict]] = {}
    for run in runs:
        entry = {
            "run_id": str(run.run_id),
            "status": run.status,
            "created_at": run.created_at.isoformat() if run.created_at else None,
            "cases_passed": run.cases_passed,
            "cases_failed": run.cases_failed,
            "cases_skipped": run.cases_skipped,
            "duration_ms": run.duration_ms,
            "metrics": run.metrics or {},
        }
        latest.setdefault(run.suite, entry)
        history.setdefault(run.suite, []).append(entry)
    return {
        "suites": list(SUITE_NAMES),
        "total_runs": len(runs),
        "latest": latest,
        "history": {key: list(reversed(value))[:10] for key, value in history.items()},
    }
