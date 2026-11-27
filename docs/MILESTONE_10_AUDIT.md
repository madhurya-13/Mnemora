# Milestone 10 — Repository Audit

Audit date: 24 November 2026. Scope: the complete MNEMORA repository as delivered by
Milestones 1–9 (`backend/app`, `frontend`, `tests`, `alembic`, configuration, deployment files).

Every finding below is based on inspected code or an executed command. Where a concern was
suspected but not confirmed, it is labelled as a residual risk rather than a vulnerability.

---

## 1. Current system architecture

| Layer | Implementation |
| --- | --- |
| Frontend | Next.js 16 App Router, React 19, TypeScript, Tailwind CSS, React Flow, Lucide. Routes: `/`, `/memory`, `/graph`, `/agents`, `/evaluation`, `/monitoring`. |
| API | FastAPI + Pydantic v2, versioned under `/api/v1`, plus `/api/v1/health` and `/metrics`. |
| Persistence | SQLAlchemy 2 ORM + Alembic (7 revisions). SQLite by default; PostgreSQL supported via `DATABASE_URL` + psycopg. |
| Vector store | Persistent ChromaDB (`CHROMA_DB_PATH`), OpenAI or Gemini embeddings, graceful keyword fallback. |
| LLM | Google GenAI SDK (Gemini) for chat and memory extraction. |
| Memory engine | Extraction → candidate review → approval → indexed retrieval; hybrid retriever (semantic + keyword + ranking), usage statistics, conflict staging, lifecycle/decay. |
| Knowledge graph | Deterministic entity/relationship extraction, normalisation, multi-hop traversal, temporal facts, audit table. |
| Agent runtime | Deterministic planner, 11 allowlisted tools with Pydantic schemas, single-use approvals, verification, recovery, workflows, monitoring. |
| Voice/multimodal | Transcription abstraction, TTS endpoint, image/document ingestion with sanitisation. |
| Cross-cutting | Session identity, ownership-scoped repositories, request middleware, metrics registry, JSON logging. |

Request flow: browser → Next.js client components (`lib/*.ts`) → FastAPI router → service →
repository → SQLAlchemy/Chroma. Session identity is an opaque `HttpOnly` cookie resolved on the
server; every query is filtered by `user_id`.

## 2. Existing security mechanisms (before this milestone)

- Opaque, random, `HttpOnly`, `SameSite=Lax` session cookie created for guests on first request;
  the raw token is never stored (only its SHA-256 hash).
- Ownership checks in repositories and services for conversations, messages, memories, graph
  entities/relationships, agent plans/executions/approvals, workflows and uploads.
- Pydantic request/response schemas on every public route.
- CORS restricted to `FRONTEND_URL` with credentials; no wildcard origin.
- Secrets read from `backend/.env` (git-ignored); no key is exposed to the browser; only
  `NEXT_PUBLIC_API_URL` is public.
- Tool registry with schemas, permission levels and timeouts; approvals are bound to one task and
  consumed once.
- Upload size/type checks and filename sanitisation in the multimodal pipeline.

## 3. Missing or weak mechanisms found

| # | Finding | Evidence | Severity |
| --- | --- | --- | --- |
| S1 | No account system: identity existed only as an anonymous guest cookie, so sessions could not be recovered on another browser or protected by a password. | `app/services/session_service.py` only created guests; `User` had no `password_hash`. | High (product + security) |
| S2 | No rate limiting anywhere; chat, agent execution and auth endpoints could be hammered. | No limiter in the middleware stack before this milestone. | High |
| S3 | No request body cap; large JSON/upload bodies were parsed into memory. | `app/main.py` had no size middleware. | Medium |
| S4 | No security headers (CSP, `X-Frame-Options`, `nosniff`, referrer policy) and no request IDs. | Missing before `app/security/middleware.py`. | Medium |
| S5 | Error handling returned framework validation detail for malformed input, which can disclose internal field names and schema structure. | Bare `RequestValidationError` handler. | Low/Medium |
| S6 | No way to export or purge all of a user's memories; retention had no scheduled purge entry point. | `app/api/memories.py` lacked export/delete-all; no retention job. | High (privacy) |
| S7 | No verification that relational memory rows and Chroma vectors agree, and no repair path. | `vector_store.py` had no listing/delete reconciliation API. | High (integrity) |
| S8 | Agent tool policy was enforced per-tool but not validated as a whole (duplicate names, missing schemas, unsafe permissions). | Registry lacked `validate_tool_policy()`. | Medium |
| S9 | Structured logging did not mask credentials; a log line could echo an API key from an error message. | No masking filter before `app/security/logging_config.py`. | Medium |
| S10 | Production mode was indistinguishable from development: docs UI, debug logging and non-secure cookies were always on. | `settings` had no `environment`, `log_format` or cookie flags. | Medium |
| S11 | No measurable evaluation of memory quality, retrieval quality or agent behaviour; no benchmark suite. | No `app/evaluation/`, no `scripts/`. | High (measurability) |
| S12 | No Docker, compose, CI pipeline or backup procedure in the repository. | Missing `Dockerfile`, `.github/workflows/`, `docs/BACKUP_AND_RECOVERY.md`. | High (deployability) |

