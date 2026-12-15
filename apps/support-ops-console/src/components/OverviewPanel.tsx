import type { RunStats } from '../types';
import { formatCost, formatDuration, formatInt, formatPct } from '../lib/format';
import { StatTile, type StatTone } from './primitives';

const DASH = '—';

export function userScore(s: RunStats | null | undefined): number | null {
  const fb = s?.feedback_stats?.user_score;
  return fb?.avg ?? null;
}

export function errorTone(rate: number | null | undefined): StatTone | undefined {
  if (rate == null) return undefined;
  if (rate >= 0.1) return 'bad';
  if (rate >= 0.02) return 'warning';
  return 'good';
}

// Headline numbers for the whole window, straight from POST /api/v1/runs/stats (server-side, unsampled).
export function OverviewPanel({ stats }: { stats: RunStats | null }) {
  const s = stats;
  const score = userScore(s);
  const perConversation = s?.total_cost != null && s?.run_count ? s.total_cost / s.run_count : null;
  return (
    <div className="grid grid-cols-2 gap-4 sm:grid-cols-3 lg:grid-cols-6">
      <StatTile label="Conversations" value={s?.run_count != null ? formatInt(s.run_count) : DASH} />
      <StatTile label="Error rate" value={s?.error_rate != null ? formatPct(s.error_rate * 100) : DASH} tone={errorTone(s?.error_rate)} />
      <StatTile label="User satisfaction" value={score != null ? formatPct(score * 100) : DASH} hint="thumbs-up share (user_score)"
        tone={score == null ? undefined : score >= 0.7 ? 'good' : score >= 0.5 ? 'warning' : 'bad'} />
      <StatTile label="Total cost" value={s?.total_cost != null ? formatCost(s.total_cost) : DASH} />
      <StatTile label="Cost / conversation" value={perConversation != null ? formatCost(perConversation) : DASH} />
      <StatTile label="p99 latency" value={s?.latency_p99 != null ? formatDuration(s.latency_p99 * 1000) : DASH} />
    </div>
  );
}
