"""Shared helpers used by Module 1 (Chinook demo) and others."""

import os
import sqlite3
import requests
from sqlalchemy import create_engine
from sqlalchemy.pool import StaticPool


def clear_local_env_vars():
    """Drop company-gateway env vars that would override our service key for this local demo invocation."""
    for _var in (
        "ANTHROPIC_CUSTOM_HEADERS",
        "ANTHROPIC_API_KEY",
        "ANTHROPIC_BASE_URL",
        "ANTHROPIC_AUTH_TOKEN",
        "OPENAI_API_KEY",
        "OPENAI_BASE_URL",
    ):
        os.environ.pop(_var, None)


def show_graph(graph, xray=False):
    """Display a LangGraph mermaid diagram with ASCII fallback."""
    from IPython.display import Image
    try:
        return Image(graph.get_graph(xray=xray).draw_mermaid_png())
    except Exception as e:
        print(f"Image rendering failed: {e}")
        print("\nFalling back to ASCII:\n")
        print(graph.get_graph(xray=xray).draw_ascii())
        return None


def attempt(label, fn):
    """Run one cleanup step, print the result, and keep going if it fails."""
    try:
        fn()
        print("  ✓", label)
    except Exception as e:
        print("  ✗", label, "→", str(e)[:200])


def outcome(fn) -> str:
    """Run `fn` and describe what happened: "succeeded", or "refused: <error>". For demos of blocked calls."""
    try:
        fn()
        return "succeeded"
    except Exception as e:
        return f"refused: {type(e).__name__}: {str(e)[:150]}"


def average_scores(results) -> dict[str, tuple[float, int]]:
    """Average each feedback key over the rows of a `client.evaluate(...)` result: {key: (mean, count)}."""
    scores: dict[str, list[float]] = {}
    for row in results:
        for r in row["evaluation_results"]["results"]:
            if r.score is not None:
                scores.setdefault(r.key, []).append(r.score)
    return {key: (sum(v) / len(v), len(v)) for key, v in scores.items()}


def get_engine_for_chinook_db():
    """Download the Chinook SQL script and load it into an in-memory SQLite DB."""
    url = "https://raw.githubusercontent.com/lerocha/chinook-database/master/ChinookDatabase/DataSources/Chinook_Sqlite.sql"
    response = requests.get(url)
    sql_script = response.text

    connection = sqlite3.connect(":memory:", check_same_thread=False)
    connection.executescript(sql_script)
    return create_engine(
        "sqlite://",
        creator=lambda: connection,
        poolclass=StaticPool,
        connect_args={"check_same_thread": False},
    )
