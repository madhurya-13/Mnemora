"""Milestone 10: AI evaluation framework, metrics and dashboard API tests."""

from __future__ import annotations

import asyncio
from uuid import UUID

import httpx
import pytest
from sqlalchemy import func, select

from app.evaluation import metrics, runner
from app.main import app
from app.models.evaluation import EvaluationCaseResult, EvaluationRun
from app.models.memory import Memory
from app.models.user import User

_cookies = httpx.Cookies()


def request(method: str, path: str, *, cookies: httpx.Cookies | None = None, **kwargs):
    jar = cookies if cookies is not None else _cookies

    async def run():
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test", cookies=jar
        ) as client:
            response = await client.request(method, path, **kwargs)
            jar.update(response.cookies)
            return response

    return asyncio.run(run())


@pytest.fixture(autouse=True)
def clean_cookie():
    _cookies.clear()
    yield
    _cookies.clear()


# --------------------------------------------------------------------------- #
# Metric functions
# --------------------------------------------------------------------------- #
def test_metric_functions_match_their_definitions():
    ranked = ["a", "b", "c", "d"]
    relevant = {"a", "c"}
    assert metrics.precision_at_k(ranked, relevant, 2) == 0.5
    assert metrics.recall_at_k(ranked, relevant, 2) == 0.5
    assert metrics.reciprocal_rank(ranked, relevant) == 1.0
    assert metrics.reciprocal_rank(["x", "c"], relevant) == 0.5
    assert metrics.reciprocal_rank(["x", "y"], relevant) == 0.0
    graded = {"a": 3.0, "c": 1.0}
    assert metrics.ndcg_at_k(["a", "c"], graded, 2) == pytest.approx(1.0)
    assert metrics.ndcg_at_k(["c", "a"], graded, 2) < 1.0
    precision, recall = metrics.set_precision_recall({"a", "b"}, {"a"})
    assert precision == 0.5 and recall == 1.0


def test_datasets_are_synthetic_and_documented():
    from app.evaluation import datasets

    assert datasets.DATASET_VERSION
    assert set(datasets.DATASETS) == {
        "memory_extraction",
        "retrieval",
        "conflict",
        "graph",
        "adaptive",
        "agent",
    }
    for meta in datasets.DATASETS.values():
        assert meta["cases"] > 0
        assert meta["description"]


# --------------------------------------------------------------------------- #
# Suites through the API
# --------------------------------------------------------------------------- #
def test_evaluation_datasets_endpoint_lists_real_suites():
    result = request("GET", "/api/v1/evaluation/datasets")
    assert result.status_code == 200
    suites = {item["suite"] for item in result.json()}
    assert "retrieval" in suites and "agent" in suites


def test_evaluation_run_is_persisted_with_real_metrics(temporary_database):
    result = request(
        "POST",
        "/api/v1/evaluation/run",
        json={"suites": ["memory_extraction", "retrieval", "conflict"]},
    )
    assert result.status_code == 201, result.text
    runs = result.json()
    assert len(runs) == 3
    by_suite = {run["suite"]: run for run in runs}
    assert by_suite["retrieval"]["metrics"]["cases"] == 5
    assert 0.0 <= by_suite["retrieval"]["metrics"]["mrr"] <= 1.0
    assert by_suite["memory_extraction"]["cases_passed"] > 0
    assert by_suite["conflict"]["metrics"]["cases"] == 5
    for run in runs:
        assert run["cases_total"] > 0
        assert run["status"] in {"completed", "partial"}

    run_id = by_suite["retrieval"]["run_id"]
    detail = request("GET", f"/api/v1/evaluation/runs/{run_id}")
    assert detail.status_code == 200
    payload = detail.json()
    assert len(payload["cases"]) == payload["cases_total"]
    assert payload["metrics"]["precision_at_k"] >= 0

    with temporary_database["factory"]() as db:
        stored = db.get(EvaluationRun, UUID(run_id))
        assert stored is not None and stored.status in {"completed", "partial"}
        case_count = db.scalar(
            select(func.count()).select_from(EvaluationCaseResult).where(
                EvaluationCaseResult.run_id == stored.run_id
            )
        )
        assert case_count == stored.cases_total
        # The synthetic evaluation user must be gone; real users remain.
        synthetic = db.scalar(
            select(func.count()).select_from(User).where(User.username == "Evaluation")
        )
        assert synthetic == 0
        assert db.scalar(select(func.count()).select_from(Memory)) == 0


def test_graph_and_adaptive_suites_produce_real_cases():
    graph = request("POST", "/api/v1/evaluation/run", json={"suites": ["graph", "adaptive"]})
    assert graph.status_code == 201, graph.text
    by_suite = {run["suite"]: run for run in graph.json()}
    assert by_suite["graph"]["cases_total"] >= 4
    assert by_suite["graph"]["metrics"]["multi_hop_depth"] >= 2
    assert by_suite["adaptive"]["cases_total"] == 4
    assert by_suite["adaptive"]["metrics"]["one_off_overgeneralisation"] == 0


def test_agent_suite_runs_allowlisted_tools_only():
    result = request("POST", "/api/v1/evaluation/run", json={"suites": ["agent"]})
    assert result.status_code == 201, result.text
    run = result.json()[0]
    assert run["metrics"]["tool_policy_valid"] is True
    assert run["metrics"]["cases"] == 4
    assert all(
        tool in {
            "memory_search", "preference_lookup", "memory_audit", "memory_proposal",
            "knowledge_graph_search", "calculator", "document_analysis",
            "report_generation", "progress_summary", "project_analysis", "web_research",
        }
        for case in run["cases"]
        for tool in case["observed"].get("tools", [])
    )


def test_evaluation_summary_and_compare():
    first = request("POST", "/api/v1/evaluation/run", json={"suites": ["retrieval"]}).json()[0]
    second = request("POST", "/api/v1/evaluation/run", json={"suites": ["retrieval"]}).json()[0]
    summary = request("GET", "/api/v1/evaluation/summary")
    assert summary.status_code == 200
    body = summary.json()
    assert body["total_runs"] >= 2
    assert "retrieval" in body["latest"]
    assert len(body["history"]["retrieval"]) >= 2

    compare = request(
        "GET",
        "/api/v1/evaluation/compare",
        params=[("run_ids", first["run_id"]), ("run_ids", second["run_id"])],
    )
    assert compare.status_code == 200
    runs = compare.json()["runs"]
    assert len(runs) == 2
    assert runs[0]["suite"] == "retrieval"


def test_evaluation_runs_are_owner_scoped(temporary_database):
    created = request("POST", "/api/v1/evaluation/run", json={"suites": ["retrieval"]}).json()[0]
    run_id = created["run_id"]

    other = httpx.Cookies()
    forbidden = request("GET", f"/api/v1/evaluation/runs/{run_id}", cookies=other)
    assert forbidden.status_code == 404
    # The other session sees its own (empty) list, never the first owner's run.
    listing = request("GET", "/api/v1/evaluation/runs", cookies=other)
    assert listing.status_code == 200
    assert listing.json()["total"] == 0
    other.clear()


def test_unknown_suite_is_rejected():
    result = request("POST", "/api/v1/evaluation/run", json={"suites": ["nonexistent"]})
    assert result.status_code == 422
