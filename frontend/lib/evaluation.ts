import { requestJson } from "@/lib/api";

export type EvaluationSuite =
  | "memory_extraction"
  | "retrieval"
  | "conflict"
  | "graph"
  | "adaptive"
  | "agent";

export type EvaluationDataset = {
  suite: EvaluationSuite;
  name: string;
  description: string;
  cases: number;
};

export type EvaluationCase = {
  case_id: string;
  name: string;
  case_key: string;
  status: "passed" | "failed" | "skipped";
  score: number;
  latency_ms: number;
  expected: Record<string, unknown>;
  observed: Record<string, unknown>;
  detail: string | null;
};

export type EvaluationRun = {
  run_id: string;
  suite: EvaluationSuite;
  mode: string;
  status: "running" | "completed" | "partial" | "failed";
  dataset_name: string;
  cases_total: number;
  cases_passed: number;
  cases_failed: number;
  cases_skipped: number;
  duration_ms: number;
  metrics: Record<string, unknown>;
  config: Record<string, unknown>;
  notes: string | null;
  created_at: string | null;
  completed_at: string | null;
  cases: EvaluationCase[];
};

export type EvaluationSummary = {
  suites: EvaluationSuite[];
  total_runs: number;
  latest: Record<string, {
    run_id: string;
    status: string;
    created_at: string | null;
    cases_passed: number;
    cases_failed: number;
    cases_skipped: number;
    duration_ms: number;
    metrics: Record<string, unknown>;
  }>;
  history: Record<string, {
    run_id: string;
    status: string;
    created_at: string | null;
    cases_passed: number;
    cases_failed: number;
    cases_skipped: number;
    duration_ms: number;
    metrics: Record<string, unknown>;
  }[]>;
};

export function getEvaluationDatasets(): Promise<EvaluationDataset[]> {
  return requestJson<EvaluationDataset[]>("/api/v1/evaluation/datasets");
}

export function runEvaluation(suites?: EvaluationSuite[]): Promise<EvaluationRun[]> {
  return requestJson<EvaluationRun[]>("/api/v1/evaluation/run", {
    method: "POST",
    body: JSON.stringify({ suites: suites ?? null, mode: "auto" }),
  });
}

export function getEvaluationSummary(): Promise<EvaluationSummary> {
  return requestJson<EvaluationSummary>("/api/v1/evaluation/summary");
}

export function getEvaluationRuns(limit = 20): Promise<{ items: EvaluationRun[]; total: number }> {
  return requestJson<{ items: EvaluationRun[]; total: number }>(
    `/api/v1/evaluation/runs?limit=${limit}`,
  );
}

export function getEvaluationRun(runId: string): Promise<EvaluationRun> {
  return requestJson<EvaluationRun>(`/api/v1/evaluation/runs/${encodeURIComponent(runId)}`);
}

export function compareEvaluationRuns(runIds: string[]): Promise<{ runs: EvaluationRun[] }> {
  const query = runIds.map((id) => `run_ids=${encodeURIComponent(id)}`).join("&");
  return requestJson<{ runs: EvaluationRun[] }>(`/api/v1/evaluation/compare?${query}`);
}
