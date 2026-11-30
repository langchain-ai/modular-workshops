"""Helpers for Module 8 (production monitoring): agents, dashboards, alerts, Insights, webhooks.

Thin wrappers over the LangSmith REST API and CLI, so the notebook shows the request shapes that matter
without boilerplate. Every create function returns the id that the notebook's teardown deletes.
"""

from __future__ import annotations

import json
import os
import subprocess
import time
from datetime import datetime, timedelta, timezone

import requests

ENDPOINT = os.environ.get("LANGSMITH_ENDPOINT", "https://api.smith.langchain.com").rstrip("/")


class LangSmithAPI:
    """Workspace-scoped REST client (x-api-key + x-tenant-id), with backoff on 429."""

    def __init__(self, api_key: str, workspace_id: str, endpoint: str = ENDPOINT):
        self.base = endpoint
        self.headers = {"X-Api-Key": api_key, "X-Tenant-Id": workspace_id}

    def __call__(self, method: str, path: str, **kw):
        for attempt in range(6):
            r = requests.request(method, self.base + path, headers=self.headers, timeout=60, **kw)
            if r.status_code != 429:
                break
            time.sleep(min(2 ** attempt, 20))
        if not r.ok:
            raise RuntimeError(f"{method} {path} -> {r.status_code}: {r.text[:400]}")
        return r.json() if r.content else None


# --- Agents and environments -------------------------------------------------------------------

def register_agent(ls: LangSmithAPI, agent_id: str, name: str) -> dict:
    """Create an EXTERNAL agent record (idempotent). Returns {..., "env": {"production": {...}, ...}}."""
    try:
        agent = ls("POST", "/api/v1/agents", json={"id": agent_id, "name": name, "source_type": "EXTERNAL"})
    except RuntimeError as e:
        if "409" not in str(e):
            raise
        agent = ls("GET", f"/api/v1/agents/{agent_id}")
    agent["env"] = {e["environment"].lower(): e for e in agent["environments"]}
    return agent


# --- Run statistics (what dashboards compute) --------------------------------------------------

def stats(ls: LangSmithAPI, session_id: str, *, hours: int = 24, group_by: str | None = None,
          filter: str | None = None) -> dict:
    body = {"session": [session_id], "is_root": True,
            "start_time": (datetime.now(timezone.utc) - timedelta(hours=hours)).isoformat(),
            "select": ["run_count", "error_rate", "latency_p50", "latency_p99", "total_tokens", "total_cost",
                       "feedback_stats"]}
    if group_by:
        body["group_by"] = {"attribute": "metadata", "path": group_by, "max_groups": 10}
    if filter:
        body["filter"] = filter
    return ls("POST", "/api/v1/runs/stats", json=body)


def stats_row(s: dict) -> dict:
    fb = (s.get("feedback_stats") or {}).get("user_score") or {}
    n = s.get("run_count") or 0
    return {"conversations": n,
            "error_rate": round(s.get("error_rate") or 0, 3),
            "satisfaction": None if fb.get("avg") is None else round(fb["avg"], 2),
            "p99_latency_s": None if s.get("latency_p99") is None else round(s["latency_p99"], 1),
            "cost_usd": round(s.get("total_cost") or 0, 4),
            "cost_per_conversation": round((s.get("total_cost") or 0) / n, 5) if n else None}


# --- Custom dashboards ------------------------------------------------------------------------

ROOT = "eq(is_root, true)"


def count(filter: str = ROOT) -> dict:
    return {"type": "count", "filter": filter}


def total(field: str, filter: str = ROOT) -> dict:
    return {"type": "sum", "field": field, "filter": filter}


def percentile(field: str, p: float, filter: str = ROOT) -> dict:
    return {"type": "percentile", "field": field, "params": {"p": p}, "filter": filter}


def feedback_avg(key: str, filter: str = ROOT) -> dict:
    return {"type": "avg", "field": "feedback_score", "params": {"feedback_key": key}, "filter": filter}


def ratio(numerator: dict, denominator: dict) -> dict:
    return {"type": "ratio", "numerator": numerator, "denominator": denominator}


def by_metadata(path: str) -> list[dict]:
    return [{"attribute": "metadata", "path": path}]


def by(attribute: str) -> list[dict]:
    return [{"attribute": attribute}]


def chart(title: str, kind: str, metric: dict, group_by: list[dict] | None = None, description: str = "") -> dict:
    """A chart spec. kind: line | bar | kpi | top-k | pie | table."""
    return {"title": title, "chart_type": kind, "metric": metric, "group_by": group_by or [],
            "description": description}


