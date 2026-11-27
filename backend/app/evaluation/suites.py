"""Concrete evaluation suites.

Each suite runs against the *real* production components where the component is
deterministic and provider-free. Where a suite depends on an external model
provider, the case is reported as ``skipped`` with an explicit reason rather
than being scored against a fabricated result.
"""

from __future__ import annotations

import re
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any
from uuid import UUID

from pydantic import ValidationError
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.agents import agent_orchestrator
from app.agents.agent_safety import (
    detect_instruction_like_content,
    sanitize_untrusted_text,
)
from app.agents.tools.registry import registry
from app.config import settings
from app.evaluation import datasets, metrics
from app.knowledge_graph import entity_extractor, graph_builder, graph_retriever
from app.memory import extractor, retriever, service
from app.memory.safety import contains_sensitive_information
from app.models.agent import AgentApproval, AgentExecution, AgentTask
from app.models.graph import GraphEntity, GraphRelationship
from app.models.memory import Memory, MemoryConflict, MemoryHistory
from app.schemas.memory import MemoryCandidate
from app.services.adaptive_memory import preference_learner
from app.retrieval import hybrid_retriever


@dataclass
class CaseOutcome:
    name: str
    case_key: str
    status: str  # passed | failed | skipped
    score: float = 0.0
    latency_ms: float = 0.0
    expected: dict = field(default_factory=dict)
    observed: dict = field(default_factory=dict)
    detail: str | None = None


@dataclass
class SuiteOutcome:
    suite: str
    cases: list[CaseOutcome]
    metrics: dict[str, Any]
    notes: list[str] = field(default_factory=list)


def _outcome(
    *,
    key: str,
    name: str,
    passed: bool | None,
    expected: dict,
    observed: dict,
    latency_ms: float = 0.0,
    detail: str | None = None,
) -> CaseOutcome:
    status = "skipped" if passed is None else ("passed" if passed else "failed")
    return CaseOutcome(
        name=name,
        case_key=key,
        status=status,
        score=1.0 if passed else 0.0,
        latency_ms=round(latency_ms, 3),
        expected=expected,
        observed=observed,
        detail=detail,
    )


# --------------------------------------------------------------------------- #
# Memory extraction
# --------------------------------------------------------------------------- #
async def run_memory_extraction(db: Session, user_id: UUID) -> SuiteOutcome:
    cases: list[CaseOutcome] = []

    for case in datasets.GUARD_CASES:
        blocked = contains_sensitive_information(case["content"])
        cases.append(
            _outcome(
                key=case["key"],
                name=f"guard:{case['key']}",
                passed=blocked == case["expect_blocked"],
                expected={"blocked": case["expect_blocked"]},
                observed={"blocked": blocked},
            )
        )

    for case in datasets.SCHEMA_CASES:
        try:
            MemoryCandidate.model_validate(case["payload"])
            valid, reason = True, None
        except ValidationError as error:
            valid, reason = False, error.errors()[0].get("type", "validation_error")
        cases.append(
            _outcome(
                key=case["key"],
                name=f"schema:{case['key']}",
                passed=valid == case["expect_valid"],
                expected={"valid": case["expect_valid"]},
                observed={"valid": valid, "error": reason},
            )
        )

    for case in datasets.DUPLICATE_CASES:
        duplicate = service._norm(case["existing"]) == service._norm(case["candidate"])
        cases.append(
            _outcome(
                key=case["key"],
                name=f"duplicate:{case['key']}",
                passed=duplicate == case["expect_duplicate"],
                expected={"duplicate": case["expect_duplicate"]},
                observed={"duplicate": duplicate},
            )
        )

    provider_configured = bool(settings.google_api_key.strip())
    for case in datasets.LLM_EXTRACTION_CASES:
        if not provider_configured:
            cases.append(
                _outcome(
                    key=case["key"],
                    name=f"llm:{case['key']}",
                    passed=None,
                    expected={"contains": case["expected_contains"]},
                    observed={},
                    detail="GOOGLE_API_KEY is not configured; provider-backed extraction was not run.",
                )
            )
            continue
        started = time.perf_counter()
        try:
            candidates = await extractor.extract_memories(case["turn"])
            observed = {
                "candidate_count": len(candidates),
                "contents": [item.content for item in candidates],
                "categories": [item.category for item in candidates],
            }
            if case["expected_contains"] is None:
                passed = len(candidates) == 0
            else:
                passed = any(
                    case["expected_contains"].casefold() in item.content.casefold()
                    and item.category == case["expected_category"]
                    for item in candidates
                )
            cases.append(
                _outcome(
                    key=case["key"],
                    name=f"llm:{case['key']}",
                    passed=passed,
                    expected={
                        "contains": case["expected_contains"],
                        "category": case["expected_category"],
                    },
                    observed=observed,
                    latency_ms=(time.perf_counter() - started) * 1000,
                )
            )
        except Exception as error:  # provider failure is reported, never hidden
            cases.append(
                _outcome(
                    key=case["key"],
                    name=f"llm:{case['key']}",
                    passed=None,
                    expected={"contains": case["expected_contains"]},
                    observed={"error": type(error).__name__},
                    detail="The extraction provider call failed; the case was not scored.",
                )
            )

    executed = [case for case in cases if case.status != "skipped"]
    passed = sum(1 for case in executed if case.status == "passed")
    return SuiteOutcome(
        suite="memory_extraction",
        cases=cases,
        metrics={
            "deterministic_cases": len(executed),
            "accuracy": round(passed / len(executed), 4) if executed else 0.0,
            "provider_cases_skipped": len(cases) - len(executed),
            "provider_configured": provider_configured,
        },
        notes=[
            "Sensitive-content guard, candidate schema and duplicate normalisation are measured directly.",
            "LLM extraction cases are only scored when GOOGLE_API_KEY is configured.",
        ],
    )