Residual risks identified but **not** exploited or proven: prompt injection through retrieved
memory is mitigated by untrusted-context labelling but no model-level guarantee exists; SQLite
serialises writes under concurrency; the in-process rate limiter resets on restart and is
per-worker.

## 4. Testing coverage before this milestone

- 164 backend tests passing (`pytest -q`), covering memory pipeline, retrieval, adaptive learning,
  graph, agents, voice, workflows and API contracts.
- No security test directory, no evaluation tests, no monitoring tests, no end-to-end workflow
  suite, no frontend tests (no test runner configured).
- Baseline runtime of the full suite: ~35 s on the audit machine.

## 5. Existing performance bottlenecks

Measured with `scripts/performance_benchmark.py` (300 memories, 200 retrieval events, 30
iterations, 2 vCPU Linux container, Python 3.12.3, SQLite):

| Scenario | p50 | Observed problem |
| --- | --- | --- |
| `retrieval_usage_query_uncached` | 7.7 ms | Usage counts for retrieval analytics were recomputed on every search. |
| `agent_planning` | 10.9 ms | Acceptable; dominated by tool-schema validation. |
| `http_memory_search` | 5.9 ms | Includes the usage-count query above. |
| `memory_stats` | 2.0 ms p50 (mean inflated by first-call warm-up) | Aggregation over memories; acceptable. |

No N+1 query storm was found: memory lists use explicit `selectinload`/`joinedload` where
relationships are rendered, and endpoints paginate.

## 6. Database issues

- `memory_agent.db` (SQLite) is the default; there were no indexes on `users.email` because the
  column did not exist.
- Alembic had 6 revisions with a linear chain; no downgrade had ever been exercised for 0005–0006.
- No persisted evaluation tables, so evaluation history could not be stored or compared.
- SQLite `ALTER TABLE` limitations require batch mode for adding columns; handled in
  `0007_milestone10_security_evaluation.py`.
- Verified in this milestone: `alembic upgrade head` on a fresh SQLite file completes and reports
  `0007_milestone10_security_evaluation (head)`.

## 7. Memory reliability concerns

- When embeddings or Chroma were unavailable, retrieval surfaced an error path instead of a
  deterministic fallback. Chat stayed usable only because extraction is separate.
- Deleting a memory removed the relational row and attempted vector deletion, but there was no
  verification and no way to detect vectors left behind by a failed delete.
- Retention/expiry existed in the lifecycle model but had no execution entry point.
- Duplicate/conflict handling staged global conflicts for context-scoped statements (for example
  "for this project I use Go"), which could overwrite unrelated preferences.

## 8. Agent execution risks

- Tools are allowlisted and schema-validated, and shell/Python/SQL execution is not registered,
  but the registry itself had no structural validation.
- Approvals were single-use and task-bound; there was no test asserting that a replayed or
  mismatched approval fails.
- Failures were recorded, but recovery/retry semantics were not covered by automated tests.

## 9. Deployment limitations

- Only manual `uvicorn`/`next dev` instructions existed; no container images, no healthcheck
  contract for orchestrators, no compose file.
- Migrations were run by hand; there was no startup sequencing.
- No CI, so regressions were only caught locally.
- SQLite on a container filesystem would lose data without a volume; no backup script existed.
- `/metrics` did not exist, so Prometheus-style scraping was impossible.

## 10. Prioritised roadmap (as implemented)

1. Account layer on the existing cookie session (no second auth system) + password hashing.
2. Request hardening: body limits, security headers, rate limits, generic validation errors,
   production CORS/docs policy, structured safe logging.
3. Privacy controls: export, retention purge, delete-all with explicit confirmation, index
   reconciliation, vector `list/delete` support.
4. Security test suite covering 20 required scenarios.
5. Evaluation framework + persisted runs + dashboard, with honest skipping when no LLM key.
6. Measured performance work: bounded usage-count cache (no new infrastructure).
7. Reliability: semantic fallback to keyword retrieval, context-scoped conflict guard, index
   consistency endpoint and repair.
8. Monitoring: health/readiness/status/metrics/admin overview + dashboard.
9. Backup script and documented restore/rollback procedure.
10. Docker, compose, CI, configuration validation, deployment documentation.

## 11. Components deliberately not modified

- `app/retrieval/hybrid_retriever.py` ranking weights and score fusion (only added a cache and a
  fallback path) — changing them would invalidate Milestone 5 behaviour.
- `app/agents/planner.py` and the tool registry contracts (only added validation) — Milestone 9
  determinism is a documented guarantee.
- `app/knowledge_graph/` traversal semantics (only widened proper-name matching for lowercase
  connectors such as "University of Munich").
- `alembic/versions/0001`–`0006` — history is immutable; new schema lives in `0007`.
- Existing UI identity (dark `#080a12` palette, violet accents, layout) — new pages reuse it.
- SQLite remains the default. PostgreSQL is supported and documented, but migrating was not
  justified for a single-instance deployment and would risk data loss without user consent.
