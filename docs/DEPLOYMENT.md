# Deployment

MNEMORA is a FastAPI backend plus a Next.js frontend, with SQLite (default) or PostgreSQL and a
Chroma persistent directory. This document covers a container deployment, a manual production run,
health checks, rollback and hosting options.

> Verification status: the compose file, Dockerfiles, migrations and configuration validator are in
> the repository. `docker compose config --quiet` validates the compose file once `backend/.env`
> exists. Migration `alembic upgrade head` was executed against a fresh SQLite database and
> reached `0007 (head)`. The container **images were not built in the development container** used
> for this milestone because its Docker daemon socket is not accessible; build them once on your
> machine before deploying (`docker compose build`). CI includes a container-build job.

## 1. Prerequisites

- Docker Engine 24+ with Compose v2 (recommended), or Python 3.11+/Node 20.9+ for a manual run.
- A Google AI Studio key for chat/extraction (`GOOGLE_API_KEY`).
- Optional: an OpenAI key for embeddings (`OPENAI_API_KEY`), or set
  `MEMORY_EMBEDDING_PROVIDER=google` to reuse the Google key.
- A host with a persistent disk. SQLite requires a single backend instance; see §10.

## 2. Environment setup

```bash
cp backend/.env.example backend/.env
# edit backend/.env: GOOGLE_API_KEY, OPENAI_API_KEY (optional),
# ENVIRONMENT=production, LOG_FORMAT=json, SESSION_COOKIE_SECURE=true,
# FRONTEND_URL=https://your-frontend-host
cp frontend/.env.local.example frontend/.env.local   # manual run only
```

Compose used for relative paths (`docker-compose.yml`) and overrides
`DATABASE_URL=sqlite:////data/mnemora.db`, `CHROMA_DB_PATH=/data/chroma`.

### Required and important variables

| Variable | Required | Default | Notes |
| --- | --- | --- | --- |
| `GOOGLE_API_KEY` | for chat | empty | Chat and LLM extraction are unavailable without it; the app still runs. |
| `OPENAI_API_KEY` | for semantic search | empty | Without it retrieval uses keyword + ranking fallback. |
| `DATABASE_URL` | no | `sqlite:///./memory_agent.db` | In the image: `sqlite:////data/mnemora.db`. PostgreSQL: `postgresql+psycopg://user:pass@host/db`. |
| `CHROMA_DB_PATH` | no | `./chroma_db` | In the image: `/data/chroma`. |
| `ENVIRONMENT` | yes (prod) | `development` | `production` disables docs and enforces checks. |
| `FRONTEND_URL` | yes | `http://localhost:3000` | CORS origin; must be the real browser origin. |
| `SESSION_COOKIE_SECURE` | yes (prod) | `false` | `true` behind HTTPS; the image sets `true`. |
| `SESSION_COOKIE_SAME_SITE` | no | `lax` | `strict` for a single-origin deployment. |
| `RATE_LIMIT_ENABLED` | yes (prod) | `true` | Keep enabled in production. |
| `MAX_REQUEST_BODY_BYTES` | no | `12582912` | 12 MiB; lower it if you do not upload documents. |
| `LOG_LEVEL` / `LOG_FORMAT` | no | `INFO` / `text` | `json` in the container. |
| `NEXT_PUBLIC_API_URL` | frontend build | `http://localhost:8000` | Public base URL of the API; baked at build time. |

Never place secrets in `NEXT_PUBLIC_*` variables. `backend/.env` is git-ignored.

Validate configuration before starting:

```bash
cd backend && PYTHONPATH=. .venv/bin/python ../scripts/validate_config.py
```

It fails if `ENVIRONMENT=production` with a non-secure cookie, a localhost `FRONTEND_URL`, disabled
rate limiting, an invalid tool policy or a malformed key.

## 3. Docker

```bash
docker compose build
docker compose up -d
docker compose ps
docker compose logs -f backend
```

- Backend: `python:3.12-slim`, non-root `appuser`, `alembic upgrade head` then
  `uvicorn --proxy-headers`, healthcheck `GET /api/v1/system/health`.
- Frontend: multi-stage Node 22 with Next.js standalone output, non-root, healthcheck on `/`.
- Data: named volume `mnemora_data` mounted at `/data` (database + Chroma). Do not use an anonymous
  volume, and do not `docker compose down -v` unless you intend to delete user data.
- Ports are published on `127.0.0.1` only; put a reverse proxy in front for TLS.
- `frontend` depends on `backend` being healthy.

For a non-local deployment set these before `up`:

```bash
export FRONTEND_URL=https://app.example.com
export NEXT_PUBLIC_API_URL=https://api.example.com
export SESSION_COOKIE_SECURE=true
```

`NEXT_PUBLIC_API_URL` is compiled into the browser bundle when the frontend image is built, so
rebuild the frontend image after changing it.

## 4. Local production simulation

```bash
# terminal 1
cd backend
PYTHONPATH=. ENVIRONMENT=production SESSION_COOKIE_SECURE=false \
  LOG_FORMAT=json RATE_LIMIT_ENABLED=true FRONTEND_URL=http://localhost:3000 \
  .venv/bin/python -m uvicorn app.main:app --host 0.0.0.0 --port 8000

# terminal 2
cd frontend
npm ci && npm run build && npm start
```

`SESSION_COOKIE_SECURE=false` is required only because localhost is HTTP; never do this on a real
domain. Production mode disables `/docs`, `/redoc` and `/openapi.json`.

## 5. Build and run commands (manual, Windows PowerShell)