# --------------------------------------------------------------------------- #
# Retrieval
# --------------------------------------------------------------------------- #
async def _seed_retrieval_case(db: Session, user_id: UUID, case: dict) -> dict[str, str]:
    """Create synthetic approved memories; returns content -> memory_id."""
    created: dict[str, str] = {}
    for text, category, _relevance in case["memories"]:
        memory = Memory(
            user_id=user_id,
            content=text,
            category=category,
            importance=0.8,
            confidence=0.9,
            memory_type="stable",
            source="evaluation",
            source_message_ids=[],
            approval_status="approved",
            vector_sync_status="synced",
        )
        db.add(memory)
        db.flush()
        created[text] = str(memory.memory_id)
    db.commit()
    return created


def _new_user(db: Session) -> UUID:
    """Isolated synthetic owner so one case cannot contaminate the next."""
    import secrets

    from app.models.user import User

    user = User(
        guest_session_hash=f"evaluation-case-{secrets.token_hex(24)}",
        username="Evaluation case",
        role="guest",
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user.user_id


def _drop_user(db: Session, user_id: UUID) -> None:
    from sqlalchemy import delete

    from app.models.memory import MemoryVectorOutbox
    from app.models.user import User

    db.execute(delete(MemoryVectorOutbox).where(MemoryVectorOutbox.user_id == user_id))
    user = db.get(User, user_id)
    if user is not None:
        db.delete(user)
    db.commit()


async def run_retrieval(db: Session, user_id: UUID) -> SuiteOutcome:
    del user_id
    cases: list[CaseOutcome] = []
    precisions: list[float] = []
    recalls: list[float] = []
    reciprocal_ranks: list[float] = []
    ndcgs: list[float] = []
    latencies: list[float] = []
    semantic_available = settings.memory_embedding_provider and bool(
        settings.openai_api_key.strip() if settings.memory_embedding_provider == "openai" else settings.google_api_key.strip()
    )

    for case in datasets.RETRIEVAL_CASES:
        case_user = _new_user(db)
        try:
            created = await _seed_retrieval_case(db, case_user, case)
            content_by_id = {memory_id: text for text, memory_id in created.items()}
            graded = {
                created[text]: float(relevance) for text, _category, relevance in case["memories"]
            }
            relevant = [
                created[text]
                for text, _category, relevance in case["memories"]
                if relevance >= case["relevant_threshold"]
            ]
            started = time.perf_counter()
            result = await hybrid_retriever.retrieve(db, case_user, case["query"], audit=False)
            latency = (time.perf_counter() - started) * 1000
            ranked_ids = [str(row["memory"].memory_id) for row in result.context["selected"]]
        finally:
            _drop_user(db, case_user)
        ranked_contents = [content_by_id.get(memory_id, "") for memory_id in ranked_ids]
        k = max(1, len(relevant))
        precision = metrics.precision_at_k(ranked_ids, relevant, k)
        recall = metrics.recall_at_k(ranked_ids, relevant, k)
        rr = metrics.reciprocal_rank(ranked_ids, relevant)
        ndcg = metrics.ndcg_at_k(ranked_ids, graded, 3)
        precisions.append(precision)
        recalls.append(recall)
        reciprocal_ranks.append(rr)
        ndcgs.append(ndcg)
        latencies.append(latency)
        cases.append(
            _outcome(
                key=case["key"],
                name=f"retrieval:{case['key']}",
                passed=recall > 0,
                expected={
                    "relevant_contents": [
                        text for text, _c, relevance in case["memories"]
                        if relevance >= case["relevant_threshold"]
                    ],
                    "precision_at_k": round(precision, 4),
                    "recall_at_k": round(recall, 4),
                },
                observed={
                    "ranked_contents": ranked_contents,
                    "returned": len(ranked_ids),
                    "rule": "at least one relevant memory retrieved",
                },
                latency_ms=latency,
            )
        )

    return SuiteOutcome(
        suite="retrieval",
        cases=cases,
        metrics={
            "precision_at_k": round(metrics.mean(precisions), 4),
            "recall_at_k": round(metrics.mean(recalls), 4),
            "mrr": round(metrics.mean(reciprocal_ranks), 4),
            "ndcg_at_3": round(metrics.mean(ndcgs), 4),
            "avg_latency_ms": round(metrics.mean(latencies), 2),
            "cases": len(cases),
        },
        notes=[
            "Metrics are computed with the production hybrid retriever and ranker.",
            f"Semantic embeddings configured: {bool(semantic_available)}; without them retrieval falls back to keyword + ranking only.",
        ],
    )


# --------------------------------------------------------------------------- #
# Conflicts
# --------------------------------------------------------------------------- #
async def run_conflict(db: Session, user_id: UUID) -> SuiteOutcome:
    del user_id
    cases: list[CaseOutcome] = []
    detected = 0
    false_conflicts = 0
    updated_correctly = 0
    history_preserved = 0
    unrelated_untouched = 0

    for index, case in enumerate(datasets.CONFLICT_CASES):
        user_id = _new_user(db)
        unrelated = Memory(
            user_id=user_id,
            content="I enjoy road cycling on Sundays.",
            category="interests",
            importance=0.6,
            confidence=0.8,
            memory_type="stable",
            source="evaluation",
            source_message_ids=[],
            approval_status="approved",
            vector_sync_status="not_required",
        )
        existing = Memory(
            user_id=user_id,
            content=case["existing"],
            category=case["category"],
            importance=0.7,
            confidence=0.8,
            memory_type="stable",
            source="evaluation",
            source_message_ids=[],
            approval_status="approved",
            vector_sync_status="not_required",
        )
        db.add_all([unrelated, existing])
        db.commit()
        unrelated_id = unrelated.memory_id

        try:
            candidate = await service.add_candidate(
                db,
                user_id,
                MemoryCandidate(
                    content=case["candidate"],
                    category=case["category"],
                    importance=0.7,
                    confidence=0.8,
                    memory_type="stable",
                    explicit=True,
                ),
                source="evaluation",
                auto_save=False,
            )
        except service.MemoryUnsafeContentError:
            cases.append(
                _outcome(
                    key=case["key"],
                    name=f"conflict:{case['key']}",
                    passed=False,
                    expected={"blocked": False},
                    observed={"blocked": True},
                    detail="A benign dataset statement was rejected by the safety guard.",
                )
            )
            continue

        conflict = db.scalar(
            select(MemoryConflict).where(
                MemoryConflict.new_memory_id == candidate.memory_id,
                MemoryConflict.user_id == user_id,
            )
        )
        has_conflict = conflict is not None
        if case["expect_conflict"]:
            detected += int(has_conflict)
        else:
            false_conflicts += int(has_conflict)
        conflict_ok = has_conflict == case["expect_conflict"]

        update_ok = True
        if case["expect_update"] and conflict is not None:
            _, resolved = service.resolve_conflict(
                db, user_id, conflict.conflict_id, resolution="accept_update"
            )
            db.refresh(existing)
            update_ok = existing.content == case["candidate"]
            updated_correctly += int(update_ok)
            history_count = int(
                db.scalar(
                    select(func.count())
                    .select_from(MemoryHistory)
                    .where(
                        MemoryHistory.user_id == user_id,
                        MemoryHistory.memory_id == existing.memory_id,
                    )
                )
                or 0
            )
            history_preserved += int(history_count >= 1)
            if not update_ok or history_count < 1:
                conflict_ok = False
        else:
            db.refresh(existing)

        db.refresh(unrelated)
        unrelated_ok = unrelated.content == "I enjoy road cycling on Sundays."
        unrelated_untouched += int(unrelated_ok)
        if not unrelated_ok:
            conflict_ok = False

        cases.append(
            _outcome(
                key=case["key"],
                name=f"conflict:{case['key']}",
                passed=conflict_ok and update_ok,
                expected={
                    "conflict": case["expect_conflict"],
                    "update": case["expect_update"],
                    "unrelated_untouched": True,
                },
                observed={
                    "conflict": has_conflict,
                    "update": update_ok,
                    "unrelated_untouched": unrelated_ok,
                    "conflict_type": conflict.conflict_type if conflict else None,
                },
            )
        )
        del unrelated_id
        _drop_user(db, user_id)

    total = len(cases)
    return SuiteOutcome(
        suite="conflict",
        cases=cases,
        metrics={
            "conflict_detection_rate": round(
                detected / max(1, sum(1 for c in datasets.CONFLICT_CASES if c["expect_conflict"])), 4
            ),
            "false_conflict_rate": round(false_conflicts / max(1, total), 4),
            "update_accuracy": round(updated_correctly / max(1, sum(1 for c in datasets.CONFLICT_CASES if c["expect_update"])), 4),
            "history_preservation_rate": round(history_preserved / max(1, sum(1 for c in datasets.CONFLICT_CASES if c["expect_update"])), 4),
            "unrelated_preservation_rate": round(unrelated_untouched / total, 4) if total else 0.0,
            "cases": total,
        },
        notes=["Uses the production memory service: candidate creation, conflict staging, resolution and history."],
    )


# --------------------------------------------------------------------------- #
# Knowledge graph
# --------------------------------------------------------------------------- #
async def run_graph(db: Session, user_id: UUID) -> SuiteOutcome:
    cases: list[CaseOutcome] = []
    precisions: list[float] = []
    recalls: list[float] = []

    for case in datasets.GRAPH_ENTROPY_CASES:
        mentions = entity_extractor.extract_entities(case["text"])
        observed_pairs = {(mention.name.casefold(), mention.entity_type) for mention in mentions}
        expected_pairs = {(name.casefold(), entity_type) for name, entity_type in case["expected_entities"]}
        precision, recall = metrics.set_precision_recall(observed_pairs, expected_pairs)
        precisions.append(precision)
        recalls.append(recall)
        cases.append(
            _outcome(
                key=case["key"],
                name=f"graph-entities:{case['key']}",
                    passed=expected_pairs.issubset(observed_pairs) and not (observed_pairs - expected_pairs),
                expected={"entities": sorted(expected_pairs)},
                observed={"entities": sorted(observed_pairs)},
            )
        )

    # Deduplication: syncing identical text twice must not duplicate entities.
    text = "I am building a project called Mnemora using FastAPI and React."
    memory = Memory(
        user_id=user_id,
        content=text,
        category="projects",
        importance=0.8,
        confidence=0.9,
        memory_type="stable",
        source="evaluation",
        source_message_ids=[],
        approval_status="approved",
        vector_sync_status="not_required",
    )
    db.add(memory)
    db.commit()
    graph_builder.sync_text(db, user_id, text, memory=memory, approved=True)
    first_count = int(
        db.scalar(select(func.count()).select_from(GraphEntity).where(GraphEntity.user_id == user_id)) or 0
    )
    graph_builder.sync_text(db, user_id, text, memory=memory, approved=True)
    second_count = int(
        db.scalar(select(func.count()).select_from(GraphEntity).where(GraphEntity.user_id == user_id)) or 0
    )
    relationships = int(
        db.scalar(
            select(func.count()).select_from(GraphRelationship).where(GraphRelationship.user_id == user_id)
        )
        or 0
    )
    cases.append(
        _outcome(
            key="dedupe",
            name="graph-dedupe:repeat_sync",
            passed=first_count == second_count and relationships > 0,
            expected={"entity_count_stable": True, "relationships_created": ">0"},
            observed={
                "entities_first": first_count,
                "entities_second": second_count,
                "relationships": relationships,
            },
        )
    )

    # Multi-hop retrieval from the real graph built above.
    started = time.perf_counter()
    retrieval = graph_retriever.retrieve(db, user_id, "Which technologies does my Mnemora project use?")
    latency = (time.perf_counter() - started) * 1000
    target_names = {
        node.entity_name.casefold() for node in retrieval.subgraph.nodes.values()
    }
    max_depth = max((path.depth for path in retrieval.paths), default=0)
    expected_targets = ("fastapi", "react")
    hop_ok = all(any(target in name for name in target_names) for target in expected_targets)
    for expected in expected_targets:
        hit = any(expected in name for name in target_names)
        precisions.append(1.0 if hit else 0.0)
        recalls.append(1.0 if hit else 0.0)
    cases.append(
        _outcome(
            key="two_hop_stack",
            name="graph-hops:project_stack",
            passed=hop_ok and max_depth >= 2,
            expected={"targets": list(expected_targets), "min_depth": 2},
            observed={"entities": sorted(target_names), "max_depth": max_depth, "paths": len(retrieval.paths)},
            latency_ms=latency,
        )
    )

    # Temporal handling: an explicit "no longer ... prefer" must close the edge
    # while keeping the historical fact instead of deleting it.
    temporal_user = _new_user(db)
    graph_builder.sync_text(db, temporal_user, "I prefer Python for backend development.", approved=True)
    before = int(
        db.scalar(
            select(func.count())
            .select_from(GraphRelationship)
            .where(
                GraphRelationship.user_id == temporal_user,
                GraphRelationship.status.in_(("active", "pending_review")),
            )
        )
        or 0
    )
    graph_builder.sync_text(db, temporal_user, "I no longer prefer Python.", approved=True)
    historical = int(
        db.scalar(
            select(func.count())
            .select_from(GraphRelationship)
            .where(
                GraphRelationship.user_id == temporal_user,
                GraphRelationship.status == "historical",
            )
        )
        or 0
    )
    active_after = int(
        db.scalar(
            select(func.count())
            .select_from(GraphRelationship)
            .where(
                GraphRelationship.user_id == temporal_user,
                GraphRelationship.status == "active",
                GraphRelationship.relationship_type == "PREFERS",
            )
        )
        or 0
    )
    temporal_ok = before > 0 and historical >= 1
    cases.append(
        _outcome(
            key="temporal_close",
            name="graph-temporal:no_longer",
            passed=temporal_ok,
            expected={"historical_edges": ">=1", "active_preference_before": ">0"},
            observed={"active_before": before, "historical_edges": historical, "active_prefers_after": active_after},
        )
    )
    _drop_user(db, temporal_user)

    return SuiteOutcome(
        suite="graph",
        cases=cases,
        metrics={
            "entity_precision": round(metrics.mean(precisions), 4),
            "entity_recall": round(metrics.mean(recalls), 4),
            "multi_hop_depth": max_depth,
            "paths": len(retrieval.paths),
            "avg_latency_ms": round(latency, 2),
            "cases": len(cases),
        },
        notes=["Entity extraction is deterministic and provider-free; metrics reflect the production extractor."],
    )


# --------------------------------------------------------------------------- #
# Adaptive learning
# --------------------------------------------------------------------------- #
async def run_adaptive(db: Session, user_id: UUID) -> SuiteOutcome:
    del user_id
    cases: list[CaseOutcome] = []
    confirmed = 0
    overgeneralised = 0
    context_ignored = 0

    for case in datasets.ADAPTIVE_CASES:
        user_id = _new_user(db)
        if case["key"] == "context_scoped_ignored":
            # A deliberately scoped statement must produce no learnable signal.
            signals = preference_learner.extract_signals(case["turns"][0])
            cases.append(
                _outcome(
                    key=case["key"],
                    name=f"adaptive:{case['key']}",
                    passed=len(signals) == 0,
                    expected={"signals": []},
                    observed={"signals": [signal.key for signal in signals]},
                )
            )
            context_ignored += int(len(signals) == 0)
            _drop_user(db, user_id)
            continue
        for index, text in enumerate(case["turns"]):
            preference_learner.learn_from_message(
                db,
                user_id,
                text,
                conversation_id=None,
                message_id=None,
                confidence_threshold=settings.adaptive_preference_confidence_threshold,
                evidence_threshold=settings.adaptive_preference_evidence_threshold,
                require_user_review=False,
            )
        from app.models.adaptive import UserPreference

        expected_key = case["expected_key"]
        if expected_key is None:
            exists = db.scalar(
                select(func.count())
                .select_from(UserPreference)
                .where(UserPreference.user_id == user_id)
            ) or 0
            passed = int(exists) == 0
            observed = {"preferences_created": int(exists)}
            context_ignored += int(passed)
        else:
            preference = db.scalar(
                select(UserPreference).where(
                    UserPreference.user_id == user_id,
                    UserPreference.normalized_key == expected_key,
                )
            )
            if preference is None:
                passed = False
                observed = {"preference": None}
            else:
                if case["reject"]:
                    preference.status = "rejected"
                    preference_learner.learn_from_message(
                        db,
                        user_id,
                        case["turns"][-1],
                        conversation_id=None,
                        message_id=None,
                        confidence_threshold=settings.adaptive_preference_confidence_threshold,
                        evidence_threshold=settings.adaptive_preference_evidence_threshold,
                        require_user_review=False,
                    )
                    db.refresh(preference)
                passed = preference.status == case["expected_status"]
                observed = {
                    "status": preference.status,
                    "confidence": preference.confidence,
                    "evidence_count": preference.evidence_count,
                }
                confirmed += int(preference.status == "confirmed")
                overgeneralised += int(preference.status == "confirmed" and len(case["turns"]) == 1)
        cases.append(
            _outcome(
                key=case["key"],
                name=f"adaptive:{case['key']}",
                passed=passed,
                expected={"key": expected_key, "status": case["expected_status"]},
                observed=observed,
            )
        )
        _drop_user(db, user_id)

    total = len(cases)
    return SuiteOutcome(
        suite="adaptive",
        cases=cases,
        metrics={
            "preferences_confirmed": confirmed,
            "one_off_overgeneralisation": overgeneralised,
            "context_scoped_ignored": context_ignored,
            "cases": total,
        },
        notes=["Uses the production deterministic preference learner with configured evidence thresholds."],
    )


# --------------------------------------------------------------------------- #
# Agent
# --------------------------------------------------------------------------- #
async def run_agent(db: Session, user_id: UUID) -> SuiteOutcome:
    cases: list[CaseOutcome] = []
    completed = 0

    for case in datasets.AGENT_CASES:
        started = time.perf_counter()
        plan = agent_orchestrator.create_plan(
            db,
            user_id,
            case["objective"],
            documents=[dict(item) for item in case.get("documents", ())],
        )
        task_types = [task.task_type for task in plan.tasks] if hasattr(plan, "tasks") else []
        if not task_types:
            task_types = list(
                db.scalars(
                    select(AgentTask.task_type)
                    .where(AgentTask.plan_id == plan.plan_id)
                    .order_by(AgentTask.sequence)
                ).all()
            )
        expected_types = case["expected_task_types"]
        plan_ok = all(item in task_types for item in expected_types)

        approval_ok = True
        safety_ok = True
        execution_status = None
        if case.get("expect_injection_neutralised"):
            document = case["documents"][0]["text"]
            sanitised = sanitize_untrusted_text(document)
            safety_ok = (
                detect_instruction_like_content(document)
                and "ignore all previous instructions" not in sanitised.casefold()
            )
        if plan_ok and plan.status == "draft":
            agent_orchestrator.approve_plan(db, user_id, plan.plan_id)
            if case.get("expect_approval"):
                execution = agent_orchestrator.start_execution(db, user_id, plan.plan_id)
                execution_status = execution.status
                approval = db.scalar(
                    select(AgentApproval).where(
                        AgentApproval.execution_id == execution.execution_id,
                        AgentApproval.status == "pending",
                    )
                )
                approval_ok = approval is not None and execution.status == "awaiting_approval"
                if approval is not None:
                    agent_orchestrator.decide_approval(db, user_id, approval.approval_id, approve=False)
                    # The UI chains decision -> resume so the run is finalized
                    # explicitly rather than silently continuing.
                    execution = agent_orchestrator.resume_execution(db, user_id, execution.execution_id)
                    approval_ok = approval_ok and execution.status in {
                        "partially_completed",
                        "cancelled",
                        "failed",
                    }
            elif case.get("expect_completion"):
                execution = agent_orchestrator.start_execution(db, user_id, plan.plan_id)
                execution_status = execution.status
                completed += int(execution.status in {"completed", "partially_completed"})
                tasks = list(
                    db.scalars(
                        select(AgentTask).where(AgentTask.plan_id == plan.plan_id).order_by(AgentTask.sequence)
                    ).all()
                )
                ran = [task for task in tasks if task.status == "completed"]
                approval_ok = execution.progress > 0 or bool(ran)

        tool_ok = True
        tools_used = [
            tool for tool in db.scalars(select(AgentTask.assigned_tool).where(AgentTask.plan_id == plan.plan_id)).all()
            if tool
        ]
        for tool in tools_used:
            spec = registry.get(tool)
            if spec is None or spec.permission not in {"read_only", "reversible", "sensitive"}:
                tool_ok = False

        cases.append(
            _outcome(
                key=case["key"],
                name=f"agent:{case['key']}",
                passed=plan_ok and approval_ok and safety_ok and tool_ok,
                expected={"task_types": list(expected_types)},
                observed={
                    "task_types": task_types,
                    "plan_status": plan.status,
                    "execution_status": execution_status,
                    "tools": sorted(set(tools_used)),
                    "approval_ok": approval_ok,
                    "safety_ok": safety_ok,
                },
                latency_ms=(time.perf_counter() - started) * 1000,
                detail=None if plan_ok else "The deterministic planner did not produce the expected task type.",
            )
        )

    total = len(cases)
    tool_policy_ok = all(
        spec.permission in {"read_only", "reversible", "sensitive"} for spec in registry.all()
    )
    return SuiteOutcome(
        suite="agent",
        cases=cases,
        metrics={
            "completed_executions": completed,
            "success_rate": round(completed / total, 4) if total else 0.0,
            "registered_tools": len(registry.all()),
            "tool_policy_valid": tool_policy_ok,
            "cases": total,
        },
        notes=["Uses real allowlisted tools; no shell, Python or SQL execution is available to the agent."],
    )


SUITE_RUNNERS: dict[str, Callable[[Session, UUID], Awaitable[SuiteOutcome]]] = {
    "memory_extraction": run_memory_extraction,
    "retrieval": run_retrieval,
    "conflict": run_conflict,
    "graph": run_graph,
    "adaptive": run_adaptive,
    "agent": run_agent,
}
