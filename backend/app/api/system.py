"""Production operations API: health, readiness, metrics, index integrity, admin."""

from __future__ import annotations

from datetime import datetime, timezone

from fastapi import APIRouter, Depends, Query, Response
from sqlalchemy import func, select, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.config import settings
from app.database.db import get_db
from app.memory import reconciliation
from app.models.agent import AgentExecution, AgentPlan
from app.models.conversation import Conversation
from app.models.evaluation import EvaluationRun
from app.models.graph import GraphEntity, GraphRelationship
from app.models.memory import Memory
from app.models.user import User
from app.security.metrics import metrics
from app.security.rate_limit import write_rate_limit
from app.services import monitoring
from app.services.session_service import get_current_user, require_admin

router = APIRouter(prefix="/api/v1/system", tags=["system"])


@router.get("/health")
def liveness() -> dict[str, object]:
    """Process liveness only: no database access, safe for container probes."""
    return {
        "status": "ok",
        "application": settings.application_name,
        "version": settings.application_version,
        "uptime_seconds": monitoring.uptime_seconds(),
    }


@router.get("/readiness")
def readiness(db: Session = Depends(get_db)) -> Response:
    """Readiness includes the database, which is required to serve chat."""
    database = monitoring.database_check(db)
    body = {
        "status": "ready" if database["status"] == "healthy" else "not_ready",
        "checks": {"database": database},
    }
    return Response(
        content=__import__("json").dumps(body),
        media_type="application/json",
        status_code=200 if database["status"] == "healthy" else 503,
    )


@router.get("/status")
def status_snapshot(db: Session = Depends(get_db)) -> dict[str, object]:
    if not settings.monitoring_enabled:
        return {"status": "disabled"}
    return monitoring.system_snapshot(db)


@router.get("/metrics")
def metrics_snapshot(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict[str, object]:
    """JSON metrics for the monitoring dashboard (owner session required)."""
    del user
    snapshot = monitoring.system_snapshot(db)
    return {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "http": snapshot["http"],
        "checks": snapshot["checks"],
        "memory": snapshot["memory"],
        "gauges": metrics.gauges(),
    }


@router.get("/index/consistency")
def index_consistency(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict[str, object]:
    return reconciliation.audit_index(db, user.user_id)


@router.post("/index/reconcile", dependencies=[Depends(write_rate_limit)])
async def index_reconcile(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    limit: int = Query(default=200, ge=1, le=2000),
) -> dict[str, object]:
    return await reconciliation.reconcile_index(db, user.user_id, limit=min(limit, settings.vector_reconciliation_limit))


@router.get("/admin/overview")
def admin_overview(
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin),
) -> dict[str, object]:
    """Administrator-only, aggregate diagnostics. Never returns secrets or user content."""
    del admin

    def count(model) -> int:
        return int(db.scalar(select(func.count()).select_from(model)) or 0)

    accounts = int(
        db.scalar(select(func.count()).select_from(User).where(User.email.is_not(None))) or 0
    )
    table_counts = {}
    try:
        for table in (
            "users", "conversations", "messages", "memories", "graph_entities",
            "graph_relationships", "agent_plans", "agent_executions", "evaluation_runs",
        ):
            table_counts[table] = int(db.execute(text(f"SELECT COUNT(*) FROM {table}")).scalar() or 0)
    except SQLAlchemyError:
        table_counts = {}

    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "accounts": accounts,
        "guests": count(User) - accounts,
        "conversations": count(Conversation),
        "memories": count(Memory),
        "graph_entities": count(GraphEntity),
        "graph_relationships": count(GraphRelationship),
        "agent_plans": count(AgentPlan),
        "agent_executions": count(AgentExecution),
        "evaluation_runs": count(EvaluationRun),
        "table_counts": table_counts,
        "configuration": {
            "environment": settings.environment,
            "database_backend": monitoring._backend_name(),
            "session_cookie_secure": settings.session_cookie_secure,
            "rate_limit_enabled": settings.rate_limit_enabled,
            "security_headers_enabled": settings.security_headers_enabled,
            "agents_enabled": settings.agents_enabled,
            "knowledge_graph_enabled": settings.knowledge_graph_enabled,
            "monitoring_enabled": settings.monitoring_enabled,
            "evaluation_enabled": settings.evaluation_enabled,
            "log_format": settings.log_format,
        },
        "warnings": settings.startup_warnings(),
    }