```powershell
cd backend
py -3.11 -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
alembic upgrade head
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000

cd ..\frontend
npm ci
npm run build
npm start
```

## 6. Database migrations

- The backend container runs `alembic upgrade head` on every start; migrations are additive and
  idempotent, and the app does not start if a migration fails.
- Manual: `cd backend && PYTHONPATH=. alembic upgrade head`, `alembic current`, `alembic history`.
- Always back up first: `python scripts/backup_database.py --out backups`.
- Rollback: `alembic downgrade -1` for 0007, or restore the pre-upgrade backup (preferred in
  production). Never edit an applied revision. See `BACKUP_AND_RECOVERY.md`.

## 7. Health checks

| Endpoint | Purpose | Expected |
| --- | --- | --- |
| `GET /api/v1/system/health` | liveness (no sensitive detail) | `200 {"status":"healthy"}` |
| `GET /api/v1/system/readiness` | DB + vector readiness | `200` ready, `503` not ready |
| `GET /api/v1/system/status` | counts, dependency states, HTTP metrics | `200` |
| `GET /metrics` | Prometheus text format | `200` |
| `GET /api/v1/system/index/consistency` | vector/relational drift | `200` |

```bash
curl -fsS http://127.0.0.1:8000/api/v1/system/health
curl -fsS http://127.0.0.1:8000/api/v1/system/readiness
curl -fsS http://127.0.0.1:3000/ > /dev/null
```

## 8. Troubleshooting

| Symptom | Cause / fix |
| --- | --- |
| Backend exits immediately on start | Migration failed. Read `docker compose logs backend`; restore backup or fix the revision. |
| `database: unhealthy` in status | Volume not mounted or `DATABASE_URL` path not writable by `appuser`. |
| Browser calls fail with CORS | `FRONTEND_URL` must equal the browser origin exactly (scheme + host + port). |
| Login works, then 401/403 in another tab | `SESSION_COOKIE_SECURE=true` over HTTP. Use TLS, or set `false` only for local HTTP. |
| Chat returns 503 | `GOOGLE_API_KEY` missing/invalid. `/api/v1/system/status` shows the LLM state. |
| Search returns keyword-only results | Embeddings unavailable or provider key missing; status reports `embeddings_configured: false`. |
| `approved_but_unsynced > 0` | Call `POST /api/v1/system/index/reconcile`. |
| Frontend shows old API host | `NEXT_PUBLIC_API_URL` is baked at build: rebuild the image. |
| `429 Too Many Requests` | Rate limit hit; check `Retry-After`, tune `*_RATE_LIMIT_*`. |

## 9. Rollback

1. Keep the previous image tag: `docker build -t mnemora-backend:$(git rev-parse --short HEAD)`.
2. To roll back: `docker compose down`, set the previous image tag (or `git checkout <tag>` and
   rebuild), restore the database backup taken before the upgrade, `docker compose up -d`.
3. Verify with the health and consistency endpoints and one login.

## 10. Data store choice

SQLite is the default and is appropriate for a single instance with a persistent disk (personal or
small-team deployment). It serialises writes and is not suitable for multiple backend replicas
writing concurrently.

Move to PostgreSQL when you need horizontal scaling, concurrent writers, or managed backups:

1. Provision PostgreSQL and set `DATABASE_URL=postgresql+psycopg://…` (driver already listed).
2. Run `alembic upgrade head` against the new database.
3. Migrate data explicitly (SQLAlchemy export/import or `pgloader`); the app has no automatic
   SQLite→PostgreSQL copier, and a blind copy is not supported.
4. Re-index memories (embedding spaces are independent of the database, so the Chroma volume can be
   reused if the provider is unchanged).

Do not switch database engines without a backup and a verification pass.

## 11. Hosting options and cost

| Component | Option | Cost / notes |
| --- | --- | --- |
| Backend | Any container host with a persistent volume: Fly.io (small VM + volume), Railway/Render (paid disk), or a VPS with Docker Compose | Free tiers often sleep or lack a persistent disk. A VPS with Docker is the cheapest reliable option. |
| Frontend | Vercel free tier, Cloudflare Pages, or the same compose stack | Set `NEXT_PUBLIC_API_URL` at build time; the frontend is static/SSR only. |
| Database | SQLite on the volume (free) or managed PostgreSQL free tier | Managed Postgres adds cost but removes backup/scale work. |
| Vector store | Chroma on the same persistent volume (free) | No extra service required. |
| LLM | Google AI Studio key | Free tier has rate limits; usage is billed by the provider beyond it. |

A minimal free/low-cost path: one always-on container host with a 1 GB volume running
`docker compose up -d` (backend + frontend), fronted by Caddy or the platform's TLS. Limitations:
single instance, SQLite write serialisation, no managed backups, and the provider's free-tier LLM
quotas.

## 12. Security recommendations for production

1. Terminate TLS at a reverse proxy and keep `SESSION_COOKIE_SECURE=true`.
2. Keep `RATE_LIMIT_ENABLED=true`; for multi-replica deployments add a shared rate limiter or edge
   rate limiting, because the built-in limiter is per process.
3. Restrict `FRONTEND_URL` to your real origin; do not add wildcards.
4. Back up daily and store backups encrypted, off the host.
5. Rotate `GOOGLE_API_KEY`/`OPENAI_API_KEY` if they were ever exposed; the repository contains none.
6. Run the container as the provided non-root user; do not mount the Docker socket.
7. Monitor `/api/v1/system/status` and `/metrics`; alert on error rate, p95 latency and
   `approved_but_unsynced`.
8. Keep `docker-compose.yml` ports bound to `127.0.0.1` and expose only the proxy.
