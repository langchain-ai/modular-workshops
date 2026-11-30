# context.md: Support Ops console

## What it is
A production view of the Module 8 customer-support agent, for support leads. It's scoped to one tracing project, normally the agent's Production environment (`<agent-id>-production`).

## Files
- `src/api.ts`: every LangSmith call.
  - Four `POST /api/v1/runs/stats` calls, run sequentially: overall, and grouped by metadata `app_version`, `team` and `customer_tier`.
  - One `POST /api/v2/runs/query` for thumbs-down root runs.
  - `GET /api/v2/runs/{id}/url` to open a trace.
- `src/App.tsx`: layout, the window selector, the canary banner and the CSV export.
- `src/components/{OverviewPanel,BreakdownTable,UnhappyTable}.tsx`: the panels.

## Data contract (written by `utils/traffic.py`)
- **Root run:** `support_conversation`. Its inputs are `{message}`.
- **Metadata:** `user_id`, `customer_tier`, `team`, `channel`, `app_version`, `app=support-agent`.
- **Feedback:**
  - `user_score` is 1 or 0 (simulated thumbs up/down).
  - `langsmith:insights:category` is written by Insights once an insight categorizes the run.

## Notes
- `runs/stats` returns `error_rate` as a fraction (0–1) and `latency_*` in seconds. `feedback_stats.<key>.avg` is the mean score.
- Metadata equality in filters needs paired clauses: `and(eq(metadata_key, "k"), eq(metadata_value, "v"))`. Grouping uses `group_by: {attribute: "metadata", path: "k"}` instead.
- Queries run one at a time with a short gap, because the bridge drops HTTP status codes and parallel fan-out trips 429s.
