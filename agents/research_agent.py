"""Shared research agent referenced by Module 2 (Deep Agents).

This is the minimal useful Deep Agent: a research subagent + web search + a
checkpointer. It deliberately omits HITL and FilesystemBackend so that
evaluation runs don't pause or leak files to disk.

Module 2 builds up to this agent step-by-step in the notebook. This file
packages the same pattern so other code can import it directly:

    from agents.research_agent import build_research_agent
    agent = build_research_agent()
"""

from datetime import datetime

from deepagents import create_deep_agent
from langchain_core.tools import tool
from langgraph.checkpoint.memory import MemorySaver

from utils.models import model
from utils.web import fetch_page_text

# OpenAI's built-in web search runs on the provider's side, so no search API key is needed.
# `tool_choice="required"` makes every call actually search.
_searcher = model.bind_tools([{"type": "web_search"}], tool_choice="required")


@tool(parse_docstring=True)
def web_search(query: str) -> str:
    """Search the web and return a summary of the results with source links.

    Args:
        query: What to search for.
    """
    return _searcher.invoke(query).text


@tool(parse_docstring=True)
def fetch_page(url: str) -> str:
    """Fetch a web page and return its readable text.

    Args:
        url: Full URL of the page to read.
    """
    return fetch_page_text(url)


def build_research_agent():
    """Return a fresh research deep agent.

    Each call returns a new agent with a fresh checkpointer — useful so eval
    runs don't share state with each other.
    """
    research_subagent = {
        "name": "research-agent",
        "description": "Delegate research tasks. Give one topic at a time.",
        "system_prompt": (
            f"You are a research assistant. Today is "
            f"{datetime.now().strftime('%Y-%m-%d')}.\n"
            "Use tools to gather information. Limit to 3 searches and fetch at most 2 pages."
        ),
        "tools": [web_search, fetch_page],
    }

    return create_deep_agent(
        model=model,
        tools=[web_search, fetch_page],
        system_prompt=(
            "You are a helpful research assistant. "
            "Delegate research to the research-agent."
        ),
        subagents=[research_subagent],
        checkpointer=MemorySaver(),
        name="research-agent",
    )
