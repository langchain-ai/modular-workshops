import { Banner } from '@langchain/macaw-components/Banner';
import { Button } from '@langchain/macaw-components/Button';
import { Select } from '@langchain/macaw-components/Select';
import { Spinner } from '@langchain/macaw-components/Spinner';
import { cn } from '@langchain/macaw-components/utils/cn';
import { useEffect, useState } from 'react';
import { fetchConsole, fetchUnhappy, openTrace } from './api';
import { BreakdownTable } from './components/BreakdownTable';
import { GuideState } from './components/GuideState';
import { OverviewPanel } from './components/OverviewPanel';
import { Section } from './components/primitives';
import { ProjectBar } from './components/ProjectBar';
import { UnhappyTable } from './components/UnhappyTable';
import type { Console, Run } from './types';

const EMPTY: Console = { overall: null, byVersion: null, byTeam: null, byTier: null };
const WINDOWS = [
  { days: 1, label: 'Last 24 hours' },
  { days: 7, label: 'Last 7 days' },
  { days: 30, label: 'Last 30 days' },
];

const csvCell = (v: unknown) => {
  const s = v == null ? '' : String(v);
  return /[",\n]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s;
};

export function App(_props: { data: unknown; metadata?: RenderMetadata }) {
  const [projectId, setProjectId] = useState('');
  const [days, setDays] = useState(1);
  const [data, setData] = useState<Console>(EMPTY);
  const [unhappy, setUnhappy] = useState<Run[]>([]);
  const [loading, setLoading] = useState(false);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    setData(EMPTY);
    setUnhappy([]);
    setFailed(false);
    if (!projectId) return;
    let cancelled = false;
    setLoading(true);
    (async () => {
      try {
        const c = await fetchConsole(projectId, days);
        if (!cancelled) setData(c);
        const u = await fetchUnhappy(projectId, days);
        if (!cancelled) setUnhappy(u);
      } catch (e) {
        console.error('Failed to load the console', e);
        if (!cancelled) setFailed(true);
      } finally {
        if (!cancelled) setLoading(false);
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [projectId, days]);

  async function exportCsv() {
    const header = ['run_id', 'message', 'user_id', 'customer_tier', 'team', 'app_version', 'error', 'cost', 'start_time'];
    const rows = unhappy.map((r) => {
      const m = r.extra?.metadata ?? {};
      return [r.id, r.inputs?.message, m.user_id, m.customer_tier, m.team, m.app_version, r.error ? 'yes' : '', r.total_cost, r.start_time];
    });
    await window.langsmith.download({
      filename: 'unhappy-conversations.csv',
      content: [header, ...rows].map((row) => row.map(csvCell).join(',')).join('\n'),
      mimeType: 'text/csv',
    });
  }

  return (
    <div className="flex min-h-screen flex-col bg-surface-level-1">
      <ProjectBar selectedProjectId={projectId} onSelect={setProjectId} />
      <div className="flex-1 p-6">{body()}</div>
    </div>
  );

  function body() {
    if (!projectId) {
      return (
        <GuideState
          step={1}
          heading="Pick the support agent's Production environment"
          subtext="Release health, unit economics, and unhappy customers, in one view."
        />
      );
    }
    if (loading && !data.overall) return <GuideState spinner heading="Loading…" />;
    if (failed) {
      return <GuideState tone="error" heading="Couldn't load this environment" subtext="Check the console and your access." />;
    }
    if (!data.overall?.run_count) {
      return <GuideState heading="No conversations in this window" subtext="Try a wider window, or a different environment." />;
    }
    const canary = Object.entries(data.byVersion ?? {}).find(([k]) => k.includes('canary'));
    const stable = Object.entries(data.byVersion ?? {}).find(([k]) => !k.includes('canary'));
    const canaryWorse = canary && stable && (canary[1].error_rate ?? 0) > (stable[1].error_rate ?? 0) + 0.05;

    return (
      <div className={cn('mx-auto flex max-w-6xl flex-col gap-6', loading && 'opacity-50')}>
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h2 className="text-base font-semibold text-primary">Support Ops</h2>
          <label className="flex items-center gap-2 text-xs text-tertiary">
            Window
            <Select
              triggerClassName="w-auto min-w-32"
              aria-label="Window"
              value={String(days)}
              onChange={(v) => v && setDays(Number(v))}
              options={WINDOWS.map((w) => ({ value: String(w.days), label: w.label }))}
            />
          </label>
        </div>

        <OverviewPanel stats={data.overall} />

        {canaryWorse && (
          <Banner intent="warning" title={`Canary ${canary[0]} is failing more than ${stable[0]}`}>
            {`Error rate ${Math.round((canary[1].error_rate ?? 0) * 100)}% vs ${Math.round((stable[1].error_rate ?? 0) * 100)}%. Hold the rollout and check the traces below.`}
          </Banner>
        )}

        <Section title="Release health" note="Stable vs. canary, split on the app_version metadata key.">
          <BreakdownTable groups={data.byVersion} label="Release" highlight={(k) => k.includes('canary')} />
        </Section>

        <div className="grid gap-6 lg:grid-cols-2">
          <Section title="Cost by team" note="Who owns the spend (team metadata).">
            <BreakdownTable groups={data.byTeam} label="Team" />
          </Section>
          <Section title="Cost by customer tier" note="Unit economics per tier (customer_tier metadata).">
            <BreakdownTable groups={data.byTier} label="Tier" />
          </Section>
        </div>

        <Section
          title="Unhappy conversations"
          note={`${unhappy.length} thumbs-down conversation${unhappy.length === 1 ? '' : 's'}, newest first (up to 50).`}
        >
          <div className="flex justify-end">
            <Button size="sm" variant="outlined" color="secondary" disabled={unhappy.length === 0} onClick={exportCsv}>
              Export CSV
            </Button>
          </div>
          {loading && unhappy.length === 0 ? (
            <div className="flex items-center justify-center gap-2 py-8">
              <Spinner size="sm" />
              <span className="text-sm text-tertiary">Loading…</span>
            </div>
          ) : (
            <UnhappyTable runs={unhappy} onOpen={(r) => openTrace(r, projectId).catch(console.error)} />
          )}
        </Section>
      </div>
    );
  }
}
