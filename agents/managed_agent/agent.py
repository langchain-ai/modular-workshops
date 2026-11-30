"""Managed Deep Agents version of the Module 2/3 research agent (Module 3).

Same Deep Agents harness as `agents/deep_agent/agent.py`, but declared with
`define_deep_agent` instead of compiled with `create_deep_agent`:

- `system_prompt`               -> instructions.md   (synced to Context Hub)
- `skills=["./skills/"]`        -> skills/           (synced to Context Hub)
- `memory` + StoreBackend       -> memory.py         (durable /memories/agent/)
- backend / store / checkpointer -> supplied by the managed runtime
- cron jobs, chat surfaces      -> schedules/, channels/
"""

from managed_deepagents import define_deep_agent

# OpenAI's server-side web search: no search package or extra API key needed.
web_search = {"type": "web_search"}

agent = define_deep_agent(
    name="managed-research-agent",
    model="openai:gpt-4.1-mini",
    tools=[web_search],
    subagents=[{
        "name": "research-agent",
        "description": "Delegate research tasks. Give one topic at a time.",
        "system_prompt": "You are a research assistant. Use web search to gather "
                         "information and cite sources. Limit to 3 searches.",
        "tools": [web_search],
    }],
)
