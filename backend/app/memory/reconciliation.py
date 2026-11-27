"""Relational <-> vector index reconciliation.

Chroma is an index, never the source of truth. If an indexing call fails after
the SQL commit, the durable outbox retries it; this module additionally *detects*
drift (missing vectors, orphaned vectors, stale documents) and can repair it.
"""

from __future__ import annotations

import logging
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.memory import service, vector_store
from app.models.memory import Memory, MemoryVectorOutbox

logger = logging.getLogger(__name__)


def audit_index(db: Session, user_id: UUID) -> dict[str, Any]:
    """Compare this owner's approved memories with the vectors stored for them."""
    approved = db.scalars(
        select(Memory).where(
            Memory.user_id == user_id,
            Memory.approval_status == "approved",
        )
    ).all()
    by_id = {str(memory.memory_id): memory for memory in approved}
    pending_sync = sorted(
        memory_id for memory_id, memory in by_id.items() if memory.vector_sync_status != "synced"
    )
    try:
        records = vector_store.list_user_records(user_id)
    except vector_store.VectorStoreError as error:
        return {
            "status": "unavailable",
            "error": type(error).__name__,
            "message": "The vector index could not be inspected; relational data is unaffected.",
            "relational_approved": len(by_id),
            "pending_sync": len(pending_sync),
        }
    vector_map = {record["id"]: record for record in records}
    missing = sorted(memory_id for memory_id in by_id if memory_id not in vector_map)
    orphaned = sorted(memory_id for memory_id in vector_map if memory_id not in by_id)
    stale = sorted(
        memory_id
        for memory_id in by_id
        if memory_id in vector_map
        and (vector_map[memory_id].get("document") or "").strip() != (by_id[memory_id].content or "").strip()
    )
    consistent = not missing and not orphaned and not stale and not pending_sync
    return {
        "status": "consistent" if consistent else "inconsistent",
        "relational_approved": len(by_id),
        "vectors_stored": len(vector_map),
        "missing_vectors": missing,
        "orphaned_vectors": orphaned,
        "stale_vectors": stale,
        "pending_sync": pending_sync,
        "outbox_backlog": int(
            db.scalar(
                select(MemoryVectorOutbox.operation_id)
                .where(MemoryVectorOutbox.user_id == user_id)
                .limit(1)
            )
            is not None
        ),
    }


async def reconcile_index(db: Session, user_id: UUID, *, limit: int = 200) -> dict[str, Any]:
    """Repair drift for one owner without touching anyone else's vectors."""
    report = audit_index(db, user_id)
    if report["status"] == "unavailable":
        return report

    repaired_orphans = 0
    for memory_id in report.get("orphaned_vectors", [])[:limit]:
        try:
            vector_store.delete_memory(UUID(memory_id))
            repaired_orphans += 1
        except (vector_store.VectorStoreError, ValueError):
            logger.warning("Could not remove an orphaned vector during reconciliation.")
            break

    enqueued = 0
    for memory_id in (report.get("missing_vectors", []) + report.get("stale_vectors", []))[:limit]:
        memory = db.scalar(
            select(Memory).where(Memory.memory_id == UUID(memory_id), Memory.user_id == user_id)
        )
        if memory is None or memory.approval_status != "approved":
            continue
        existing = db.scalar(
            select(MemoryVectorOutbox).where(
                MemoryVectorOutbox.memory_id == memory.memory_id,
                MemoryVectorOutbox.user_id == user_id,
                MemoryVectorOutbox.operation == "upsert",
            )
        )
        if existing is None:
            db.add(MemoryVectorOutbox(memory_id=memory.memory_id, user_id=user_id, operation="upsert"))
            enqueued += 1
    if enqueued:
        db.commit()
    processed = await service.process_vector_outbox(limit=max(20, enqueued + len(report.get("pending_sync", []))))

    return {
        "audit_before": report,
        "orphaned_vectors_removed": repaired_orphans,
        "upserts_enqueued": enqueued,
        "outbox_operations_processed": processed,
        "audit_after": audit_index(db, user_id),
    }
