import { Badge } from '@langchain/macaw-components/Badge';
import type { GroupedStats } from '../types';
import { formatCost, formatDuration, formatInt, formatPct } from '../lib/format';
import { Empty } from './primitives';
import { userScore } from './OverviewPanel';

// One row per metadata value (release, team, tier): volume, quality, and unit cost side by side.
export function BreakdownTable({
  groups,
  label,
  highlight,
}: {
  groups: GroupedStats | null;
  label: string;
  highlight?: (key: string) => boolean;
}) {
  const rows = Object.entries(groups ?? {}).sort(([, a], [, b]) => (b.run_count ?? 0) - (a.run_count ?? 0));
  if (rows.length === 0) return <Empty label="No conversations in this window" />;
  const worstError = Math.max(...rows.map(([, s]) => s.error_rate ?? 0));

  return (
    <div className="overflow-x-auto">
      <table className="w-full text-sm">
        <thead>
          <tr className="text-left text-xs text-tertiary">
            <th className="pb-1.5 font-medium">{label}</th>
            <th className="pb-1.5 text-right font-medium">Conversations</th>
            <th className="pb-1.5 text-right font-medium">Error rate</th>
            <th className="pb-1.5 text-right font-medium">Satisfaction</th>
            <th className="pb-1.5 text-right font-medium">p99 latency</th>
            <th className="pb-1.5 text-right font-medium">Cost / conversation</th>
            <th className="pb-1.5 text-right font-medium">Total cost</th>
          </tr>
        </thead>
        <tbody>
          {rows.map(([key, s]) => {
            const score = userScore(s);
            const isWorst = (s.error_rate ?? 0) > 0 && s.error_rate === worstError && rows.length > 1;
            return (
              <tr key={key} className="border-t border-secondary">
                <td className="py-1.5 pr-2 text-primary">
                  <span className="inline-flex items-center gap-2">
                    {key || '(none)'}
                    {highlight?.(key) && <Badge size="xs" color="special">canary</Badge>}
                  </span>
                </td>
                <td className="py-1.5 text-right tabular-nums text-secondary">{formatInt(s.run_count ?? 0)}</td>
                <td className={`py-1.5 text-right tabular-nums ${isWorst ? 'font-semibold text-error-primary' : 'text-secondary'}`}>
                  {s.error_rate != null ? formatPct(s.error_rate * 100) : '—'}
                </td>
                <td className="py-1.5 text-right tabular-nums text-secondary">{score != null ? formatPct(score * 100) : '—'}</td>
                <td className="py-1.5 text-right tabular-nums text-secondary">
                  {s.latency_p99 != null ? formatDuration(s.latency_p99 * 1000) : '—'}
                </td>
                <td className="py-1.5 text-right tabular-nums text-secondary">
                  {s.total_cost != null && s.run_count ? formatCost(s.total_cost / s.run_count) : '—'}
                </td>
                <td className="py-1.5 text-right tabular-nums text-secondary">{formatCost(s.total_cost ?? 0)}</td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}
