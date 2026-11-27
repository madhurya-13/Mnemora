"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import Link from "next/link";
import {
  Activity,
  AlertTriangle,
  ArrowLeft,
  BarChart3,
  CheckCircle2,
  Clock3,
  FlaskConical,
  Play,
  RefreshCw,
  SkipForward,
  XCircle,
} from "lucide-react";
import { ApiError } from "@/lib/api";
import {
  compareEvaluationRuns,
  getEvaluationDatasets,
  getEvaluationRun,
  getEvaluationRuns,
  getEvaluationSummary,
  runEvaluation,
  type EvaluationDataset,
  type EvaluationRun,
  type EvaluationSuite,
  type EvaluationSummary,
} from "@/lib/evaluation";

const SUITE_LABELS: Record<EvaluationSuite, string> = {
  memory_extraction: "Memory extraction",
  retrieval: "Memory retrieval",
  conflict: "Memory conflicts",
  graph: "Knowledge graph",
  adaptive: "Adaptive learning",
  agent: "Agent execution",
};

function errorMessage(error: unknown): string {
  if (error instanceof ApiError) return error.message;
  return error instanceof Error ? error.message : "Could not reach the evaluation service.";
}

function metricValue(value: unknown): string {
  if (typeof value === "number") {
    return Number.isInteger(value) ? String(value) : value.toFixed(4);
  }
  if (Array.isArray(value)) return value.join("; ");
  if (value === null || value === undefined) return "—";
  return String(value);
}

function statusTone(status: string): string {
  if (status === "healthy" || status === "completed" || status === "passed") return "text-emerald-200 bg-emerald-300/10";
  if (status === "partial" || status === "degraded" || status === "skipped") return "text-amber-200 bg-amber-300/10";
  if (status === "unhealthy" || status === "failed") return "text-rose-200 bg-rose-300/10";
  return "text-slate-300 bg-white/[0.05]";
}

