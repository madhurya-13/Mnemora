"""Owner-scoped AI evaluation API backing the evaluation dashboard."""

from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import settings
from app.database.db import get_db
from app.evaluation import datasets, runner
from app.models.evaluation import EvaluationRun
from app.models.user import User
from app.schemas.evaluation import (
    DatasetResponse,
    EvaluationRunList,
    EvaluationRunRequest,
    EvaluationRunResponse,
)
from app.security.rate_limit import write_rate_limit
from app.services.session_service import get_current_user

router = APIRouter(prefix="/api/v1/evaluation", tags=["evaluation"])


@router.get("/datasets", response_model=list[DatasetResponse])
def list_datasets(user: User = Depends(get_current_user)) -> list[DatasetResponse]:
    del user
    return [
        DatasetResponse(suite=suite, **meta) for suite, meta in datasets.DATASETS.items()
    ]


@router.post(
    "/run",
    response_model=list[EvaluationRunResponse],
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(write_rate_limit)],
)
async def run_evaluation(
    payload: EvaluationRunRequest,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> list[EvaluationRunResponse]:
    if not settings.evaluation_enabled:
        raise HTTPException(status_code=503, detail="Evaluation is disabled.")
    try:
        run_ids = await runner.run_suites(db, user.user_id, payload.suites, mode=payload.mode)
    except runner.EvaluationError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    runs = [db.get(EvaluationRun, run_id) for run_id in run_ids]
    return [
        EvaluationRunResponse(**runner.run_payload(db, run, include_cases=True))
        for run in runs
        if run is not None
    ]


@router.get("/runs", response_model=EvaluationRunList)
def list_runs(
    suite: str | None = Query(default=None, max_length=40),
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> EvaluationRunList:
    statement = select(EvaluationRun).where(EvaluationRun.user_id == user.user_id)
    if suite:
        statement = statement.where(EvaluationRun.suite == suite)
    runs = db.scalars(
        statement.order_by(EvaluationRun.created_at.desc()).limit(limit).offset(offset)
    ).all()
    total_statement = select(func.count()).select_from(EvaluationRun).where(
        EvaluationRun.user_id == user.user_id
    )
    if suite:
        total_statement = total_statement.where(EvaluationRun.suite == suite)
    total = int(db.scalar(total_statement) or 0)
    return EvaluationRunList(
        items=[EvaluationRunResponse(**runner.run_payload(db, run)) for run in runs],
        total=total,
    )


@router.get("/summary")
def summary(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    return runner.summary_payload(db, user.user_id)


@router.get("/compare")
def compare_runs(
    run_ids: list[UUID] = Query(..., min_length=1, max_length=6),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    runs = []
    for run_id in run_ids:
        run = db.get(EvaluationRun, run_id)
        if run is None or run.user_id != user.user_id:
            raise HTTPException(status_code=404, detail="Evaluation run not found.")
        runs.append(runner.run_payload(db, run))
    return {"runs": runs}


@router.get("/runs/{run_id}", response_model=EvaluationRunResponse)
def get_run(
    run_id: UUID,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> EvaluationRunResponse:
    run = db.get(EvaluationRun, run_id)
    if run is None or run.user_id != user.user_id:
        raise HTTPException(status_code=404, detail="Evaluation run not found.")
    return EvaluationRunResponse(**runner.run_payload(db, run, include_cases=True))
