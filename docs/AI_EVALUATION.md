# AI Evaluation Framework

MNEMORA's memory intelligence is measured, not asserted. `backend/app/evaluation/` runs synthetic
datasets through the **production** services (memory pipeline, hybrid retriever, conflict detector,
knowledge graph extractor, adaptive learner, agent runtime), persists every case, and exposes the
results through the API and the `/evaluation` dashboard.

Nothing on the dashboard is hard-coded: every number is read from `evaluation_runs` and
`evaluation_case_results` rows written by an actual run.

## 1. Design

| Piece | File | Responsibility |
| --- | --- | --- |
| Metrics | `app/evaluation/metrics.py` | Precision@K, Recall@K, MRR, nDCG@K, same-order comparison, latency aggregation |
| Datasets | `app/evaluation/datasets.py` | Six synthetic suites, no real personal data |
| Runners | `app/evaluation/suites.py` | Executes each case against real services and returns expected/observed pairs |
| Orchestration | `app/evaluation/runner.py` | Creates a throw-away user, runs a suite, persists cases and metrics, cleans up |
| Models | `app/models/evaluation.py` | `evaluation_runs`, `evaluation_case_results` |
| API | `app/api/evaluation.py` | Datasets, run, run list, summary, compare, detail |
| CLI | `scripts/run_evaluations.py` | Runs all suites against a temporary database and prints JSON |

Isolation: each case creates its own synthetic user and deletes it afterwards, so evaluation never
touches real memories. Run metadata is stored under the requesting account `user_id`.

LLM-backed extraction cases are **skipped**, with a stated reason, when `GOOGLE_API_KEY` is not
configured. They are never scored from a stub. The suite status becomes `partial` in that case.

## 2. Datasets

| Suite | Cases | Contents |
| --- | --- | --- |
| `memory_extraction` | 19 (15 deterministic + 4 provider) | Personal/technical preferences, education, career goals, projects, changed and contradictory facts, temporary facts, irrelevant chatter, sensitive data that must not be auto-stored, duplicates |
| `retrieval` | 5 queries | Relevant + irrelevant memories with graded relevance, expected ranking |
| `conflict` | 5 | Language change, career-goal update, completed/abandoned project, context-specific preference, unrelated addition |
| `graph` | 7 | Entity extraction/normalisation, duplicate entities, relationship accuracy, multi-hop query, temporal facts |
| `adaptive` | 4 | Explicit preference learning, repeated evidence, one-off events, context-scoped statements |
| `agent` | 4 | Planning/decomposition, tool selection, approval-required action with rejection + resume, prompt-injection document, safe mock/real allowlisted tools |

The datasets are intentionally small and hand-curated. They are regression detectors, not a
benchmark for ranking MNEMORA against other systems; treat absolute scores on 4–7 cases as coarse.

## 3. Metrics

- **Precision@K** = relevant retrieved in top K / K
- **Recall@K** = relevant retrieved in top K / all relevant
- **MRR** = mean of 1/rank of the first relevant item
- **nDCG@K** = DCG@K / IDCG@K with graded relevance (2 = primary, 1 = supporting)
- **Latency** = wall-clock per case, reported as mean and per-case p50 in the benchmark suite
- **Conflict**: detection rate over cases that expect a conflict, false-conflict rate over all
  cases, update accuracy, history preservation, unrelated-memory preservation
- **Graph**: entity precision/recall against expected sets, multi-hop depth and path count
- **Adaptive**: confirmed preferences, over-generalisation count, context-scoped statements ignored
- **Agent**: completed executions, success rate over cases that expect completion, registered tool
  count, tool-policy validity, approval enforcement

## 4. Measured results (24 Nov 2026)

Command:

```bash
cd backend
PYTHONPATH=. .venv/bin/python ../scripts/run_evaluations.py
```

Environment: Linux container, 2 vCPU, Python 3.12.3, temporary SQLite database, no provider keys
(so semantic embeddings are off and retrieval uses the keyword + ranking fallback).
Results are a single run, not an average of runs.