export default function EvaluationDashboard() {
  const [datasets, setDatasets] = useState<EvaluationDataset[]>([]);
  const [summary, setSummary] = useState<EvaluationSummary | null>(null);
  const [runs, setRuns] = useState<EvaluationRun[]>([]);
  const [loading, setLoading] = useState(true);
  const [running, setRunning] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [selectedSuite, setSelectedSuite] = useState<EvaluationSuite | "all">("all");
  const [openRun, setOpenRun] = useState<EvaluationRun | null>(null);
  const [compareA, setCompareA] = useState<string>("");
  const [compareB, setCompareB] = useState<string>("");
  const [comparison, setComparison] = useState<EvaluationRun[] | null>(null);

  const refresh = useCallback(async () => {
    try {
      const [datasetList, summaryPayload, runPage] = await Promise.all([
        getEvaluationDatasets(),
        getEvaluationSummary(),
        getEvaluationRuns(20),
      ]);
      setDatasets(datasetList);
      setSummary(summaryPayload);
      setRuns(runPage.items);
      setError(null);
    } catch (caught) {
      setError(errorMessage(caught));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    const timer = window.setTimeout(() => void refresh(), 0);
    return () => window.clearTimeout(timer);
  }, [refresh]);

  async function handleRun() {
    setRunning(true);
    setError(null);
    setNotice(null);
    try {
      const created = await runEvaluation(selectedSuite === "all" ? undefined : [selectedSuite]);
      const passed = created.reduce((sum, run) => sum + run.cases_passed, 0);
      const failed = created.reduce((sum, run) => sum + run.cases_failed, 0);
      const skipped = created.reduce((sum, run) => sum + run.cases_skipped, 0);
      setNotice(`Ran ${created.length} suite(s): ${passed} passed, ${failed} failed, ${skipped} skipped.`);
      await refresh();
    } catch (caught) {
      setError(errorMessage(caught));
    } finally {
      setRunning(false);
    }
  }

  async function openDetails(runId: string) {
    try {
      setOpenRun(await getEvaluationRun(runId));
    } catch (caught) {
      setError(errorMessage(caught));
    }
  }

  async function handleCompare() {
    if (!compareA || !compareB) {
      setError("Choose two runs to compare.");
      return;
    }
    try {
      const result = await compareEvaluationRuns([compareA, compareB]);
      setComparison(result.runs);
      setError(null);
    } catch (caught) {
      setError(errorMessage(caught));
    }
  }

  const latestBySuite = summary?.latest ?? {};
  const completedRuns = useMemo(() => runs.filter((run) => run.status !== "running"), [runs]);

  return (
    <div className="min-h-screen bg-[#080a12] text-slate-100">
      <div className="mx-auto w-full max-w-[1400px] px-4 pb-16 pt-5 sm:px-6">
        <header className="flex flex-wrap items-start justify-between gap-3">
          <div className="flex items-start gap-3">
            <Link href="/" className="mt-0.5 grid h-9 w-9 place-items-center rounded-xl border border-white/[0.08] text-slate-400 transition hover:border-violet-300/25 hover:text-violet-200" aria-label="Back to chat">
              <ArrowLeft size={16} />
            </Link>
            <div>
              <p className="text-[10px] uppercase tracking-[0.22em] text-violet-300/70">Milestone 10</p>
              <h1 className="mt-1 flex items-center gap-2 text-xl font-semibold"><FlaskConical size={19} className="text-violet-200" /> AI evaluation</h1>
              <p className="mt-1 max-w-2xl text-xs leading-5 text-slate-500">
                Every metric below comes from a persisted evaluation run against the production memory, graph, adaptive and agent components. Synthetic datasets only.
              </p>
            </div>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <select value={selectedSuite} onChange={(event) => setSelectedSuite(event.target.value as EvaluationSuite | "all")} aria-label="Evaluation suite" className="rounded-xl border border-white/[0.08] bg-[#0c0e17] px-3 py-2 text-xs text-slate-300">
              <option value="all">All suites</option>
              {datasets.map((dataset) => (
                <option key={dataset.suite} value={dataset.suite}>{SUITE_LABELS[dataset.suite]} ({dataset.cases})</option>
              ))}
            </select>
            <button onClick={() => void handleRun()} disabled={running} className="flex items-center gap-2 rounded-xl border border-violet-300/20 bg-violet-500/15 px-3 py-2 text-xs font-medium text-violet-100 transition hover:bg-violet-500/25 disabled:opacity-50">
              {running ? <RefreshCw size={14} className="animate-spin" /> : <Play size={14} />} {running ? "Running…" : "Run evaluation"}
            </button>
            <button onClick={() => void refresh()} className="flex items-center gap-2 rounded-xl border border-white/[0.08] px-3 py-2 text-xs text-slate-400 hover:text-slate-200" aria-label="Refresh evaluation data">
              <RefreshCw size={14} /> Refresh
            </button>
          </div>
        </header>

        {error ? (
          <div className="mt-5 flex items-start gap-2 rounded-xl border border-rose-300/20 bg-rose-500/10 px-4 py-3 text-xs text-rose-100"><AlertTriangle size={15} className="mt-0.5" /><span>{error}</span></div>
        ) : null}
        {notice ? (
          <div className="mt-5 flex items-start gap-2 rounded-xl border border-emerald-300/20 bg-emerald-500/10 px-4 py-3 text-xs text-emerald-100"><CheckCircle2 size={15} className="mt-0.5" /><span>{notice}</span></div>
        ) : null}

        {loading ? (
          <div className="mt-8 grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
            {[0, 1, 2, 3, 4, 5].map((index) => <div key={index} className="h-32 animate-pulse rounded-2xl bg-white/[0.04]" />)}
          </div>
        ) : (
          <>
            <section className="mt-7">
              <div className="flex items-center gap-2"><BarChart3 size={15} className="text-violet-200" /><h2 className="text-sm font-medium">Latest results by suite</h2><span className="ml-auto text-[10px] text-slate-500">{summary?.total_runs ?? 0} run(s) recorded</span></div>
              <div className="mt-3 grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
                {(summary?.suites ?? []).map((suite) => {
                  const latest = latestBySuite[suite];
                  const dataset = datasets.find((item) => item.suite === suite);
                  return (
                    <div key={suite} className="rounded-2xl border border-white/[0.07] bg-white/[0.025] p-4">
                      <div className="flex items-center justify-between gap-2">
                        <h3 className="text-xs font-medium text-slate-200">{SUITE_LABELS[suite]}</h3>
                        {latest ? <span className={`rounded-full px-2 py-1 text-[10px] ${statusTone(latest.status)}`}>{latest.status}</span> : <span className="text-[10px] text-slate-600">never run</span>}
                      </div>
                      {latest ? (
                        <>
                          <div className="mt-3 flex items-baseline gap-3 text-[11px] text-slate-400">
                            <span className="text-emerald-200">{latest.cases_passed} passed</span>
                            <span className="text-rose-200">{latest.cases_failed} failed</span>
                            <span className="text-amber-200">{latest.cases_skipped} skipped</span>
                          </div>
                          <div className="mt-2 flex items-center gap-2 text-[10px] text-slate-500"><Clock3 size={12} /> {latest.duration_ms.toFixed(0)} ms</div>
                          <dl className="mt-3 space-y-1 border-t border-white/[0.06] pt-3">
                            {Object.entries(latest.metrics).filter(([key]) => key !== "notes").slice(0, 5).map(([key, value]) => (
                              <div key={key} className="flex items-center justify-between gap-2 text-[10px]"><dt className="text-slate-500">{key.replace(/_/g, " ")}</dt><dd className="text-slate-300">{metricValue(value)}</dd></div>
                            ))}
                          </dl>
                          <button onClick={() => void openDetails(latest.run_id)} className="mt-3 w-full rounded-lg border border-white/[0.07] py-1.5 text-[10px] text-slate-400 hover:text-slate-200">View cases</button>
                        </>
                      ) : (
                        <p className="mt-3 text-[11px] leading-5 text-slate-600">{dataset?.description ?? "No results yet."}</p>
                      )}
                    </div>
                  );
                })}
              </div>
            </section>

            {openRun ? (
              <section className="mt-8 rounded-2xl border border-white/[0.07] bg-white/[0.02] p-4">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex items-center gap-2"><Activity size={15} className="text-violet-200" /><h2 className="text-sm font-medium">{SUITE_LABELS[openRun.suite]} · {openRun.status}</h2></div>
                  <button onClick={() => setOpenRun(null)} className="text-[10px] text-slate-500 hover:text-slate-300">Close</button>
                </div>
                <div className="mt-3 overflow-x-auto">
                  <table className="w-full min-w-[720px] text-left text-[11px]">
                    <thead className="text-[10px] uppercase tracking-[0.12em] text-slate-600">
                      <tr><th className="pb-2">Case</th><th className="pb-2">Status</th><th className="pb-2">Latency</th><th className="pb-2">Expected</th><th className="pb-2">Observed</th></tr>
                    </thead>
                    <tbody className="divide-y divide-white/[0.05]">
                      {openRun.cases.map((item) => (
                        <tr key={item.case_id} className="align-top">
                          <td className="py-2 text-slate-300">{item.name}{item.detail ? <p className="mt-1 text-[10px] text-amber-200/80">{item.detail}</p> : null}</td>
                          <td className="py-2"><span className={`rounded-full px-2 py-0.5 text-[10px] ${statusTone(item.status)}`}>{item.status}</span></td>
                          <td className="py-2 text-slate-500">{item.latency_ms.toFixed(2)} ms</td>
                          <td className="max-w-[240px] break-words py-2 text-slate-500">{JSON.stringify(item.expected)}</td>
                          <td className="max-w-[280px] break-words py-2 text-slate-400">{JSON.stringify(item.observed)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </section>
            ) : null}

            <section className="mt-8 grid gap-4 lg:grid-cols-[1.4fr_1fr]">
              <div className="rounded-2xl border border-white/[0.07] bg-white/[0.02] p-4">
                <div className="flex items-center gap-2"><FlaskConical size={15} className="text-violet-200" /><h2 className="text-sm font-medium">Run history</h2></div>
                {completedRuns.length === 0 ? (
                  <div className="mt-6 rounded-xl border border-dashed border-white/[0.08] px-4 py-8 text-center text-[11px] text-slate-600">No evaluation runs yet. Choose a suite and select Run evaluation.</div>
                ) : (
                  <div className="mt-3 max-h-[360px] space-y-2 overflow-y-auto pr-1">
                    {completedRuns.map((run) => (
                      <div key={run.run_id} className="flex flex-wrap items-center gap-3 rounded-xl border border-white/[0.05] px-3 py-2 text-[11px]">
                        <span className="w-36 text-slate-300">{SUITE_LABELS[run.suite]}</span>
                        <span className={`rounded-full px-2 py-0.5 text-[10px] ${statusTone(run.status)}`}>{run.status}</span>
                        <span className="flex items-center gap-1 text-emerald-200"><CheckCircle2 size={11} />{run.cases_passed}</span>
                        <span className="flex items-center gap-1 text-rose-200"><XCircle size={11} />{run.cases_failed}</span>
                        <span className="flex items-center gap-1 text-amber-200"><SkipForward size={11} />{run.cases_skipped}</span>
                        <span className="text-slate-600">{run.created_at ? new Date(run.created_at).toLocaleString() : ""}</span>
                        <button onClick={() => void openDetails(run.run_id)} className="ml-auto text-[10px] text-violet-300/70 hover:text-violet-200">details</button>
                      </div>
                    ))}
                  </div>
                )}
              </div>

              <div className="rounded-2xl border border-white/[0.07] bg-white/[0.02] p-4">
                <div className="flex items-center gap-2"><BarChart3 size={15} className="text-blue-200" /><h2 className="text-sm font-medium">Compare two runs</h2></div>
                <div className="mt-3 space-y-2">
                  <select value={compareA} onChange={(event) => setCompareA(event.target.value)} aria-label="First run" className="w-full rounded-xl border border-white/[0.08] bg-[#0c0e17] px-3 py-2 text-[11px] text-slate-300">
                    <option value="">First run…</option>
                    {completedRuns.map((run) => <option key={run.run_id} value={run.run_id}>{SUITE_LABELS[run.suite]} · {run.created_at ? new Date(run.created_at).toLocaleTimeString() : run.run_id.slice(0, 8)}</option>)}
                  </select>
                  <select value={compareB} onChange={(event) => setCompareB(event.target.value)} aria-label="Second run" className="w-full rounded-xl border border-white/[0.08] bg-[#0c0e17] px-3 py-2 text-[11px] text-slate-300">
                    <option value="">Second run…</option>
                    {completedRuns.map((run) => <option key={run.run_id} value={run.run_id}>{SUITE_LABELS[run.suite]} · {run.created_at ? new Date(run.created_at).toLocaleTimeString() : run.run_id.slice(0, 8)}</option>)}
                  </select>
                  <button onClick={() => void handleCompare()} className="w-full rounded-xl border border-blue-300/20 bg-blue-400/10 py-2 text-[11px] text-blue-100 hover:bg-blue-400/20">Compare</button>
                </div>
                {comparison ? (
                  <div className="mt-4 space-y-3">
                    {comparison.map((run) => (
                      <div key={run.run_id} className="rounded-xl border border-white/[0.06] p-3 text-[10px]">
                        <p className="text-slate-300">{SUITE_LABELS[run.suite]} · {run.status}</p>
                        <p className="mt-1 text-slate-500">{run.cases_passed} passed · {run.cases_failed} failed · {run.duration_ms.toFixed(0)} ms</p>
                        <dl className="mt-2 space-y-0.5">
                          {Object.entries(run.metrics).filter(([key]) => key !== "notes").slice(0, 4).map(([key, value]) => (
                            <div key={key} className="flex justify-between gap-2"><dt className="text-slate-600">{key.replace(/_/g, " ")}</dt><dd className="text-slate-400">{metricValue(value)}</dd></div>
                          ))}
                        </dl>
                      </div>
                    ))}
                  </div>
                ) : <p className="mt-3 text-[10px] leading-4 text-slate-600">Select two completed runs to see their metrics side by side.</p>}
              </div>
            </section>
          </>
        )}
      </div>
    </div>
  );
}
