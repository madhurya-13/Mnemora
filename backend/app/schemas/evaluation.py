"""Evaluation API schemas."""

from __future__ import annotations

from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class EvaluationRunRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    suites: list[
        Literal["memory_extraction", "retrieval", "conflict", "graph", "adaptive", "agent"]
    ] | None = Field(default=None, max_length=6)
    mode: Literal["auto"] = "auto"


class EvaluationCaseResponse(BaseModel):
    case_id: UUID
    name: str
    case_key: str
    status: Literal["passed", "failed", "skipped"]
    score: float
    latency_ms: float
    expected: dict
    observed: dict
    detail: str | None = None


class EvaluationRunResponse(BaseModel):
    run_id: str
    suite: str
    mode: str
    status: str
    dataset_name: str
    cases_total: int
    cases_passed: int
    cases_failed: int
    cases_skipped: int
    duration_ms: float
    metrics: dict
    config: dict
    notes: str | None = None
    created_at: str | None = None
    completed_at: str | None = None
    cases: list[EvaluationCaseResponse] = Field(default_factory=list)


class EvaluationRunList(BaseModel):
    items: list[EvaluationRunResponse]
    total: int


class DatasetResponse(BaseModel):
    suite: str
    name: str
    description: str
    cases: int
