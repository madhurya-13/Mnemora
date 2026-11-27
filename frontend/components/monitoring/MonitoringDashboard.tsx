"use client";

import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import {
  Activity,
  AlertTriangle,
  ArrowLeft,
  Bot,
  CheckCircle2,
  Database,
  Gauge,
  HardDrive,
  RefreshCw,
  ServerCog,
  ShieldCheck,
  Sparkles,
  Wrench,
} from "lucide-react";
import { ApiError } from "@/lib/api";
import {
  getIndexConsistency,
  getSystemStatus,
  reconcileIndex,
  type IndexConsistency,
  type ReconcileResult,
  type SystemStatus,
} from "@/lib/monitoring";

function errorMessage(error: unknown): string {
  if (error instanceof ApiError) return error.message;
  return error instanceof Error ? error.message : "Could not reach the monitoring service.";
}

function tone(status: string): string {
  if (status === "healthy" || status === "ok" || status === "configured" || status === "consistent") return "text-emerald-200 bg-emerald-300/10 border-emerald-300/20";
  if (status === "degraded" || status === "partial") return "text-amber-200 bg-amber-300/10 border-amber-300/20";
  if (status === "unhealthy" || status === "unavailable" || status === "inconsistent") return "text-rose-200 bg-rose-300/10 border-rose-300/20";
  return "text-slate-300 bg-white/[0.05] border-white/10";
}

function CheckCard({ title, icon: Icon, status, children }: { title: string; icon: typeof Database; status: string; children?: React.ReactNode }) {
  return (
    <div className="rounded-2xl border border-white/[0.07] bg-white/[0.025] p-4">
      <div className="flex items-center gap-2"><Icon size={15} className="text-slate-400" /><h3 className="text-xs font-medium text-slate-200">{title}</h3><span className={`ml-auto rounded-full border px-2 py-0.5 text-[10px] ${tone(status)}`}>{status}</span></div>
      {children ? <div className="mt-3 space-y-1 text-[11px] text-slate-400">{children}</div> : null}
    </div>
  );
}

function Row({ label, value }: { label: string; value: string | number | undefined }) {
  return <div className="flex items-center justify-between gap-2"><span className="text-slate-500">{label}</span><span className="text-slate-300">{value ?? "—"}</span></div>;
}

