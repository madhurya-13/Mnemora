# Final Test Report — Milestone 10

Report date: 24 November 2026. Every result below was produced by running the command shown in this
repository. Nothing is estimated, and checks that could not be executed are labelled as such.

## 1. Summary

| Check | Command | Result |
| --- | --- | --- |
| Backend test suite | `pytest -q` (all of `tests/`) | **225 passed, 0 failed, 0 skipped**, 53.02 s |
| Security tests | `pytest tests/security -q` | **35 passed** |
| Evaluation tests | `pytest tests/test_evaluation.py -q` | **9 passed** |
| End-to-end workflows | `pytest tests/test_e2e_workflows.py -q` | **10 passed** |
| Monitoring tests | `pytest tests/test_monitoring.py -q` | **7 passed** |
| Evaluation suites (real run) | `scripts/run_evaluations.py` | 44 cases: 40 passed, 0 failed, 4 skipped (provider) |
| Performance benchmark | `scripts/performance_benchmark.py --memories 300 --retrievals 200 --iterations 30` | completed; results in §5 |
| Configuration validator | `scripts/validate_config.py` | exit 0, `configuration valid` |
| Migrations (fresh DB) | `alembic upgrade head` on an empty SQLite file | reached `0007_milestone10_security_evaluation (head)` |
| Frontend lint | `npm run lint` | **0 errors, 0 warnings** |
| Frontend production build | `npm run build` | **success**, 7 routes emitted (6 pages + `/_not-found`) |
| Compose file validation | `docker compose config --quiet` | **passed** (only after supplying an env file, as required) |
| Backup script | `scripts/backup_database.py` on a throw-away DB + Chroma dir | **passed**: integrity `ok`, SHA-256 emitted, DB + archive written |
| Container builds | `docker build ./backend`, `./frontend` | **not executed** — Docker daemon socket not accessible in the development container (`permission denied`) |
| GitHub Actions pipeline | `.github/workflows/ci.yml` | **not executed on GitHub**; workflow file written and locally equivalent steps were run |

Baseline before this milestone: 164 tests passing. Added in this milestone: 61 tests
(35 security + 9 evaluation + 10 end-to-end + 7 monitoring). Total 225.

Environment: Linux container, 2 vCPU, Python 3.12.3, Node 22, SQLite, no provider keys configured.

## 2. Backend test suite

```
$ PYTHONPATH=$(pwd)/backend PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 backend/.venv/bin/python -m pytest -q
........................................................................ [ 32%]
........................................................................ [ 64%]
........................................................................ [ 96%]
.........                                                                [100%]
225 passed in 53.02s
```

Coverage by area (existing suites plus this milestone): health/CORS, guest identity and accounts,
conversations, chat context, memory extraction/approval/CRUD, vector outbox, retrieval, conflict
handling, adaptive learning, knowledge graph, agents/approvals/workflows, voice/multimodal,
evaluation, monitoring, security, end-to-end workflows.

## 3. Security test results (35 tests)

`tests/security/test_access_control.py` (14):

- cross-user memory, conversation, graph entity and agent plan/execution access denied
- invalid session cookie yields a clean identity
- deactivated account rejected
- admin endpoint requires the admin role
- registration hashes passwords and rotates the session
- duplicate registration and password policy enforced
- password change invalidates the old password
- memory export is owner-scoped and complete
- memory purge requires confirmation and removes rows
- expired temporary memory retired and de-indexed
- memory endpoints reject another user's source references

`tests/security/test_api_hardening.py` (21):

- security headers present; request ID echoed/validated
- CORS allows only the configured origin
- oversized request rejected; invalid payload returns a generic error
- unknown route/method leak no internals
- prompt injection neutralised and labelled untrusted
- tool registry policy valid; unregistered and tampered tool names fail closed
- approval cannot be bypassed or replayed; agent documents cannot escalate permissions
- upload path traversal and image filename sanitisation; project-tool path traversal rejected
- rate limit returns 429 with `Retry-After`
- log masking removes credentials
- status endpoints expose no secrets; `/metrics` excludes user content
- repository contains no hardcoded credentials; `.gitignore` excludes env and databases
- health/readiness endpoints are safe

All 35 passed. This is evidence that the tested controls behave as described; it is not a proof that
the system is free of vulnerabilities.

## 4. AI memory evaluation results

Command: `PYTHONPATH=. .venv/bin/python ../scripts/run_evaluations.py` (temporary database, no
provider keys → keyword retrieval path).

