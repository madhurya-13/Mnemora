# Final Architecture

MNEMORA is a single-tenant-per-instance AI assistant with persistent, user-scoped memory, a
knowledge graph and a bounded agent runtime. This document describes the system as implemented after
Milestone 10.

## 1. Layers

### Frontend (Next.js 16 App Router)

| Route | Purpose |
| --- | --- |
| `/` | Chat workspace, conversation history, account panel |
| `/memory` | Memory review, editing, deletion, search, statistics |
| `/graph` | Interactive knowledge graph (React Flow), traversal, entity merge |
| `/agents` | Agent Control Center: plans, executions, approvals, workflows, analytics |
| `/evaluation` | Evaluation runs, per-suite metrics, failed cases, comparison |
| `/monitoring` | Health, dependency status, request metrics, index consistency |

Client modules in `frontend/lib/` (`api.ts`, `evaluation.ts`, `monitoring.ts`, `auth.ts`, …) are the
only place that knows API paths. Components render loading skeletons, empty states and inline errors;
no mock data is used.

### API (FastAPI)

- `/api/v1/auth/*` — register, login, logout, password change, `me`.
- `/api/v1/conversations/*`, `/api/v1/chat`, `/api/v1/chat/stream` — conversation persistence and
  Gemini responses.
- `/api/v1/memories/*` — list/create/approve/reject/edit/delete, search, stats, extraction retry,
  export, retention purge, delete-all.
- `/api/v1/graph/*` — entities, relationships, merge/undo, visualization, search, traversal,
  insights, rebuild.
- `/api/v1/agents/*` — plans, executions, approvals, tools, workflows, analytics.
- `/api/v1/voice/*`, `/api/v1/multimodal/*` — transcription, speech, image/document ingestion.
- `/api/v1/evaluation/*` — datasets, run, runs, summary, compare, run detail.
- `/api/v1/system/*` — health, readiness, status, metrics, index consistency/reconcile, admin
  overview; plus `/metrics` for Prometheus.

Every router resolves identity through `session_service` and scopes queries by `user_id`.

### Services

| Service | Responsibility |
| --- | --- |
| `memory_service` | Candidate creation, safety screening, duplicates, conflicts, approval, history, lifecycle |
| `hybrid_retriever` | Semantic + keyword retrieval, ranking, usage statistics, cached counts, fallback |
| `extraction` | LLM-backed candidate extraction, job status, retries |
| `adaptive` | Preference/pattern learning with confidence thresholds and feedback |
| `knowledge_graph` | Deterministic entity/relationship extraction, normalisation, traversal, audit |
| `agent_orchestrator` | Deterministic planning, task execution, approvals, verification, recovery |
| `monitoring` | Aggregates health, counts and dependency state from persisted rows |
| `privacy` | Export, retention purge, delete-all, index confirmation |
| `reconciliation` | Detects and repairs relational/vector drift |
| `evaluation` | Datasets, metric computation, suite execution, persistence |

### Persistence

- **SQLAlchemy 2 + Alembic** (`0001`–`0007`): users, sessions, conversations, messages, memories,
  history, conflicts, extraction jobs, preferences, patterns, feedback, graph entities/
  relationships/audit, agent plans/tasks/executions/approvals/workflows, evaluation runs/results.
- **SQLite** default; **PostgreSQL** supported by URL. All access through repositories/services.
- **ChromaDB** persistent directory for embeddings; metadata carries `user_id` and `memory_id`.
  The relational row is authoritative; the index is derived and repairable.

### Deployment

- `backend/Dockerfile` (non-root, healthcheck, migrations at start).
- `frontend/Dockerfile` (multi-stage, standalone Next.js output).
- `docker-compose.yml` with a named data volume, health-gated startup and loopback-bound ports.
- `.github/workflows/ci.yml`: backend compile + config validation + full tests + benchmark smoke,
  frontend lint + build, repository secret scan, advisory dependency audit, container builds.

## 2. Diagram

```mermaid
flowchart TB
  subgraph Browser
    UI["Next.js App Router<br/>/ · /memory · /graph<br/>/agents · /evaluation · /monitoring"]
    LIB["lib/*.ts API clients"]
  end

  subgraph API["FastAPI (app/main.py)"]
    MW["Middleware<br/>request-id · body limit<br/>security headers · rate limit"]
    AUTH["/auth<br/>cookie session + PBKDF2"]
    CHAT["/chat<br/>Gemini streaming"]
    MEM["/memories<br/>review · export · purge"]
    GRAPH["/graph<br/>entities · traversal"]
    AGENT["/agents<br/>plans · approvals · workflows"]
    EVAL["/evaluation<br/>datasets · runs · compare"]
    SYS["/system + /metrics<br/>health · status · reconcile"]
  end

  subgraph Core
    SESS["session_service<br/>ownership scope"]
    MS["memory_service"]
    EXT["extraction"]
    RET["hybrid_retriever<br/>+ usage cache"]
    ADP["adaptive learner"]
    KGS["knowledge_graph"]
    ORC["agent_orchestrator<br/>tool registry · policy"]
    PRI["privacy"]
    REC["reconciliation"]
    MON["monitoring"]
  end

  DB[("SQLAlchemy / Alembic<br/>SQLite or PostgreSQL")]
  VEC[("ChromaDB<br/>vectors + metadata")]
  LLM["Google Gemini"]
  EMB["Embeddings<br/>OpenAI or Gemini"]

  UI --> LIB --> MW
  MW --> AUTH & CHAT & MEM & GRAPH & AGENT & EVAL & SYS
  AUTH --> SESS
  MEM --> MS
  MS --> EXT
  MS --> RET
  MS --> ADP
  MS --> KGS
  MEM --> PRI
  AGENT --> ORC
  SYS --> MON
  SYS --> REC
  CHAT --> LLM
  EXT --> LLM
  RET --> VEC
  RET --> EMB
  MS --> DB
  GRAPH --> DB
  AGENT --> DB
  EVAL --> MS & RET & KGS & ADP & ORC
  PRI --> VEC
  REC --> DB
  REC --> VEC
  SESS --> DB
```

## 3. Key flows

**Chat with memory.** Browser → `/api/v1/chat` → session identity → history load (bounded) →
retrieval of approved memories (semantic, falling back to keyword + ranking) → prompt with
untrusted-context labels → Gemini stream → persist assistant message → extraction job → reviewable
candidates.

**Approval and indexing.** Candidate approved → relational state `approved` → embedding + Chroma
upsert via outbox → retrieval can return it → `/system/index/consistency` can verify it.

**Agent execution.** Objective → deterministic plan → optional approval → execution → per-task
allowlisted tool call with schema validation → verification → persisted events; sensitive actions
create single-use approvals that bind the task and parameters.

**Evaluation.** Synthetic user → suite case executed against production services → expected/observed
persisted → metrics aggregated per run → dashboard reads persisted rows only.

## 4. Cross-cutting guarantees

- Ownership is enforced at query level, not only in handlers.
- Relational memory is authoritative; the vector index is rebuildable.
- Provider absence degrades features (chat unavailable, keyword retrieval, skipped LLM eval cases)
  rather than corrupting data.
- Security controls are middleware-level and tested; no secret is logged, returned or committed.
- All reported metrics come from persisted runs or measured benchmarks.