export default function MonitoringDashboard() {
  const [status, setStatus] = useState<SystemStatus | null>(null);
  const [consistency, setConsistency] = useState<IndexConsistency | null>(null);
  const [reconcileResult, setReconcileResult] = useState<ReconcileResult | null>(null);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const refresh = useCallback(async () => {
    try {
      const [statusPayload, consistencyPayload] = await Promise.all([
        getSystemStatus(),
        getIndexConsistency().catch(() => null),
      ]);
      setStatus(statusPayload);
      setConsistency(consistencyPayload);
      setError(null);
    } catch (caught) {
      setError(errorMessage(caught));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    const timer = window.setTimeout(() => void refresh(), 0);
    const interval = window.setInterval(() => void refresh(), 15000);
    return () => {
      window.clearTimeout(timer);
      window.clearInterval(interval);
    };
  }, [refresh]);

  async function handleReconcile() {
    setBusy(true);
    setError(null);
    try {
      const result = await reconcileIndex();
      setReconcileResult(result);
      await refresh();
    } catch (caught) {
      setError(errorMessage(caught));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="min-h-screen bg-[#080a12] text-slate-100">
      <div className="mx-auto w-full max-w-[1400px] px-4 pb-16 pt-5 sm:px-6">
        <header className="flex flex-wrap items-start justify-between gap-3">
          <div className="flex items-start gap-3">
            <Link href="/" className="mt-0.5 grid h-9 w-9 place-items-center rounded-xl border border-white/[0.08] text-slate-400 transition hover:border-violet-300/25 hover:text-violet-200" aria-label="Back to chat">
              <ArrowLeft size={16} />
            </Link>
            <div>
              <p className="text-[10px] uppercase tracking-[0.22em] text-blue-300/70">Operations</p>
              <h1 className="mt-1 flex items-center gap-2 text-xl font-semibold"><Gauge size={19} className="text-blue-200" /> System monitoring</h1>
              <p className="mt-1 max-w-2xl text-xs leading-5 text-slate-500">Live health, dependency status, request metrics and index consistency. Values refresh every 15 seconds; nothing is mocked.</p>
            </div>
          </div>
          <button onClick={() => void refresh()} className="flex items-center gap-2 rounded-xl border border-white/[0.08] px-3 py-2 text-xs text-slate-400 hover:text-slate-200" aria-label="Refresh monitoring data">
            <RefreshCw size={14} /> Refresh
          </button>
        </header>

        {error ? <div className="mt-5 flex items-start gap-2 rounded-xl border border-rose-300/20 bg-rose-500/10 px-4 py-3 text-xs text-rose-100"><AlertTriangle size={15} className="mt-0.5" /><span>{error}</span></div> : null}

        {loading ? (
          <div className="mt-8 grid gap-3 sm:grid-cols-2 lg:grid-cols-4">{[0, 1, 2, 3].map((index) => <div key={index} className="h-28 animate-pulse rounded-2xl bg-white/[0.04]" />)}</div>
        ) : status ? (
          <>
            <section className="mt-6 grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
              <div className="rounded-2xl border border-white/[0.07] bg-white/[0.03] p-4">
                <p className="text-[10px] uppercase tracking-[0.16em] text-slate-500">Overall</p>
                <p className={`mt-2 inline-flex rounded-full border px-2 py-0.5 text-[11px] ${tone(status.status)}`}>{status.status}</p>
                <p className="mt-2 text-[10px] text-slate-500">{status.application} {status.version} · {status.environment}</p>
                <p className="mt-1 text-[10px] text-slate-600">Uptime {Math.round(status.uptime_seconds)}s</p>
              </div>
              <div className="rounded-2xl border border-white/[0.07] bg-white/[0.03] p-4">
                <p className="text-[10px] uppercase tracking-[0.16em] text-slate-500">Requests</p>
                <p className="mt-2 text-2xl font-semibold">{status.http.requests_total}</p>
                <p className="mt-1 text-[10px] text-slate-500">error rate {(status.http.error_rate * 100).toFixed(2)}% · {status.http.server_errors_total} server errors</p>
              </div>
              <div className="rounded-2xl border border-white/[0.07] bg-white/[0.03] p-4">
                <p className="text-[10px] uppercase tracking-[0.16em] text-slate-500">Latency</p>
                <p className="mt-2 text-2xl font-semibold">{status.http.latency_p95_ms.toFixed(1)}<span className="ml-1 text-xs text-slate-500">ms p95</span></p>
                <p className="mt-1 text-[10px] text-slate-500">average {status.http.latency_avg_ms.toFixed(1)} ms</p>
              </div>
              <div className="rounded-2xl border border-white/[0.07] bg-white/[0.03] p-4">
                <p className="text-[10px] uppercase tracking-[0.16em] text-slate-500">Memories</p>
                <p className="mt-2 text-2xl font-semibold">{status.memory.total ?? 0}</p>
                <p className="mt-1 text-[10px] text-slate-500">{status.memory.approved ?? 0} approved · {status.memory.pending_review ?? 0} pending · {status.memory.approved_but_unsynced ?? 0} unsynced</p>
              </div>
            </section>

            <section className="mt-6 grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
              <CheckCard title="Database" icon={Database} status={status.checks.database.status}>
                <Row label="Backend" value={status.checks.database.backend} />
                <Row label="Latency" value={status.checks.database.latency_ms !== undefined ? `${status.checks.database.latency_ms} ms` : undefined} />
              </CheckCard>
              <CheckCard title="Vector index" icon={HardDrive} status={status.checks.vector_store.status}>
                <Row label="Backend" value={status.checks.vector_store.backend} />
                <Row label="Vectors" value={status.checks.vector_store.vectors} />
              </CheckCard>
              <CheckCard title="LLM provider" icon={Sparkles} status={status.checks.llm.status}>
                <Row label="Provider" value={status.checks.llm.provider} />
                <Row label="Embeddings" value={status.checks.llm.embeddings_configured ? "configured" : "keyword fallback"} />
              </CheckCard>
              <CheckCard title="Background work" icon={ServerCog} status={status.checks.background_workers.status}>
                <Row label="Pending extractions" value={status.checks.background_workers.pending_extractions} />
                <Row label="Failed extractions" value={status.checks.background_workers.failed_extractions} />
                <Row label="Pending graph syncs" value={status.checks.background_workers.pending_graph_syncs} />
                <Row label="Pending vector ops" value={status.checks.background_workers.pending_vector_operations} />
              </CheckCard>
            </section>

            <section className="mt-6 grid gap-4 lg:grid-cols-2">
              <div className="rounded-2xl border border-white/[0.07] bg-white/[0.02] p-4">
                <div className="flex items-center gap-2"><Bot size={15} className="text-emerald-200" /><h2 className="text-sm font-medium">Agent execution status</h2></div>
                <div className="mt-3 space-y-1 text-[11px]">
                  <Row label="Active executions" value={status.checks.background_workers.active_agent_executions} />
                  <Row label="Failed executions" value={status.checks.background_workers.failed_agent_executions} />
                  <Row label="Failed graph syncs" value={status.checks.background_workers.failed_graph_syncs} />
                  <Row label="Expired temporary memories" value={status.memory.expired_temporary} />
                </div>
                <p className="mt-3 text-[10px] leading-4 text-slate-600">A degraded status means failed background jobs or an unavailable dependency; the message is derived from persisted rows, not a synthetic probe.</p>
              </div>

              <div className="rounded-2xl border border-white/[0.07] bg-white/[0.02] p-4">
                <div className="flex items-center gap-2"><ShieldCheck size={15} className="text-blue-200" /><h2 className="text-sm font-medium">Memory index consistency</h2><span className={`ml-auto rounded-full border px-2 py-0.5 text-[10px] ${tone(consistency?.status ?? "unknown")}`}>{consistency?.status ?? "unknown"}</span></div>
                {consistency ? (
                  <div className="mt-3 space-y-1 text-[11px]">
                    <Row label="Approved memories" value={consistency.relational_approved} />
                    <Row label="Vectors stored" value={consistency.vectors_stored} />
                    <Row label="Missing vectors" value={consistency.missing_vectors?.length ?? 0} />
                    <Row label="Orphaned vectors" value={consistency.orphaned_vectors?.length ?? 0} />
                    <Row label="Stale documents" value={consistency.stale_vectors?.length ?? 0} />
                    <Row label="Pending sync" value={consistency.pending_sync?.length ?? 0} />
                    {consistency.message ? <p className="pt-1 text-[10px] text-amber-200/80">{consistency.message}</p> : null}
                  </div>
                ) : <p className="mt-3 text-[11px] text-slate-600">Index inspection is unavailable right now; relational memory is unaffected.</p>}
                <button onClick={() => void handleReconcile()} disabled={busy} className="mt-3 flex w-full items-center justify-center gap-2 rounded-xl border border-blue-300/20 bg-blue-400/10 py-2 text-[11px] text-blue-100 hover:bg-blue-400/20 disabled:opacity-50">
                  {busy ? <RefreshCw size={13} className="animate-spin" /> : <Wrench size={13} />} {busy ? "Reconciling…" : "Repair this owner's index"}
                </button>
                {reconcileResult ? (
                  <div className="mt-3 flex items-start gap-2 rounded-lg border border-emerald-300/15 bg-emerald-400/[0.06] px-2 py-2 text-[10px] text-emerald-100">
                    <CheckCircle2 size={12} className="mt-0.5" />
                    <span>Removed {reconcileResult.orphaned_vectors_removed} orphan(s), queued {reconcileResult.upserts_enqueued} upsert(s), processed {reconcileResult.outbox_operations_processed} outbox operation(s).</span>
                  </div>
                ) : null}
              </div>
            </section>

            <section className="mt-6 rounded-2xl border border-white/[0.07] bg-white/[0.02] p-4">
              <div className="flex items-center gap-2"><Activity size={15} className="text-violet-200" /><h2 className="text-sm font-medium">Request counters</h2></div>
              {Object.keys(status.http.counters).length === 0 ? (
                <p className="mt-3 text-[11px] text-slate-600">No requests recorded yet.</p>
              ) : (
                <div className="mt-3 grid gap-1 text-[10px] sm:grid-cols-2 lg:grid-cols-3">
                  {Object.entries(status.http.counters).slice(0, 18).map(([key, value]) => (
                    <div key={key} className="flex items-center justify-between gap-2 rounded-lg border border-white/[0.04] px-2 py-1"><span className="truncate text-slate-500">{key}</span><span className="text-slate-300">{Math.round(value)}</span></div>
                  ))}
                </div>
              )}
            </section>
          </>
        ) : null}
      </div>
    </div>
  );
}