def create_dashboard(ls: LangSmithAPI, title: str, description: str, charts: list[dict], *,
                     project_ids: list[str], tag_value_id: str | None = None) -> dict:
    """Create a custom dashboard (a chart *section*) and its charts over the given tracing projects.

    Tagging it with the agent's resource tag makes it appear on the agent's Monitoring > Analytics > Custom tab.
    """
    section = ls("POST", "/api/v1/charts/section", json={"title": title, "description": description})
    for i, c in enumerate(charts):
        add_chart(ls, section["id"], c, project_ids=project_ids, index=i)
    if tag_value_id:
        ls("POST", "/api/v1/workspaces/current/taggings",
           json={"tag_value_id": tag_value_id, "resource_type": "dashboard", "resource_id": section["id"]})
    return section


def add_chart(ls: LangSmithAPI, section_id: str, c: dict, *, project_ids: list[str], index: int | None = None) -> dict:
    series = {"name": c["title"], "metric_definition": c["metric"],
              "filter_definition": {"source_type": "tracing_project", "project_ids": project_ids}}
    if c["group_by"]:
        series["group_by_definitions"] = c["group_by"]
    return ls("POST", "/api/v1/charts/create", json={"title": c["title"], "description": c["description"] or None,
                                                     "chart_type": c["chart_type"], "section_id": section_id,
                                                     "index": index, "series": [series]})


def tag_resource(ls: LangSmithAPI, tag_value_id: str, resource_type: str, resource_id: str) -> dict:
    return ls("POST", "/api/v1/workspaces/current/taggings",
              json={"tag_value_id": tag_value_id, "resource_type": resource_type, "resource_id": resource_id})


# --- Alerts ------------------------------------------------------------------------------------

def webhook_action(url: str, project_name: str, headers: dict | None = None) -> dict:
    # The platform API takes the action config (and its headers/body templates) as JSON-encoded strings.
    return {"target": "webhook", "config": json.dumps({"url": url, "headers": json.dumps(headers or {}),
                                                       "body": "{}", "project_name": project_name})}


def create_alert(ls: LangSmithAPI, session_id: str, rule: dict, actions: list[dict]) -> dict:
    rule = {"type": "threshold", **rule, "description": rule.get("description") or rule["name"]}
    return ls("POST", f"/api/v1/platform/alerts/{session_id}", json={"rule": rule, "actions": actions})


def test_alert(ls: LangSmithAPI, session_id: str, rule: dict, actions: list[dict]) -> dict:
    rule = {"type": "threshold", **rule, "description": rule.get("description") or rule["name"]}
    return ls("POST", f"/api/v1/platform/alerts/{session_id}/test", json={"rule": rule, "actions": actions})


class WebhookInbox:
    """A disposable public webhook receiver on webhook.site (no account needed), or your own URL."""

    API = "https://webhook.site"

    def __init__(self, url: str | None = None):
        if url:
            self.url, self.token = url, None
        else:
            self.token = requests.post(f"{self.API}/token", headers={"Accept": "application/json"},
                                       timeout=30).json()["uuid"]
            self.url = f"{self.API}/{self.token}"
        self.view_url = f"{self.API}/#!/view/{self.token}" if self.token else url

    def received(self) -> list[dict]:
        if not self.token:
            return []
        data = requests.get(f"{self.API}/token/{self.token}/requests?sorting=newest",
                            headers={"Accept": "application/json"}, timeout=30).json().get("data", [])
        out = []
        for q in data:
            try:
                out.append(json.loads(q["content"]))
            except (TypeError, ValueError):
                pass
        return out

    def wait_for(self, predicate, timeout: int = 600, every: int = 15) -> dict | None:
        start = time.time()
        while time.time() - start < timeout:
            hits = [p for p in self.received() if predicate(p)]
            if hits:
                return hits[0]
            time.sleep(every)
        return None


# --- Insights (via the LangSmith CLI) ----------------------------------------------------------

def langsmith_cli(*args: str, env: dict, stdin: str | None = None, cwd=None, timeout: int = 300):
    """Run the LangSmith CLI with JSON output and return the parsed JSON document it prints."""
    r = subprocess.run(["langsmith", *args, "--format", "json"], input=stdin, capture_output=True, text=True,
                       env=env, cwd=cwd, timeout=timeout)
    if r.returncode != 0:
        raise RuntimeError(f"langsmith {' '.join(args)} failed: {r.stderr.strip() or r.stdout.strip()}")
    out = r.stdout
    start = min((i for i in (out.find("{"), out.find("[")) if i >= 0), default=-1)
    if start < 0:
        return {"output": out.strip()}
    doc, _ = json.JSONDecoder().raw_decode(out[start:])
    return doc


def wait_for_insight(job_id: str, project_id: str, *, env: dict, timeout: int = 1800, every: int = 30) -> dict:
    start = time.time()
    while True:
        job = langsmith_cli("insights", "get", job_id, "--project-id", project_id, env=env)
        if job.get("status") in ("success", "error", "failed") or time.time() - start > timeout:
            return job
        time.sleep(every)
