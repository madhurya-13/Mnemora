"""User-facing memory privacy: export, retention enforcement and complete purge."""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database.db import SessionLocal
from app.memory import service
from app.memory.safety import contains_sensitive_information
from app.models.adaptive import MemoryFeedback, MemoryPattern, UserPreference
from app.models.graph import GraphEntity, GraphRelationship
from app.models.memory import Memory, MemoryConflict, MemoryHistory, MemoryVectorOutbox

logger = logging.getLogger(__name__)


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


def export_user_data(db: Session, user_id: UUID) -> dict[str, Any]:
    """Return a portable, owner-scoped export. No other user's rows are read."""
    memories = db.scalars(
        select(Memory).where(Memory.user_id == user_id).order_by(Memory.created_at)
    ).all()
    history = db.scalars(
        select(MemoryHistory).where(MemoryHistory.user_id == user_id).order_by(MemoryHistory.created_at)
    ).all()
    preferences = db.scalars(
        select(UserPreference).where(UserPreference.user_id == user_id).order_by(UserPreference.created_at)
    ).all()
    patterns = db.scalars(
        select(MemoryPattern).where(MemoryPattern.user_id == user_id).order_by(MemoryPattern.created_at)
    ).all()
    feedback = db.scalars(
        select(MemoryFeedback).where(MemoryFeedback.user_id == user_id).order_by(MemoryFeedback.created_at)
    ).all()
    entities = db.scalars(
        select(GraphEntity).where(GraphEntity.user_id == user_id).order_by(GraphEntity.created_at)
    ).all()
    relationships = db.scalars(
        select(GraphRelationship)
        .where(GraphRelationship.user_id == user_id)
        .order_by(GraphRelationship.created_at)
    ).all()
    conflicts = db.scalars(
        select(MemoryConflict).where(MemoryConflict.user_id == user_id).order_by(MemoryConflict.created_at)
    ).all()

    return {
        "format": "mnemora-memory-export",
        "version": 1,
        "exported_at": datetime.now(timezone.utc).isoformat(),
        "user_id": str(user_id),
        "counts": {
            "memories": len(memories),
            "memory_history": len(history),
            "preferences": len(preferences),
            "patterns": len(patterns),
            "feedback": len(feedback),
            "graph_entities": len(entities),
            "graph_relationships": len(relationships),
            "conflicts": len(conflicts),
        },
        "memories": [
            {
                "memory_id": str(row.memory_id),
                "content": row.content,
                "category": row.category,
                "importance": row.importance,
                "confidence": row.confidence,
                "memory_type": row.memory_type,
                "approval_status": row.approval_status,
                "lifecycle_status": row.lifecycle_status,
                "source": row.source,
                "source_conversation_id": str(row.source_conversation_id) if row.source_conversation_id else None,
                "created_at": _iso(row.created_at),
                "updated_at": _iso(row.updated_at),
                "expires_at": _iso(row.expires_at),
            }
            for row in memories
        ],
        "memory_history": [
            {
                "memory_id": str(row.memory_id),
                "content": row.content,
                "category": row.category,
                "change_type": row.change_type,
                "change_reason": row.change_reason,
                "created_at": _iso(row.created_at),
            }
            for row in history
        ],
        "preferences": [
            {
                "category": row.category,
                "description": row.description,
                "confidence": row.confidence,
                "evidence_count": row.evidence_count,
                "status": row.status,
                "created_at": _iso(row.created_at),
            }
            for row in preferences
        ],
        "patterns": [
            {"pattern_type": row.pattern_type, "description": row.description, "occurrence_count": row.occurrence_count}
            for row in patterns
        ],
        "feedback": [
            {"feedback_type": row.feedback_type, "sentiment": row.sentiment, "created_at": _iso(row.created_at)}
            for row in feedback
        ],
        "graph": {
            "entities": [
                {
                    "entity_id": str(row.entity_id),
                    "name": row.entity_name,
                    "type": row.entity_type,
                    "status": row.status,
                    "confidence": row.confidence,
                }
                for row in entities
            ],
            "relationships": [
                {
                    "relationship_id": str(row.relationship_id),
                    "source_entity_id": str(row.source_entity_id),
                    "target_entity_id": str(row.target_entity_id),
                    "type": row.relationship_type,
                    "status": row.status,
                    "confidence": row.confidence,
                }
                for row in relationships
            ],
        },
        "conflicts": [
            {
                "conflict_id": str(row.conflict_id),
                "conflict_type": row.conflict_type,
                "status": row.status,
                "summary": row.summary,
            }
            for row in conflicts
        ],
        "notes": [
            "Raw audio and uploaded image bytes are never stored by default (STORE_RAW_AUDIO / STORE_UPLOADED_IMAGES are false).",
            "Conversation transcripts are not included in this memory export.",
        ],
    }


def purge_expired_memories(db: Session, user_id: UUID) -> dict[str, int]:
    """Retire temporary memories past their TTL and de-index them."""
    now = datetime.now(timezone.utc)
    rows = db.scalars(
        select(Memory).where(
            Memory.user_id == user_id,
            Memory.memory_type == "temporary",
            Memory.expires_at.is_not(None),
            Memory.expires_at < now,
            Memory.lifecycle_status != "expired",
        )
    ).all()
    for memory in rows:
        memory.lifecycle_status = "expired"
        memory.updated_at = now
        if memory.approval_status == "approved" or memory.vector_sync_status == "synced":
            memory.vector_sync_status = "pending"
            db.add(MemoryVectorOutbox(memory_id=memory.memory_id, user_id=user_id, operation="delete"))
    db.commit()
    return {"expired": len(rows)}


async def purge_expired_and_sync(db: Session, user_id: UUID, *, factory=None) -> dict[str, int]:
    result = purge_expired_memories(db, user_id)
    if result["expired"]:
        # Use the caller's session factory so tests and alternative databases
        # never fall back to the process-wide engine.
        await service.process_vector_outbox(factory or SessionLocal)
    return result


async def purge_all_memories(db: Session, user_id: UUID) -> dict[str, int | bool]:
    """Delete every memory for this owner, including its vector entry.

    The outbox entries are written *before* the rows are removed so a failed
    index call remains repairable instead of silently leaving a retrievable
    vector behind.
    """
    rows = db.scalars(select(Memory).where(Memory.user_id == user_id)).all()
    for memory in rows:
        if memory.approval_status == "approved" or memory.vector_sync_status in {"synced", "pending", "failed"}:
            db.add(MemoryVectorOutbox(memory_id=memory.memory_id, user_id=user_id, operation="delete"))
    for memory in rows:
        db.delete(memory)
    db.commit()
    pending = any(
        db.scalar(
            select(MemoryVectorOutbox.operation_id).where(MemoryVectorOutbox.user_id == user_id).limit(1)
        )
        for _ in [0]
    )
    return {"deleted_memories": len(rows), "vector_cleanup_pending": bool(pending)}
