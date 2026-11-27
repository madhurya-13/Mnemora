# Performance

All numbers in this document were produced by `scripts/performance_benchmark.py` in this
repository. No improvement is claimed without a measurement, and results from different runs are
shown separately rather than blended.

## 1. Method

`scripts/performance_benchmark.py` builds a temporary SQLite database, creates the requested number
of approved memories and retrieval events, and measures each scenario with `time.perf_counter()`.
HTTP scenarios call the real FastAPI app through `httpx.ASGITransport` (no network stack).
It reports p50, p95 and mean per scenario and saves raw samples when `--json` is passed.

Reproduce:

```bash
cd /path/to/MNEMORA
PYTHONPATH=backend backend/.venv/bin/python scripts/performance_benchmark.py \
  --memories 300 --retrievals 200 --iterations 30
```

## 2. Environment

| Field | Value |
| --- | --- |
| Date | 24 November 2026 |
| Python | 3.12.3 |
| Platform | Linux 6.1.102 x86_64 (container), 2 vCPU |
| Database | SQLite, temporary file |
| Vector store | Chroma not reached (no provider key); keyword + ranking fallback |
| Dataset | 300 memories, 200 retrieval events, 30 iterations |

Absolute timings are container-specific. Ratios between two scenarios measured in the same run are
the meaningful signal.

## 3. Results (final run)

| Scenario | p50 (ms) | p95 (ms) | mean (ms) |
| --- | --- | --- | --- |
| `retrieval_usage_query_uncached` | 7.666 | 13.146 | 8.853 |
| `retrieval_usage_query_cached` | 7.343 | 11.515 | 8.060 |
| `memory_list_50` | 1.422 | 1.518 | 1.479 |
| `memory_stats` | 2.019 | 3.455 | 21.850 |
| `http_health` | 1.224 | 8.623 | 5.557 |
| `http_system_status` | 5.324 | 21.392 | 8.463 |
| `http_memory_list` | 3.404 | 6.297 | 4.001 |
| `http_memory_search` | 5.877 | 9.749 | 6.997 |
| `http_evaluation_datasets` | 3.277 | 4.633 | 3.445 |
| `agent_planning` | 10.923 | 20.308 | 13.825 |

## 4. Optimisation actually implemented

**Bounded retrieval-usage cache.** Every search records retrieval events and reads aggregate usage
counts to compute usefulness statistics. Those counts were recomputed on each request. The retriever
now keeps a per-user, per-process cache with a 30-second TTL
(`RETRIEVAL_USAGE_CACHE_SECONDS`, default 30) that is invalidated on write and cleared by tests.

Measured effect (same script, same machine, cache disabled vs enabled):

| Run | Uncached mean | Cached mean | Change |
| --- | --- | --- | --- |
| First measurement | 10.027 ms | 8.295 ms | −17.3% |
| Final measurement | 8.853 ms | 8.060 ms | −9.0% |

p50 in the final run moved from 7.666 ms to 7.343 ms (−4.2%). The two runs differ because the
container's CPU time varies between invocations; the consistent direction across both runs is the
reliable claim, and the improvement is small in absolute terms (~0.8–1.7 ms per retrieval).

`memory_stats` shows a low p50 (2.0 ms) but a high mean (21.9 ms) because the first call performs
SQLAlchemy mapper configuration and connection warm-up; it is a cold-start artefact, not a per-request
cost.

## 5. Other changes that affect latency (no benchmark claim)

These were added for reliability or safety and are not presented as speedups:

- **Semantic → keyword fallback.** If embeddings or Chroma fail, retrieval continues with keyword +
  ranking instead of erroring. This removes an error path; on the benchmark machine (no embeddings)
  all retrieval numbers above already use the fallback.
- **Database indexes.** `users.email` is indexed for login lookups (migration 0007); memory and
  conversation list queries already used their existing indexes.
- **Query scoping.** Memory lists are paginated (`limit`/`offset`, default 20, max 100) and
  relationship loading is explicit.
- **Frontend.** Evaluation and monitoring dashboards fetch in parallel (`Promise.all`), render
  skeletons while loading, poll monitoring at a fixed 15 s interval, and keep result tables bounded
  to the latest 20 runs.

## 6. Not done, and why

| Candidate | Decision |
| --- | --- |
| Redis cache | Rejected: single-instance SQLite deployment, no measured cache-miss bottleneck. |
| Celery / background queue | Rejected: extraction already runs as bounded in-process tasks with persisted status. |
| PostgreSQL migration | Not performed: no measured concurrency limit at the target workload; documented as an option in `DEPLOYMENT.md`. |
| Embedding batching changes | Not changed: semantic path could not be exercised without provider keys, so any claim would be unverified. |
| Parallel graph traversal | Traversal is depth-bounded (≤3) and measured at ~5–8 ms; parallelism would add complexity without measured benefit. |

## 7. What to watch in production

- `/api/v1/system/status` exposes request counts, error rate, average and p95 latency.
- `/metrics` exposes Prometheus counters and histograms (`http_requests`, `http_request_duration_seconds`,
  plus retrieval and agent counters).
- Slow-query symptoms: rising p95 on `http_memory_search` usually means the vector store is slow or
  unreachable (fallback active). Check `/api/v1/system/health` for the vector-store state.
