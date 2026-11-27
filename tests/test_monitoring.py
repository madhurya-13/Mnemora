"""Milestone 10: health, readiness, monitoring, metrics and index reconciliation."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from uuid import UUID

import httpx
import pytest
from sqlalchemy import select

from app.main import app
from app.memory import reconciliation, vector_store
from app.models.memory import Memory, MemoryExtractionJob, MemoryVectorOutbox
from app.services import monitoring


def request(method: str, path: str, *, cookies: httpx.Cookies | None = None, **kwargs):
    async def run():
        jar = cookies if cookies is not None else httpx.Cookies()
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test", cookies=jar
        ) as client:
            response = await client.request(method, path, **kwargs)
            jar.update(response.cookies)
            return response

    return asyncio.run(run())


def _jar() -> httpx.Cookies:
    return httpx.Cookies()


def test_liveness_readiness_and_status():
    live = request("GET", "/api/v1/system/health")
    assert live.status_code == 200
    assert live.json()["status"] == "ok"
    assert live.json()["uptime_seconds"] >= 0

    ready = request("GET", "/api/v1/system/readiness")
    assert ready.status_code == 200
    assert ready.json()["status"] == "ready"

    status = request("GET", "/api/v1/system/status", cookies=_jar())
    assert status.status_code == 200
    body = status.json()
    assert body["status"] in {"healthy", "degraded"}
    assert body["checks"]["database"]["status"] == "healthy"
    assert "background_workers" in body["checks"]
    # LLM is not configured in tests, which is reported truthfully.
    assert body["checks"]["llm"]["status"] in {"configured", "not_configured"}


def test_metrics_json_and_prometheus_format():
    jar = _jar()
    request("GET", "/api/v1/system/health")
    snapshot = request("GET", "/api/v1/system/metrics", cookies=jar)
    assert snapshot.status_code == 200
    body = snapshot.json()
    assert body["http"]["requests_total"] >= 1
    assert 0.0 <= body["http"]["error_rate"] <= 1.0
    assert "checks" in body

    prometheus = request("GET", "/metrics")
    assert prometheus.status_code == 200
    assert "http_requests_total" in prometheus.text
    assert "http_request_duration_seconds_count" in prometheus.text


def test_background_health_reports_failed_jobs(temporary_database):
    with temporary_database["factory"]() as db:
        me = None
        from app.models.user import User

        user = User(guest_session_hash="bg-health-user", role="guest")
        db.add(user)
        db.commit()
        me = user.user_id
        db.add(
            MemoryExtractionJob(
                user_id=me,
                user_message_id=UUID("00000000-0000-0000-0000-000000000001"),
                assistant_message_id=UUID("00000000-0000-0000-0000-000000000002"),
                status="failed",
                attempts=5,
                last_error="ProviderError",
            )
        )
        db.commit()
        background = monitoring.background_check(db)
        assert background["status"] == "degraded"
        assert background["failed_extractions"] == 1
        assert monitoring.memory_processing(db)["total"] == 0


def test_index_consistency_detects_drift(temporary_database, monkeypatch):
    jar = _jar()
    me = request("GET", "/api/v1/auth/me", cookies=jar).json()
    with temporary_database["factory"]() as db:
        memory = Memory(
            user_id=UUID(me["user_id"]),
            content="I prefer Python for data analysis.",
            category="preferences",
            importance=0.8,
            confidence=0.9,
            memory_type="stable",
            source="user",
            source_message_ids=[],
            approval_status="approved",
            vector_sync_status="synced",
        )
        db.add(memory)
        db.commit()
        memory_id = str(memory.memory_id)

    # The index is missing the approved memory and contains an unrelated orphan.
    monkeypatch.setattr(
        vector_store,
        "list_user_records",
        lambda user_id, path=None: [
            {"id": "00000000-0000-0000-0000-0000000000ff", "document": "orphan", "metadata": {}}
        ],
    )
    report = request("GET", "/api/v1/system/index/consistency", cookies=jar)
    assert report.status_code == 200
    body = report.json()
    assert body["status"] == "inconsistent"
    assert memory_id in body["missing_vectors"]
    assert "00000000-0000-0000-0000-0000000000ff" in body["orphaned_vectors"]


def test_index_reconcile_repairs_orphans_and_enqueues_missing(temporary_database, monkeypatch):
    jar = _jar()
    me = request("GET", "/api/v1/auth/me", cookies=jar).json()
    with temporary_database["factory"]() as db:
        memory = Memory(
            user_id=UUID(me["user_id"]),
            content="I prefer Python for data analysis.",
            category="preferences",
            importance=0.8,
            confidence=0.9,
            memory_type="stable",
            source="user",
            source_message_ids=[],
            approval_status="approved",
            vector_sync_status="synced",
        )
        db.add(memory)
        db.commit()
        memory_id = str(memory.memory_id)

    deleted: list[str] = []
    monkeypatch.setattr(
        vector_store,
        "list_user_records",
        lambda user_id, path=None: [
            {"id": "00000000-0000-0000-0000-0000000000ff", "document": "orphan", "metadata": {}}
        ],
    )
    monkeypatch.setattr(vector_store, "delete_memory", lambda memory_id, path=None: deleted.append(str(memory_id)))

    async def no_outbox(limit=20):
        return 0

    from app.memory import service

    monkeypatch.setattr(service, "process_vector_outbox", no_outbox)
    repaired = request("POST", "/api/v1/system/index/reconcile", cookies=jar)
    assert repaired.status_code == 200, repaired.text
    body = repaired.json()
    assert body["orphaned_vectors_removed"] == 1
    assert body["upserts_enqueued"] == 1
    assert deleted == ["00000000-0000-0000-0000-0000000000ff"]
    with temporary_database["factory"]() as db:
        outbox = db.scalar(select(MemoryVectorOutbox).where(MemoryVectorOutbox.memory_id == UUID(memory_id)))
        assert outbox is not None and outbox.operation == "upsert"


def test_reconciliation_is_owner_scoped(temporary_database, monkeypatch):
    owner, other = _jar(), _jar()
    me = request("GET", "/api/v1/auth/me", cookies=owner).json()
    with temporary_database["factory"]() as db:
        db.add(
            Memory(
                user_id=UUID(me["user_id"]),
                content="Owner memory.",
                category="other",
                importance=0.8,
                confidence=0.9,
                memory_type="stable",
                source="user",
                source_message_ids=[],
                approval_status="approved",
                vector_sync_status="synced",
            )
        )
        db.commit()

    seen: list[str] = []
    monkeypatch.setattr(vector_store, "list_user_records", lambda user_id, path=None: seen.append(str(user_id)) or [])
    report = request("GET", "/api/v1/system/index/consistency", cookies=other)
    assert report.status_code == 200
    assert report.json()["relational_approved"] == 0
    assert seen and seen[0] != me["user_id"]


def test_agent_and_memory_counters_in_status(temporary_database):
    jar = _jar()
    status = request("GET", "/api/v1/system/status", cookies=jar)
    assert status.status_code == 200
    checks = status.json()["checks"]["background_workers"]
    for key in (
        "pending_extractions",
        "failed_extractions",
        "pending_graph_syncs",
        "pending_vector_operations",
        "active_agent_executions",
        "failed_agent_executions",
    ):
        assert key in checks