| Suite | Status | Passed | Failed | Skipped | Metrics |
| --- | --- | --- | --- | --- | --- |
| Memory extraction | partial | 15 | 0 | 4 | deterministic accuracy 1.0000; provider cases skipped (no `GOOGLE_API_KEY`) |
| Memory retrieval | completed | 5 | 0 | 0 | Precision@K 1.0000, Recall@K 1.0000, MRR 1.0000, nDCG@3 0.9132, mean latency 3.95 ms |
| Memory conflicts | completed | 5 | 0 | 0 | detection 1.0000, false-conflict 0.0000, update accuracy 1.0000, history 1.0000, unrelated preservation 1.0000 |
| Knowledge graph | completed | 7 | 0 | 0 | entity precision 1.0000, recall 1.0000, multi-hop depth 2, 5 paths, mean latency 7.85 ms |
| Adaptive learning | completed | 4 | 0 | 0 | 1 preference confirmed, 0 over-generalisation, 1 context-scoped statement ignored |
| Agent execution | completed | 4 | 0 | 0 | 2 completed executions, success rate 0.50 (2 of 4 expect completion), 11 tools, policy valid |

Totals: 44 cases, 40 passed, 0 failed, 4 skipped.

Interpretation limits: datasets are small (4–19 cases), retrieval queries are simple enough for the
keyword fallback, and LLM extraction quality is unmeasured without a key. See `AI_EVALUATION.md`.

Two real defects were found and fixed during this milestone by these evaluations:

1. Graph entity extraction truncated institution names at lowercase connectors
   ("Technical University of Munich" → "Technical University"). Fixed in
   `app/knowledge_graph/entity_extractor.py`; graph entity precision/recall rose from 0.9167 to
   1.0000 on the suite.
2. The conflict suite seeded an "unrelated" memory with the same text as the candidate, producing a
   false duplicate. Fixed in the dataset; the metric now separates detection rate from
   false-conflict rate. The agent rejection case now follows the documented decision → resume flow.

## 5. Performance benchmark

Command: `PYTHONPATH=backend backend/.venv/bin/python scripts/performance_benchmark.py --memories 300 --retrievals 200 --iterations 30`

| Scenario | p50 (ms) | p95 (ms) | mean (ms) |
| --- | --- | --- | --- |
| retrieval usage query, uncached | 7.666 | 13.146 | 8.853 |
| retrieval usage query, cached | 7.343 | 11.515 | 8.060 |
| memory list (50) | 1.422 | 1.518 | 1.479 |
| memory stats | 2.019 | 3.455 | 21.850 |
| HTTP health | 1.224 | 8.623 | 5.557 |
| HTTP system status | 5.324 | 21.392 | 8.463 |
| HTTP memory list | 3.404 | 6.297 | 4.001 |
| HTTP memory search | 5.877 | 9.749 | 6.997 |
| HTTP evaluation datasets | 3.277 | 4.633 | 3.445 |
| agent planning | 10.923 | 20.308 | 13.825 |

Optimisation measured: retrieval usage-count cache, mean 8.853 → 8.060 ms (−9.0%) in this run;
an earlier run on the same machine measured 10.027 → 8.295 ms (−17.3%). The direction is consistent;
the magnitude varies with container CPU time. See `PERFORMANCE.md`.

## 6. Frontend verification

- `npm ci` → success.
- `npm run lint` → no errors or warnings (ESLint 9 + Next config).
- `npm run build` → success; routes: `/`, `/agents`, `/evaluation`, `/graph`, `/memory`,
  `/monitoring`, `/_not-found`.
- TypeScript type checking runs as part of `next build` and passed.
- **Not verified:** click-through of the new pages, browser rendering, and live API calls from the
  browser. No browser automation was run in this environment. The user checklist in
  `VERIFICATION_GUIDE.md` covers these.

## 7. Deployment validation

| Item | Result |
| --- | --- |
| `backend/Dockerfile`, `frontend/Dockerfile`, `docker-compose.yml`, `.dockerignore` files | written |
| Compose services/ports/volumes/healthchecks | `docker compose config --quiet` passed; backend and frontend bound to `127.0.0.1`, named volume `mnemora_data` |
| Backup / restore tooling | backup script smoke-tested with integrity check; restore procedure documented but not exercised against real data |
| Backend image build | **not executed** (daemon permission denied) |
| Frontend image build | **not executed** (daemon permission denied) |
| Migration on fresh SQLite | **passed**, head = 0007 |
| Config validation | **passed** (`configuration valid`, warnings only for missing provider keys) |
| Health/readiness/status endpoints | **passed** in tests (`test_health_and_readiness_endpoints_are_safe`, monitoring suite) |
| Restart persistence | covered by SQLite file persistence and documented volume; not exercised in Docker here |

