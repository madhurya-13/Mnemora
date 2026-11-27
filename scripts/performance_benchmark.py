"""Measure MNEMORA performance on a synthetic database.

No provider keys are required: the benchmark uses the real retrieval, ranking,
memory and agent-planning code paths with semantic search unavailable (the
documented keyword fallback). Every number printed comes from this run; nothing
is hard-coded.

Usage (from the project root):

    PYTHONPATH=backend python backend/.venv/bin/python scripts/performance_benchmark.py

Options:
    --memories 300        number of approved memories per benchmark user
    --retrievals 200      number of recorded retrieval events (usage history)
    --iterations 40       timed iterations per scenario
    --json                emit machine-readable JSON as well as the table
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import platform
import statistics
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

BACKEND = Path(__file__).resolve().parents[1] / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

import httpx  # noqa: E402
from sqlalchemy import select  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402

from app.config import settings  # noqa: E402
from app.database.base import Base  # noqa: E402
from app.database.db import get_db, make_engine  # noqa: E402
from app.main import app  # noqa: E402
from app.memory import service  # noqa: E402
from app.models.memory import Memory, MemoryRetrievalEvent, MemoryRetrievalItem  # noqa: E402
from app.models.user import User  # noqa: E402
from app.retrieval import hybrid_retriever  # noqa: E402

CATEGORIES = ("preferences", "education", "career", "interests", "projects", "goals", "personal")
TOPICS = (
    "Python", "FastAPI", "React", "SQL", "data analysis", "machine learning",
    "distributed systems", "typescript", "testing", "databases", "Rust", "design",
)


def _seed(factory, memories: int, retrievals: int) -> tuple[str, str]:
    with factory() as db:
        user = User(guest_session_hash=f"benchmark-{uuid4().hex}", username="Benchmark", role="guest")
        db.add(user)
        db.commit()
        db.refresh(user)
        user_id = user.user_id
        rows = []
        for index in range(memories):
            topic = TOPICS[index % len(TOPICS)]
            category = CATEGORIES[index % len(CATEGORIES)]
            rows.append(
                Memory(
                    user_id=user_id,
                    content=f"I prefer {topic} for {category} work related to project {index}.",
                    category=category,
                    importance=0.5 + (index % 5) / 10,
                    confidence=0.8,
                    memory_type="stable",
                    source="benchmark",
                    source_message_ids=[],
                    approval_status="approved",
                    vector_sync_status="synced",
                )
            )
        db.add_all(rows)
        db.commit()
        memory_ids = list(db.scalars(select(Memory.memory_id).where(Memory.user_id == user_id)).all())
        for index in range(retrievals):
            event = MemoryRetrievalEvent(
                user_id=user_id,
                intent="preference_recall",
                query_type="preference",
                category=None,
                candidate_count=5,
                selected_count=1,
                excluded_count=4,
                latency_ms=1.0,
            )
            db.add(event)
            db.flush()
            db.add(
                MemoryRetrievalItem(
                    event_id=event.event_id,
                    memory_id=memory_ids[index % len(memory_ids)],
                    rank=1,
                    selected=True,
                    reason="benchmark",
                    semantic_score=0.5,
                    keyword_score=0.5,
                    importance_score=0.5,
                    confidence_score=0.5,
                    recency_score=0.5,
                    category_score=0.5,
                    usage_score=0.5,
                    final_score=0.5,
                )
            )
        db.commit()
        return str(user_id), str(user_id)


def _stats(samples: list[float]) -> dict[str, float]:
    ordered = sorted(samples)
    def percentile(q: float) -> float:
        index = min(len(ordered) - 1, max(0, int(round(q * (len(ordered) - 1)))))
        return ordered[index]
    return {
        "count": len(ordered),
        "mean_ms": round(statistics.fmean(ordered), 3),
        "p50_ms": round(percentile(0.50), 3),
        "p95_ms": round(percentile(0.95), 3),
        "max_ms": round(ordered[-1], 3),
    }


async def _timed(coro_factory, iterations: int) -> dict[str, float]:
    samples: list[float] = []
    for _ in range(iterations):
        started = time.perf_counter()
        await coro_factory()
        samples.append((time.perf_counter() - started) * 1000)
    return _stats(samples)


def _http_timed(method: str, path: str, *, jar: httpx.Cookies, iterations: int, json_body=None) -> dict[str, float]:
    samples: list[float] = []

    async def run():
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://benchmark", cookies=jar
        ) as client:
            for _ in range(iterations):
                started = time.perf_counter()
                response = await client.request(method, path, json=json_body)
                samples.append((time.perf_counter() - started) * 1000)
                if response.status_code >= 500:
                    raise RuntimeError(f"{method} {path} returned {response.status_code}: {response.text[:200]}")
                jar.update(response.cookies)
            return response

    asyncio.run(run())
    return _stats(samples)


async def _agent_plan(factory, user_id: str) -> None:
    from app.agents import agent_orchestrator

    async def once():
        with factory() as db:
            agent_orchestrator.create_plan(db, __import__("uuid").UUID(user_id), "Create a plan to learn Python fundamentals.")

    await _timed(once, ITERATIONS // 2)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--memories", type=int, default=300)
    parser.add_argument("--retrievals", type=int, default=200)
    parser.add_argument("--iterations", type=int, default=40)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()

    global ITERATIONS
    ITERATIONS = max(5, args.iterations)

    with tempfile.TemporaryDirectory() as tmp:
        database_url = f"sqlite:///{Path(tmp, 'benchmark.sqlite3').as_posix()}"
        engine = make_engine(database_url)
        Base.metadata.create_all(engine)
        factory = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)

        def override_get_db():
            db = factory()
            try:
                yield db
            finally:
                db.close()

        app.dependency_overrides[get_db] = override_get_db
        user_id, _ = _seed(factory, args.memories, args.retrievals)

        # Warm-up so imports and caches are not counted in the first sample.
        async def warmup():
            with factory() as db:
                await hybrid_retriever.retrieve(db, __import__("uuid").UUID(user_id), "Python preferences")

        asyncio.run(warmup())

        results: dict[str, dict] = {}

        async def retrieval_once():
            with factory() as db:
                await hybrid_retriever.retrieve(db, __import__("uuid").UUID(user_id), "Which language do I prefer?")

        settings.retrieval_usage_cache_seconds = 0
        hybrid_retriever.clear_usage_cache()
        results["retrieval_usage_query_uncached"] = asyncio.run(_timed(retrieval_once, ITERATIONS))

        settings.retrieval_usage_cache_seconds = 30
        hybrid_retriever.clear_usage_cache()
        results["retrieval_usage_query_cached"] = asyncio.run(_timed(retrieval_once, ITERATIONS))

        async def listing_once():
            with factory() as db:
                service.list_memories(db, __import__("uuid").UUID(user_id), limit=50)

        results["memory_list_50"] = asyncio.run(_timed(listing_once, ITERATIONS))

        async def stats_once():
            with factory() as db:
                service.memory_stats(db, __import__("uuid").UUID(user_id))

        results["memory_stats"] = asyncio.run(_timed(stats_once, ITERATIONS))

        jar = httpx.Cookies()
        results["http_health"] = _http_timed("GET", "/api/v1/system/health", jar=jar, iterations=ITERATIONS)
        results["http_system_status"] = _http_timed("GET", "/api/v1/system/status", jar=jar, iterations=max(5, ITERATIONS // 2))
        results["http_memory_list"] = _http_timed("GET", "/api/v1/memories?limit=50", jar=jar, iterations=ITERATIONS)
        results["http_memory_search"] = _http_timed(
            "POST",
            "/api/v1/memories/search",
            jar=jar,
            iterations=max(5, ITERATIONS // 2),
            json_body={"query": "Which language do I prefer?"},
        )
        results["http_evaluation_datasets"] = _http_timed(
            "GET", "/api/v1/evaluation/datasets", jar=jar, iterations=max(5, ITERATIONS // 2)
        )

        import uuid

        asyncio.run(_agent_plan(factory, user_id))

        def plan_once():
            from app.agents import agent_orchestrator

            with factory() as db:
                started = time.perf_counter()
                agent_orchestrator.create_plan(db, uuid.UUID(user_id), "Create a plan to learn Python fundamentals.")
                return (time.perf_counter() - started) * 1000

        samples = [plan_once() for _ in range(max(5, ITERATIONS // 2))]
        results["agent_planning"] = _stats(samples)

        payload = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "environment": {
                "python": platform.python_version(),
                "platform": platform.platform(),
                "cpu_count": os.cpu_count(),
                "database": "sqlite (temporary file)",
                "semantic_search": "disabled (no provider key; keyword + ranking path)",
                "machine": platform.machine(),
            },
            "dataset": {
                "memories": args.memories,
                "retrieval_events": args.retrievals,
                "iterations": ITERATIONS,
            },
            "results": results,
        }

        print("MNEMORA performance benchmark")
        print(f"dataset: {args.memories} memories, {args.retrievals} retrieval events, {ITERATIONS} iterations")
        print(f"environment: {payload['environment']}")
        print("")
        print(f"{'scenario':<34}{'p50 ms':>10}{'p95 ms':>10}{'mean ms':>10}")
        for name, stats in results.items():
            print(f"{name:<34}{stats['p50_ms']:>10.3f}{stats['p95_ms']:>10.3f}{stats['mean_ms']:>10.3f}")

        uncached = results["retrieval_usage_query_uncached"]["mean_ms"]
        cached = results["retrieval_usage_query_cached"]["mean_ms"]
        if uncached > 0:
            print("")
            print(f"usage-count cache: {uncached:.3f} ms -> {cached:.3f} ms mean ({100 * (uncached - cached) / uncached:+.1f}% change)")

        if args.json:
            output = Path("performance_results.json")
            output.write_text(json.dumps(payload, indent=2), encoding="utf-8")
            print(f"\nJSON written to {output}")

        app.dependency_overrides.pop(get_db, None)
        engine.dispose()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
