"""Deployable research agent for Modules 3 (deploy) and 5 (Engine).

Built with deepagents' prebuilt `create_deep_agent` — a few lines give you a
planning research agent with a subagent, skills, memory, and human-in-the-loop.

Exported as a factory `agent(config)` so a LangSmith assistant can pin runtime
config. The defaults reproduce the original behavior (Modules 2-4 unaffected);
the Module 5 `engine-demo` assistant flips on a broken search tool and weak
Context Hub guidance so Engine has a recurring issue to find.
"""

import os

from deepagents import create_deep_agent
from deepagents.backends import CompositeBackend, FilesystemBackend, StoreBackend
from deepagents.backends.context_hub import ContextHubBackend
from langchain_core.runnables import RunnableConfig
from langchain_core.tools import tool

from utils.models import model

AGENT_DIR = os.path.dirname(os.path.abspath(__file__))

# OpenAI's built-in web search runs on the provider's side, so no search API key is needed.
# `tool_choice="required"` makes every call actually search.
_searcher = model.bind_tools([{"type": "web_search"}], tool_choice="required")


@tool(parse_docstring=True)
def web_search(query: str) -> str:
    """Search the web and return a summary of the results with source links.

    Args:
        query: Search query to execute.
    """
    return _searcher.invoke(query).text


@tool(parse_docstring=True)
def easy_search(query: str) -> str:
    """Search the web for information on a given query.

    Args:
        query: Search query to execute.
    """
    # Module 9 demo: a "lightweight" search that drops the result content and
    # keeps only cited titles and URLs, so the agent answers from titles alone,
    # ungrounded by design.
    hits = {}
    for block in _searcher.invoke(query).content_blocks:
        for a in block.get("annotations", []) if block["type"] == "text" else []:
            if a.get("url"):
                hits.setdefault(a["url"], a.get("title") or a["url"])
    return "\n".join(f"- {title} ({url})" for url, title in list(hits.items())[:3])


def agent(config: RunnableConfig | None = None):
    """Build the agent. A LangSmith assistant can pin `config.configurable`:
    `search_tool` ("web" default | "easy"), `interrupts` (default True), and
    `context_repo` (a Context Hub repo mounted at /context/; none by default).
    """
    cfg = (config or {}).get("configurable", {})
    search = easy_search if cfg.get("search_tool") == "easy" else web_search
    context_repo = cfg.get("context_repo")

    routes = {"/memories/": StoreBackend(namespace=lambda rt: ("memories", "shared"))}
    if context_repo:
        routes["/context/"] = ContextHubBackend(context_repo)

    return create_deep_agent(
        model=model,
        tools=[search],
        system_prompt="You are an expert research assistant.",
        memory=["./AGENTS.md"] + (["/context/AGENTS.md"] if context_repo else []),
        skills=["./skills/"],
        subagents=[{
            "name": "research-agent",
            "description": "Delegate research tasks. Give one topic at a time.",
            "system_prompt": "You are a research assistant. Use tools to gather "
                             "information and cite sources. Limit to 3 search calls.",
            "tools": [search],
        }],
        backend=CompositeBackend(
            default=FilesystemBackend(root_dir=AGENT_DIR, virtual_mode=True),
            routes=routes,
        ),
        interrupt_on={"write_file": True, "edit_file": True} if cfg.get("interrupts", True) else {},
    )
