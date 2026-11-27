import { requestJson } from "@/lib/api";

export type MonitoringCheck = {
  status: string;
  latency_ms?: number;
  backend?: string;
  vectors?: number;
  error?: string;
  configured?: boolean;
  provider?: string;
  model?: string;
  embeddings_provider?: string;
  embeddings_configured?: boolean;
  pending_extractions?: number;
  failed_extractions?: number;
  pending_graph_syncs?: number;
  failed_graph_syncs?: number;
  pending_vector_operations?: number;
  active_agent_executions?: number;
  failed_agent_executions?: number;
};

export type SystemStatus = {
  status: "healthy" | "degraded" | "unhealthy";
  timestamp: string;
  uptime_seconds: number;
  application: string;
  version: string;
  environment: string;
  checks: {
    database: MonitoringCheck;
    vector_store: MonitoringCheck;
    llm: MonitoringCheck;
    background_workers: MonitoringCheck;
  };
  memory: {
    total?: number;
    approved?: number;
    pending_review?: number;
    rejected?: number;
    approved_but_unsynced?: number;
    expired_temporary?: number;
  };
  http: {
    requests_total: number;
    server_errors_total: number;
    error_rate: number;
    latency_avg_ms: number;
    latency_p95_ms: number;
    counters: Record<string, number>;
    histograms: Record<string, unknown>;
  };
};

export type IndexConsistency = {
  status: "consistent" | "inconsistent" | "unavailable";
  relational_approved?: number;
  vectors_stored?: number;
  missing_vectors?: string[];
  orphaned_vectors?: string[];
  stale_vectors?: string[];
  pending_sync?: string[];
  message?: string;
  error?: string;
};

export type ReconcileResult = {
  audit_before: IndexConsistency;
  orphaned_vectors_removed: number;
  upserts_enqueued: number;
  outbox_operations_processed: number;
  audit_after: IndexConsistency;
};

export function getSystemStatus(): Promise<SystemStatus> {
  return requestJson<SystemStatus>("/api/v1/system/status");
}

export function getIndexConsistency(): Promise<IndexConsistency> {
  return requestJson<IndexConsistency>("/api/v1/system/index/consistency");
}

export function reconcileIndex(): Promise<ReconcileResult> {
  return requestJson<ReconcileResult>("/api/v1/system/index/reconcile", { method: "POST" });
}
