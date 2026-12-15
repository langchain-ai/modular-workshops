import { Badge } from '@langchain/macaw-components/Badge';
import { Button } from '@langchain/macaw-components/Button';
import type { Run } from '../types';
import { formatCost, formatRelativeTime } from '../lib/format';
import { Empty } from './primitives';

const meta = (r: Run, key: string) => {
  const v = r.extra?.metadata?.[key];
  return typeof v === 'string' ? v : '—';
};

const category = (r: Run) => {
  const values = r.feedback_stats?.['langsmith:insights:category']?.values;
  return values ? Object.keys(values)[0] : undefined;
};

// Thumbs-down conversations, newest first, each one click from its trace.
export function UnhappyTable({ runs, onOpen }: { runs: Run[]; onOpen: (run: Run) => void }) {
  if (runs.length === 0) return <Empty label="No thumbs-down conversations in this window" />;
  return (
    <div className="overflow-x-auto">
      <table className="w-full text-sm">
        <thead>
          <tr className="text-left text-xs text-tertiary">
            <th className="pb-1.5 font-medium">Customer message</th>
            <th className="pb-1.5 font-medium">Insights category</th>
            <th className="pb-1.5 font-medium">User</th>
            <th className="pb-1.5 font-medium">Tier</th>
            <th className="pb-1.5 font-medium">Release</th>
            <th className="pb-1.5 text-right font-medium">Cost</th>
            <th className="pb-1.5 text-right font-medium">When</th>
            <th className="pb-1.5" />
          </tr>
        </thead>
        <tbody>
          {runs.map((r) => (
            <tr key={r.id} className="border-t border-secondary align-top">
              <td className="max-w-[340px] py-1.5 pr-2 text-primary">
                <span className="inline-flex items-start gap-1.5">
                  {r.error && <span className="mt-1.5 size-1.5 shrink-0 rounded-full bg-error-strong" title={r.error} />}
                  <span className="line-clamp-2">{r.inputs?.message ?? r.name}</span>
                </span>
              </td>
              <td className="py-1.5 pr-2 text-secondary">{category(r) ?? '—'}</td>
              <td className="py-1.5 pr-2 font-mono text-xs text-tertiary">{meta(r, 'user_id')}</td>
              <td className="py-1.5 pr-2 text-secondary">{meta(r, 'customer_tier')}</td>
              <td className="py-1.5 pr-2">
                <Badge size="xs" color={meta(r, 'app_version').includes('canary') ? 'special' : 'secondary'}>
                  {meta(r, 'app_version')}
                </Badge>
              </td>
              <td className="py-1.5 text-right tabular-nums text-secondary">{formatCost(r.total_cost ?? 0)}</td>
              <td className="py-1.5 text-right tabular-nums text-tertiary">
                {r.start_time ? formatRelativeTime(r.start_time) : '—'}
              </td>
              <td className="py-1.5 pl-2 text-right">
                <Button size="sm" variant="outlined" color="secondary" onClick={() => onOpen(r)}>
                  Trace
                </Button>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
