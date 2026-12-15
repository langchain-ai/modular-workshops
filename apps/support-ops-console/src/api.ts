// All LangSmith access goes through window.langsmith.call; the sandbox has no network of its own.
// Calls run with the viewer's own credentials, so each person sees only what they're allowed to.
import type { Console, GroupedStats, Project, Run, RunsQueryResponse, RunStats } from './types';


const UNHAPPY = 'and(eq(feedback_key, "user_score"), eq(feedback_score, 0))';
const SELECT = ['run_count', 'error_rate', 'latency_p50', 'latency_p99', 'total_tokens', 'total_cost', 'feedback_stats'];
const RECENT_LIMIT = 50;
const GAP_MS = 250;

const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms));
const windowStart = (days: number) => new Date(Date.now() - days * 86400000).toISOString();

type CallArgs = Parameters<Window['langsmith']['call']>[1];

// The bridge drops HTTP status codes, so retry any failure (usually a 429) with backoff.
async function call<T>(operation: string, args: CallArgs): Promise<T> {
  for (let attempt = 1; ; attempt++) {
    try {
      return (await window.langsmith.call(operation, args)) as T;
    } catch (e) {
      if (attempt >= 5) throw e;
      await sleep(Math.min(500 * 2 ** (attempt - 1), 6000) + Math.random() * 300);
    }
  }
}

export function fetchProjects(search = '', offset = 0, limit = 25): Promise<Project[]> {
  const params: Record<string, string> = { limit: String(limit), offset: String(offset), reference_free: 'true' };
  if (search) params.name_contains = search;
  return call<Project[]>('GET /api/v1/sessions', { params });
}

function stats(sessionId: string, days: number, groupBy?: string) {
  return call<RunStats | GroupedStats>('POST /api/v1/runs/stats', {
    body: {
      session: [sessionId],
      is_root: true,
      start_time: windowStart(days),
      select: SELECT,
      ...(groupBy ? { group_by: { attribute: 'metadata', path: groupBy, max_groups: 10 } } : {}),
    },
  });
}

// Four aggregate queries, run one at a time to stay well under the rate limit.
export async function fetchConsole(sessionId: string, days: number): Promise<Console> {
  const out: Console = { overall: null, byVersion: null, byTeam: null, byTier: null };
  out.overall = (await stats(sessionId, days)) as RunStats;
  await sleep(GAP_MS);
  out.byVersion = (await stats(sessionId, days, 'app_version')) as GroupedStats;
  await sleep(GAP_MS);
  out.byTeam = (await stats(sessionId, days, 'team')) as GroupedStats;
  await sleep(GAP_MS);
  out.byTier = (await stats(sessionId, days, 'customer_tier')) as GroupedStats;
  return out;
}

// Conversations where the end user gave a thumbs-down: the queue a support lead works through.
export async function fetchUnhappy(sessionId: string, days: number): Promise<Run[]> {
  const resp = await call<RunsQueryResponse>('POST /api/v2/runs/query', {
    body: {
      project_ids: [sessionId],
      is_root: true,
      filter: UNHAPPY,
      min_start_time: windowStart(days),
      page_size: RECENT_LIMIT,
      selects: ['ID', 'TRACE_ID', 'NAME', 'ERROR', 'START_TIME', 'INPUTS', 'TOTAL_COST', 'EXTRA', 'FEEDBACK_STATS'],
    },
  });
  return resp?.items ?? [];
}

export async function openTrace(run: Run, projectId: string) {
  const { url } = await call<{ url: string }>(`GET /api/v2/runs/${run.id}/url`, {
    params: { project_id: projectId, trace_id: run.trace_id },
  });
  window.langsmith.openUrl(url, { newTab: true });
}

