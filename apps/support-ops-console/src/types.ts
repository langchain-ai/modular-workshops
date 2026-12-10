export interface Project {
  id: string;
  name: string;
}

export interface FeedbackStat {
  avg?: number | null;
  n?: number | null;
  values?: Record<string, number> | null;
}

// Field names mirror the LangSmith RunStats schema; every field may be absent.
export interface RunStats {
  run_count?: number | null;
  error_rate?: number | null;
  latency_p50?: number | null;
  latency_p99?: number | null;
  total_tokens?: number | null;
  total_cost?: number | null;
  feedback_stats?: Record<string, FeedbackStat> | null;
}

// POST /api/v1/runs/stats with group_by returns one RunStats per group value.
export type GroupedStats = Record<string, RunStats>;

export interface Run {
  id: string;
  trace_id: string;
  name: string | null;
  error: string | null;
  start_time: string | null;
  inputs: { message?: string } | null;
  total_cost: number | null;
  extra: { metadata?: Record<string, unknown> } | null;
  feedback_stats?: Record<string, FeedbackStat> | null;
}

export interface RunsQueryResponse {
  items: Run[];
  next_cursor?: string | null;
}

export interface Console {
  overall: RunStats | null;
  byVersion: GroupedStats | null;
  byTeam: GroupedStats | null;
  byTier: GroupedStats | null;
}
