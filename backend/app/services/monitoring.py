"""Operational monitoring: health checks, dependency status and metrics snapshots.

All values are derived from live signals (database queries, the vector store
probe and the in-process registry). Nothing here fabricates a number.
"""

from __future__ import annotations

import time
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.config import settings
from app.memory import embeddings, vector_store
from app.security.metrics import metrics

STARTED_AT = time.time()


def uptime_seconds() -> float:
    return round(time.time() - STARTED_AT, 2)


def _count(db: Session, model: Any, *predicates: Any) -> int:
    statement = select(func.count()).select_from(model)
    if predicates:
        statement = statement.where(*predicates)
    return int(db.scalar(statement) or 0)


def database_check(db: Session) -> dict[str, Any]:
    started = time.perf_counter()
    try:
        db.execute(select(1))
        latency = (time.perf_counter() - started) * 1000
        return {"status": "healthy", "latency_ms": round(latency, 2), "backend": _backend_name()}
    except SQLAlchemyError as error:
        return {"status": "unhealthy", "error": type(error).__name__, "backend": _backend_name()}


def _backend_name() -> str:
    url = settings.database_url
    return "postgresql" if url.startswith("postgresql") else ("sqlite" if url.startswith("sqlite") else "unknown")


def vector_check() -> dict[str, Any]:
    if not settings.vector_reconciliation_enabled and not embeddings.is_configured():
        return {"status": "disabled", "backend": "chromadb"}
    started = time.perf_counter()
    try:
        count = vector_store.count_vectors()
        return {
            "status": "healthy",
            "backend": "chromadb",
            "vectors": count,
            "latency_ms": round((time.perf_counter() - started) * 1000, 2),
        }
    except vector_store.VectorStoreError as error:
        return {"status": "unavailable", "backend": "chromadb", "error": type(error).__name__}


def llm_check() -> dict[str, Any]:
    configured = bool(settings.google_api_key.strip())
    return {
        "status": "configured" if configured else "not_configured",
        "provider": "google-genai",
        "model": settings.gemini_model,
        "embeddings_provider": settings.memory_embedding_provider,
        "embeddings_configured": embeddings.is_configured(),
    }


def background_check(db: Session) -> dict[str, Any]:
    """Backlog-based worker health: no heartbeat process is invented."""
    from app.models.agent import AgentExecution
    from app.models.graph import GraphSyncRecord
    from app.models.memory import MemoryExtractionJob, MemoryVectorOutbox

    pending_extraction = _count(db, MemoryExtractionJob, MemoryExtractionJob.status.in_(("pending", "processing")))
    failed_extraction = _count(db, MemoryExtractionJob, MemoryExtractionJob.status == "failed")
    pending_graph = _count(db, GraphSyncRecord, GraphSyncRecord.status.in_(("pending", "processing")))
    failed_graph = _count(db, GraphSyncRecord, GraphSyncRecord.status == "failed")
    pending_vectors = _count(db, MemoryVectorOutbox)
    active_executions = _count(
        db, AgentExecution, AgentExecution.status.in_(("created", "planning", "executing", "paused"))
    )
    failed_executions = _count(db, AgentExecution, AgentExecution.status == "failed")
    degraded = failed_extraction > 0 or failed_graph > 0 or pending_vectors > 50
    return {
        "status": "degraded" if degraded else "healthy",
        "pending_extractions": pending_extraction,
        "failed_extractions": failed_extraction,
        "pending_graph_syncs": pending_graph,
        "failed_graph_syncs": failed_graph,
        "pending_vector_operations": pending_vectors,
        "active_agent_executions": active_executions,
        "failed_agent_executions": failed_executions,
    }


def memory_processing(db: Session) -> dict[str, Any]:
    from app.models.memory import Memory, MemoryExtractionJob

    return {
        "total": _count(db, Memory),
        "approved": _count(db, Memory, Memory.approval_status == "approved"),
        "pending_review": _count(db, Memory, Memory.approval_status == "pending"),
        "rejected": _count(db, Memory, Memory.approval_status == "rejected"),
        "approved_but_unsynced": _count(
            db, Memory, Memory.approval_status == "approved", Memory.vector_sync_status != "synced"
        ),
        "expired_temporary": _count(
            db, Memory, Memory.expires_at.is_not(None), Memory.expires_at < datetime.now(timezone.utc)
        ),
    }


def request_metrics() -> dict[str, Any]:
    counters = metrics.counters()
    total = sum(value for key, value in counters.items() if key.startswith("http_requests{"))
    errors = sum(
        value
        for key, value in counters.items()
        if key.startswith("http_requests{") and 'status="5' in key
    )
    histograms = metrics.histogram_snapshot()
    duration = histograms.get("http_request_duration_seconds", {})
    buckets = duration.get("buckets", {}) if isinstance(duration, dict) else {}
    return {
        "requests_total": int(total),
        "server_errors_total": int(errors),
        "error_rate": round(errors / total, 4) if total else 0.0,
        "latency_avg_ms": round(float(duration.get("avg", 0.0)) * 1000, 2) if duration else 0.0,
        "latency_p95_ms": round(_percentile(buckets, 0.95) * 1000, 2) if buckets else 0.0,
        "counters": counters,
        "histograms": histograms,
    }


def _percentile(buckets: dict[Any, Any], quantile: float) -> float:
    total = 0
    for key, value in buckets.items():
        total = max(total, int(value))
    if total == 0:
        return 0.0
    target = total * quantile
    for bound in sorted(float(key) for key in buckets):
        if int(buckets[bound] if bound in buckets else buckets[str(bound)]) >= target:
            return bound
    return max(float(key) for key in buckets)


def system_snapshot(db: Session) -> dict[str, Any]:
    db_status = database_check(db)
    vector_status = vector_check()
    llm_status = llm_check()
    background = background_check(db) if db_status["status"] == "healthy" else {
        "status": "unknown",
        "pending_extractions": 0,
        "failed_extractions": 0,
        "pending_graph_syncs": 0,
        "failed_graph_syncs": 0,
        "pending_vector_operations": 0,
        "active_agent_executions": 0,
        "failed_agent_executions": 0,
    }
    memory_status = memory_processing(db) if db_status["status"] == "healthy" else {}

    if db_status["status"] != "healthy":
        overall = "unhealthy"
    elif background["status"] == "degraded" or vector_status["status"] == "unavailable":
        overall = "degraded"
    elif llm_status["status"] == "not_configured":
        overall = "degraded"
    else:
        overall = "healthy"

    return {
        "status": overall,
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "uptime_seconds": uptime_seconds(),
        "application": settings.application_name,
        "version": settings.application_version,
        "environment": settings.environment,
        "checks": {
            "database": db_status,
            "vector_store": vector_status,
            "llm": llm_status,
            "background_workers": background,
        },
        "memory": memory_status,
        "http": request_metrics(),
    }
