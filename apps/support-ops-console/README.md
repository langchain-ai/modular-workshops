# Support Ops console

A LangSmith custom app for the team that runs the support agent in production (Module 8). Pick the agent's Production environment and it shows:

- **Headline KPIs:** conversations, error rate, user satisfaction (`user_score` feedback), total cost, cost per conversation, and p99 latency.
- **Release health:** stable vs. canary, split on the `app_version` metadata key, with a warning banner when the canary is failing more than stable.
- **Unit economics:** cost and quality by `team` and by `customer_tier`.
- **Unhappy conversations:** thumbs-down conversations with their Insights category, user, tier and release. Each opens its trace, and the list exports to CSV.

It is the view a support lead needs and the built-in UI doesn't give in one place. It runs inside LangSmith with the viewer's own permissions.

## Develop

Requires Node.js 26+ and the LangSmith CLI 0.5+.

```bash
npm install
langsmith apps dev      # runs locally in a real sandbox, proxied with your credentials
npm run typecheck && npm run build
langsmith apps push     # publishes to the workspace (first push records the app id in .langsmith/app.json)
```

Read `AGENTS.md` before editing with a coding agent, and keep `context.md` current.