## 8. Remaining issues and limitations

1. Docker images were not built in this environment; build them on a machine with a Docker daemon.
2. The GitHub Actions workflow has not run on GitHub. Locally equivalent commands all pass.
3. No frontend unit/E2E test runner is configured (Next lint + build only).
4. Provider-backed extraction/chat evaluation is skipped without `GOOGLE_API_KEY`.
5. Rate limiting is per process (not shared across workers/replicas).
6. No MFA, email verification or password-reset email flow.
7. Vector deletion is best-effort; consistency endpoint + reconcile is the repair path.
8. SQLite serialises writes; multi-replica deployments need PostgreSQL (documented, not migrated).
9. Prompt-injection defences are layered but not a formal guarantee.
10. Evaluation datasets are small synthetic regression sets, not a public benchmark.

## 9. Reproduce everything

```bash
# backend
cd backend
PYTHONPATH=. PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 .venv/bin/python -m pytest -q

# evaluation metrics
PYTHONPATH=. .venv/bin/python ../scripts/run_evaluations.py

# benchmark
cd ..
PYTHONPATH=backend backend/.venv/bin/python scripts/performance_benchmark.py \
  --memories 300 --retrievals 200 --iterations 30

# configuration
PYTHONPATH=backend backend/.venv/bin/python scripts/validate_config.py

# migrations (fresh database)
cd backend && DATABASE_URL=sqlite:////tmp/check.db PYTHONPATH=. .venv/bin/python -m alembic upgrade head

# frontend
cd ../frontend && npm ci && npm run lint && npm run build
```

## 10. Re-verification after workspace restore (26 November 2026)

A later session restored the workspace from a checkpoint. Checkpoints deliberately exclude
rebuildable artifacts, so `backend/.venv` and `frontend/node_modules` were absent. Both were
rebuilt from the committed dependency manifests and the whole verification set was run again:

```
$ backend/.venv/bin/pip install -r backend/requirements.txt          # exit 0
$ cd frontend && npm ci                                               # exit 0
$ PYTHONPATH=$(pwd)/backend PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 backend/.venv/bin/python -m pytest -q
225 passed in 109.48s
$ cd frontend && npm run lint                                         # exit 0, no output
$ cd frontend && npm run build                                        # exit 0, 7 routes
$ PYTHONPATH=backend backend/.venv/bin/python scripts/validate_config.py   # exit 0
$ PYTHONPATH=backend backend/.venv/bin/python scripts/run_evaluations.py   # exit 0
$ cd backend && DATABASE_URL=sqlite:////tmp/mig.db PYTHONPATH=. .venv/bin/python -m alembic upgrade head
# reached 0007_milestone10_security_evaluation (head), exit 0
```

Results were identical in kind to §1–§3: 225 backend tests passed with no failures or skips;
lint and build clean; configuration valid; evaluations 40 passed / 0 failed / 4 skipped out of
44 cases (extraction 15 of 19 with 4 provider-skipped, retrieval 5/5, conflict 5/5, graph 7/7,
adaptive 4/4, agent 4/4); fresh-database migration reached revision 0007. The headline metrics were
identical to §4 (Precision@K, Recall@K and MRR 1.0000, nDCG@3 0.9132, conflict detection 1.0000 with
0 false conflicts, graph entity precision/recall 1.0000, extraction accuracy 1.0000); only the
reported latencies were higher (retrieval 6.77 ms, graph 20.09 ms), consistent with CPU contention.

This run resolved newer versions inside the declared ranges (FastAPI 0.165.0, SQLAlchemy 2.1.9,
pytest 9.2.0, Chroma 1.5.9, Next 16 route build), so the ranges in `requirements.txt` and
`package-lock.json` still produce a passing tree.

Performance in this run: the bounded usage-count cache measured 19.416 → 14.244 ms mean latency,
i.e. 26.6 % lower retrieval-usage query time (the script prints an improvement as a positive
percentage). Absolute latencies differ from §5 because the restored container had different CPU
contention and cold caches; the direction of the effect is unchanged, and no performance claim
here rests on a single run.

Not repeated in the restored environment: `docker compose config --quiet` and the container image
builds. This VM image has no Docker CLI installed, so those checks remain exactly as recorded in
§1 and §7 (compose validation passed earlier; image builds were never executed). No source files
were modified during re-verification; the working tree still holds the same 62 changed or new
paths, uncommitted.
