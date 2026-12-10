# Modular Workshops

This repository contains hands-on tutorials for learning LangChain, LangGraph, and Deep Agents.

This is a condensed version of LangChain Academy, intended to be run in a session with a LangChain engineer. If you're interested in going into more depth, or working through tutorials on your own, check out [LangChain Academy](https://academy.langchain.com/courses/intro-to-langgraph)! LangChain Academy has helpful pre-recorded videos from our LangChain engineers.

## Prerequisites

- Python 3.11+
- [uv](https://docs.astral.sh/uv/getting-started/installation/) (recommended) or pip
- Module 8: the [LangSmith CLI](https://docs.langchain.com/langsmith/langsmith-cli) v0.5+ and Node.js 26+

## Setup

```bash
# 1. Install dependencies
uv sync

# 2. Configure environment variables
cp .env.example .env
# Edit .env and fill in your keys
```

| Key | Required for | Get one |
|-----|--------------|---------|
| `OPENAI_API_KEY` | Modules 1-4, 6 & 7 (default model) | <https://platform.openai.com> |
| `LANGSMITH_API_KEY` | Modules 3-7 (sandboxes, deploys, tracing; recommended for all) | <https://smith.langchain.com> |
| `WORKSPACE_ID` | Modules 5 & 6 (Tool Gateway, LLM Gateway) | LangSmith Settings → Workspace |
| `LANGSMITH_API_KEY_GATEWAY` | Optional: the LLM Gateway block in `utils/models.py` | same value as `LANGSMITH_API_KEY` |
| `LANGSMITH_ADMIN_API_KEY` | Module 6, optional: Part 4 (LLM Gateway policies), Part 8.2 (revoking a Gateway key), and the audit log | an Organization Admin key (`organization:gateway:manage`) |
| `OUTLOOK_PROFILE_ID` | Module 5, optional: a facilitator-connected Tool Gateway profile | Tools → MCP servers → Connected as: Profile |
| `TAVILY_API_KEY` | Module 9 only (the deployed `agents/deep_agent`); Modules 1–3 use OpenAI's built-in web search | <https://tavily.com> |

```bash
# 3. Start Jupyter
uv run jupyter notebook
```

Open whichever module(s) your recipe calls for.

## Switching Models

All modules import `model` from `utils/models.py`. Change one line there to swap providers — no notebook edits required.

```python
# utils/models.py

# OpenAI (default)
model = init_chat_model("openai:gpt-4.1-mini")

# Anthropic
# model = init_chat_model("anthropic:claude-sonnet-4-5")

# Azure OpenAI
# from langchain_openai import AzureChatOpenAI
# model = AzureChatOpenAI(azure_deployment="gpt-4.1-mini", streaming=True)

# AWS Bedrock
# from langchain_aws import ChatBedrockConverse
# model = ChatBedrockConverse(provider="anthropic", model_id="...")
```

`utils/models.py` also ships a commented-out **LangSmith Gateway** block. Flipping the default to it routes every model call (notebooks *and* the self-run deployed agent) through the gateway so workspace policies apply.

## Deploy Managed Agents (Module 3)

Module 3 takes the research agent from laptop to production with **Managed Agents** (formerly Managed Deep Agents; beta). The agent is migrated into a standalone Managed Agents project at `agents/managed_agent/` (`define_deep_agent` + `instructions.md`, `skills/`, `memory.py`, `schedules/`, `channels/`). Attendees then build and run it locally with the `mda` CLI and exercise durable memory, a cron schedule, and a signed HTTP webhook channel. `mda deploy` is optional. The module closes with Cloud vs. BYOC vs. self-hosted (all three run Managed Agents; self-hosted uses Dedicated Agent Servers), plus the self-run path (`langgraph deploy` of `agents/deep_agent/`, which Module 9 uses).

The Managed Agents project has its own `pyproject.toml` (a Managed Agents build ships only the project directory). The notebook writes its `.env` (gitignored) from your workshop keys. Needs `uv`, `OPENAI_API_KEY`, and `LANGSMITH_API_KEY`. For the optional deploys, the key must have deployment permissions (use a `lsv2_sk_...` service key).

## Sandboxes (Module 4)

Module 4 gives agents a safe place to run code with **LangSmith Sandboxes**:
- **Basics:** create, run, files, lifecycle.
- **Sandbox as a tool vs. as the workspace:** a disposable `run_python` tool, then `LangSmithSandbox` as the Deep Agents backend.
- **Egress and credentials:** the auth proxy injects a credential the VM never sees, and an allow-list blocks everything else.
- **Snapshots, start time, and cost:** cold vs. snapshot boot, plus the cost levers.

Standalone. Needs `LANGSMITH_API_KEY` and a model key. Every sandbox and snapshot uses a unique prefix and is deleted by the module's cleanup cell.

## Agent Identity, Tools + Auth (Module 5)

Module 5 controls which tools an agent can use, and whose permissions each tool call runs with, using **LangSmith Tool Gateway** (beta):
- **Serve tools:** register an MCP server, bundle tools into a kit with one MCP URL, and call it from an agent.
- **Authenticate who is calling:** every call carries a service (the backend's service key) and a user (taken from the app's login, simulated by `login()`). Tools run on behalf of the user (On-Behalf-Of), with per-user OAuth sign-in links. An Outlook connection or a facilitator profile is optional.
- **Policies:** block a tool, require a person's approval (a LangGraph interrupt), test the policies with three different users, and filter retrieved documents by access labels.

Kill switches, audit logs, and RBAC/ABAC/SSO/SCIM are covered in Module 6.

Needs a Plus/Enterprise plan with Tool Gateway, and `LANGSMITH_API_KEY` as a **personal access token** for a Workspace Admin. The module creates short-lived service keys, workspace kits and key-scoped policies under a unique prefix, and deletes them in Teardown. Helpers: `utils/tool_gateway.py`, `utils/identity.py`, `utils/acl_retrieval.py`.

## Observe + Evaluate (Module 7)

Module 7 evaluates agents with **Harbor** on **LangSmith sandboxes**:
- **Tasks:** outcome-graded Harbor tasks (`evals/harbor/tasks/`), validated with the `oracle` and `nop` agents.
- **Experiments:** every job is recorded as a LangSmith experiment with the full agent trace per trial.
- **Trajectory evals:** trace queries plus `evaluate_existing` explain why a trial failed.
- **Finding an improvement:** models, tools and prompts compared in parallel on the same tasks.
- **CI/CD gate:** `evals/gate.py` returns a pass/fail exit code that a deploy job depends on.
- **Simulations:** `utils/simulations.py` generates new Harbor tasks with known answers (simulated service logs with an injected outage, at three difficulties) into `evals/harbor/simulated/`, checks them with `oracle`/`nop`, and runs the agent on them.

The design is modular. Tasks, the target agent (`TARGETS` in `utils/harbor.py`), variants and the gate are independent, so you can evaluate any LangGraph or Deep Agents project.

Needs `LANGSMITH_API_KEY`, `WORKSPACE_ID`, `OPENAI_API_KEY` and `uv`; no Docker. If your shell routes OpenAI through a proxy (`OPENAI_BASE_URL`), the runner passes it into the sandbox. A full run is roughly 30–40 sandbox trials.

## Production Monitoring + Cost (Module 8)

Module 8 runs the Module 6 support agent as a production service with synthetic customers (`utils/traffic.py`) and ships a buggy canary release, then shows how each monitoring tool reveals it:

- **Agent environments:** registers the agent (`EXTERNAL`) so traffic lands in its Production environment.
- **Metadata on every conversation:** (`user_id`, `team`, `customer_tier`, `app_version`, `channel`) plus `user_score` feedback.
- **Dashboards:** the prebuilt dashboard, plus a custom dashboard created by API for release health, satisfaction, and cost by team, tier and user.
- **Alerts:** a canary error-rate alert (percent, with `denominator_filter`), plus latency and spend alerts, delivered to a disposable [webhook.site](https://webhook.site) URL. Set `ALERT_WEBHOOK_URL` to use your own endpoint.
- **Insights:** continuous categories with `resolved` and `frustrated` attributes. Categories are written back as feedback and charted.
- **Custom Apps:** `apps/support-ops-console/`, a React + Macaw app that runs inside LangSmith with the viewer's permissions. Build it with `npm`; publishing with `langsmith apps push` is optional (`WORKSHOP_PUSH_APP=1`).

Requirements:
- `LANGSMITH_API_KEY`, `WORKSPACE_ID` and `OPENAI_API_KEY`
- the [LangSmith CLI](https://docs.langchain.com/langsmith/langsmith-cli) v0.5+ (`curl -fsSL https://cli.langsmith.com/install.sh | sh`)
- Node.js 26+ for Part 6
- a Plus or Enterprise plan for Insights and Custom Apps, and an OpenAI key saved as a workspace secret for Insights

The Insights build takes 10–20 minutes, so the notebook starts it early and reads it in Part 5. Teardown deletes the agent and its environments, alerts, insight, dashboard and published app. Helpers live in `utils/monitoring.py`.

## Engine (Module 9)

Module 9 introduces **LangSmith Engine** — it reads your deployed agent's production traces, clusters recurring failures into issues, diagnoses the root cause against your connected source code, and proposes fixes as GitHub PRs. It runs on the self-run `agents/deep_agent` deployment (Module 3 §5.1), driven through an *assistant* (a saved graph configuration) that swaps in a deliberately broken search tool so Engine has a clear, reproducible issue to find.

Engine's first analysis takes ~20 minutes, so it's best primed before a session. Needs that deployment (`langgraph deploy --name modular-workshops-deep-agent`) and a `LANGSMITH_API_KEY`.

## Data Protection + Governance (Module 6)

Module 6 keeps sensitive data away from models and out of LangSmith on an enterprise customer-support deep agent (`agents/support_agent/`, synthetic data only). Part 1 starts with an unprotected agent; each later part follows the same request one step further through the system and adds one control:

- **Part 2, identity from the session:** the user comes from the app's login as run context, never from the chat.
- **Part 3, middleware** (`utils/privacy.py`): mask / redact / hash on input, output, **and tool results**; the same controls extended to the `general-purpose` subagent; attachments passed by reference and scanned.
- **Part 4, LLM Gateway:** a data policy (PII, secrets, custom pattern) and approved-models policy on a dedicated agent key; what the provider received vs. what the app saw; a secrets matrix from format-true fake credentials (`utils/governance.py`).
- **Part 5, SDK trace masking:** an anonymizing `Client` installed process-wide.
- **Part 6, access inside LangSmith:** RBAC roles and permissions, ABAC deny rules, SSO and SCIM, residency and encryption.
- **Part 7, evaluators:** a leak evaluator and guardrail judge as a release check, plus an online trace PII detector routed to a review queue.
- **Part 8, kill switches and audit:** Tool Gateway switches (kit, policy, server, key), revoking an LLM Gateway key mid-conversation, and the OCSF audit log.

Needs `LANGSMITH_API_KEY` (a Workspace Admin personal access token, for the Tool Gateway drill), `WORKSPACE_ID` and a model key. Part 4, Part 8.2, and the audit log also need `LANGSMITH_ADMIN_API_KEY` (an Organization Admin key with `organization:gateway:manage`); without it those cells are skipped. Every policy is scoped to keys the module creates and revokes. Run `uv run python -m utils.privacy` to self-check the detectors.

## Project Structure

```
modular-workshops/
├── README.md                       (this file — recipes + setup)
├── pyproject.toml                  (shared dependencies)
├── .env.example
├── langgraph.json                  (registers agents/deep_agent for langgraph dev)
├── utils/
│   ├── tool_gateway.py             (Module 5 — Tool Gateway management + MCP 2026-07-28 client, kit → LangChain tools)
│   ├── identity.py                 (Module 5 — `login()`: a stand-in for your app's sign-in, pseudonymous user identity)
│   ├── acl_retrieval.py            (Module 5 — retriever that filters documents by access labels)
│   ├── governance.py               (Module 6 — LLM Gateway admin, gateway traces, fake secrets, attachment scanning, roles, audit log)
│   ├── privacy.py                  (Module 6 — shared PII detectors, middleware, trace masking, notebook helpers)
│   ├── harbor.py                   (Module 7 — Harbor runner: targets, variants, jobs, trial results, gate)
│   ├── simulations.py              (Module 7 — simulated incidents written as Harbor tasks)
│   ├── traffic.py                  (Module 8 — synthetic production traffic with monitoring metadata + feedback)
│   └── monitoring.py               (Module 8 — agents, dashboards, alerts, webhook inbox, Insights via CLI)
├── apps/
│   └── support-ops-console/        (Module 8 — LangSmith Custom App: React + Macaw, `langsmith apps dev/push`)
├── evals/                          (Module 7)
│   ├── gate.py                     (CI/CD gate: candidate vs. baseline experiment → exit code)
│   └── harbor/
│       ├── agent/                  (reference agent under test: langgraph.json + configurable Deep Agent)
│       └── tasks/<task>/           (instruction.md, task.toml, environment/, tests/ verifier, solution/)
├── agents/
│   ├── research_agent.py           (shared agent factory — Module 2 references)
│   ├── managed_agent/              (Managed Agents project for Module 3; own pyproject.toml)
│   │   ├── agent.py                (define_deep_agent)
│   │   ├── instructions.md, memory.py, identity.py
│   │   ├── skills/, schedules/, channels/
│   │   └── pyproject.toml
│   ├── deep_agent/                 (self-run deployable agent: Module 3 §5.1, Module 9)
│   │   ├── agent.py
│   │   ├── AGENTS.md
│   │   └── skills/
│   │       ├── linkedin-post/SKILL.md
│   │       └── twitter-post/SKILL.md
│   └── support_agent/              (customer-support agent with DLP controls for Module 6)
│       ├── agent.py
│       ├── tools.py
│       ├── data.py                 (synthetic CRM)
│       ├── scenarios.py            (guardrails + eval scenarios)
│       └── evaluators.py           (leak + guardrail judge + online PII detector)
├── images/                         (diagrams used by the notebooks)
└── modules/
    ├── 01_langgraph.ipynb          (Module 1)
    ├── 02_deep_agents.ipynb        (Module 2)
    ├── 03_deploy_managed_deep_agents.ipynb  (Module 3)
    ├── 04_sandboxes.ipynb          (Module 4)
    ├── 05_agent_identity_tools_and_auth.ipynb  (Module 5)
    ├── 06_data_protection_and_governance.ipynb  (Module 6)
    ├── 07_observe_and_evaluate.ipynb  (Module 7 — Harbor evals, trace queries, build-phase comparisons, CI gate)
    ├── 08_production_monitoring_and_cost.ipynb  (Module 8 — dashboards, alerts, Insights, Custom Apps)
    └── 09_close_the_loop.ipynb      (Module 9 — LangSmith Engine)
```

## Common Issues

**`mda deploy` / `langgraph deploy` fails with 401 / 403**
Your API key is a personal token. Generate a service key (`lsv2_sk_...`) in LangSmith settings.

**Notebook can't find `utils` / `agents`**
Each module's setup cell prepends `project_root` (the workshop root) to `sys.path`. If you moved a notebook, update the `Path().resolve().parent` line to point at the workshop root.

## For LangChain Internal Users
Please refer to this linked [Notion document](https://app.notion.com/p/Modular-Workshops-37d808527b1780318063fd210446aa03?source=copy_link) for instructions on setup and usage.