| Suite | Status | Passed | Failed | Skipped | Key metrics |
| --- | --- | --- | --- | --- | --- |
| Memory extraction | partial | 15 | 0 | 4 | deterministic accuracy **1.0000**; provider cases skipped (no `GOOGLE_API_KEY`) |
| Memory retrieval | completed | 5 | 0 | 0 | Precision@K **1.0000**, Recall@K **1.0000**, MRR **1.0000**, nDCG@3 **0.9132**, mean latency **3.95 ms** |
| Memory conflicts | completed | 5 | 0 | 0 | conflict detection **1.0000**, false-conflict rate **0.0000**, update accuracy **1.0000**, history preservation **1.0000**, unrelated preservation **1.0000** |
| Knowledge graph | completed | 7 | 0 | 0 | entity precision **1.0000**, entity recall **1.0000**, multi-hop depth **2**, **5** paths, mean latency **7.85 ms** |
| Adaptive learning | completed | 4 | 0 | 0 | confirmed preferences **1**, over-generalisation **0**, context-scoped statements ignored **1** |
| Agent execution | completed | 4 | 0 | 0 | completed executions **2**, success rate **0.50** (2 of 4 cases expect completion), **11** registered tools, tool policy valid **true** |

Total: 44 cases, 40 passed, 0 failed, 4 skipped (provider-dependent).

### How to read these numbers honestly

- Retrieval scores are perfect because the dataset has 5 queries over small memory sets and the
  keyword fallback is sufficient for those queries. They show the pipeline returns the expected
  ordering; they do **not** establish real-world precision.
- nDCG@3 is 0.9132 rather than 1.0 because one graded relevant item sits below rank 3.
- Extraction accuracy covers deterministic guards (sensitive-content blocking, candidate schema,
  duplicate normalisation) only. LLM extraction quality is unmeasured until a Gemini key is set;
  with a key, those 4 cases run and are scored.
- Agent "success rate 0.50" is the intended denominator: only two of four cases expect a completed
  execution; the other two assert planning-only and approval-rejection behaviour.
- These are single-run results on synthetic data. Re-run after any change to retrieval, extraction,
  ranking or planner logic and compare in the dashboard.

## 5. Using the dashboard

Open `/evaluation`:

1. Pick a suite (or **All suites**) and press **Run evaluation**.
2. Cards show the latest status, pass/fail/skip counts, duration and the suite's metrics.
3. **View cases** lists every case with expected vs observed payloads and latency, so a failure is
   attributable to a concrete input.
4. **Run history** lists persisted runs; **Compare two runs** shows metrics side by side.

The dashboard is backed by:

```
GET  /api/v1/evaluation/datasets
POST /api/v1/evaluation/run            {"suites": ["retrieval"]}  (omit for all)
GET  /api/v1/evaluation/runs?limit=20
GET  /api/v1/evaluation/summary
GET  /api/v1/evaluation/compare?run_ids=a,b
GET  /api/v1/evaluation/runs/{run_id}
```

Runs are scoped to the calling account, so two users never see each other's evaluation history.

## 6. Known gaps

1. Datasets are small (4–19 cases per suite); statistical confidence is low.
2. LongMemEval/LoCAsMo-style public benchmarks are not imported.
3. Provider-backed extraction and answer quality need a Gemini key; without it those cases are
   skipped rather than scored.
4. No automated trend alerting; comparison is manual in the dashboard.
5. Graph relationship accuracy is validated by case assertions rather than a labelled relation
   corpus.

## 7. Regression workflow

```bash
# full test suite (includes evaluation tests)
cd backend && PYTHONPATH=. PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 .venv/bin/python -m pytest -q

# all suites, machine-readable metrics
PYTHONPATH=. .venv/bin/python ../scripts/run_evaluations.py
```

CI runs the evaluation tests; the CLI is available for before/after comparisons when changing
retrieval or memory logic.
