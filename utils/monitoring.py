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
    """Workspace-scoped REST client (x-api-key + x-tenant-id), with backoff on 429 and 5xx."""

    def __init__(self, api_key: str, workspace_id: str, endpoint: str = ENDPOINT):
        self.base = endpoint
        self.headers = {"X-Api-Key": api_key, "X-Tenant-Id": workspace_id}

    def __call__(self, method: str, path: str, **kw):
        for attempt in range(6):
            r = requests.request(method, self.base + path, headers=self.headers, timeout=60, **kw)
            if r.status_code != 429 and r.status_code < 500:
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


# --- Notebook helpers --------------------------------------------------------------------------

def prebuilt_dashboard(ls: LangSmithAPI, project_id: str, hours: int = 2) -> dict[str, list[str]]:
    """The prebuilt dashboard's sections and chart titles for one environment."""
    board = ls("POST", f"/api/v1/sessions/{project_id}/dashboard",
               json={"start_time": (datetime.now(timezone.utc) - timedelta(hours=hours)).isoformat(),
                     "stride": {"days": 0, "hours": 0, "minutes": 15}, "omit_data": True})
    sections = board.get("sub_sections") or [{"title": "charts", "charts": board.get("charts", [])}]
    return {s["title"]: [c["title"] for c in s.get("charts", [])] for s in sections}


def print_stats(title: str, groups: dict, top: int | None = None) -> None:
    """A table of conversations, error rate, satisfaction, p99 latency, and cost, one row per group."""
    rows = sorted(groups.items(), key=lambda kv: -(kv[1].get("run_count") or 0))
    if top:
        rows = sorted(groups.items(), key=lambda kv: -(kv[1].get("total_cost") or 0))[:top]
    print(f"\n{title}")
    print(f"  {'':22s} {'convs':>6s} {'errors':>7s} {'satisf.':>8s} {'p99 s':>6s} {'$/conv':>9s} {'total $':>8s}")
    for key, s in rows:
        r = stats_row(s)
        sat = "—" if r["satisfaction"] is None else f"{r['satisfaction']:.0%}"
        print(f"  {key:22s} {r['conversations']:6d} {r['error_rate']:7.0%} {sat:>8s} {r['p99_latency_s'] or 0:6.1f} "
              f"{r['cost_per_conversation'] or 0:9.5f} {r['cost_usd']:8.4f}")


def _attr_pct(stats_: dict, key: str) -> str:
    a = (stats_.get("attribute_stats") or {}).get(key) or {}
    v = a.get("true_pct", a.get("pct_true", a.get("avg")))
    return "—" if v is None else f"{v:.0%}" if v <= 1 else f"{v:.0f}%"


def print_insight(job: dict, attributes: tuple[str, ...] = ("resolved", "frustrated")) -> None:
    """Print an Insights report: key findings, then one row per top-level category, then highlighted traces."""
    print(f"Status: {job['status']}", f"| {job.get('error')}" if job.get("error") else "")
    report = job.get("report") or {}
    print("\n" + (report.get("title") or ""))
    for point in report.get("key_points", []):
        print("  •", point)

    print(f"\n{'category':40s} {'convs':>5s} {'errors':>7s} {'satisf.':>8s} "
          + " ".join(f"{a[:9]:>9s}" for a in attributes))
    for c in sorted((c for c in job.get("clusters", []) if c["level"] == 0), key=lambda c: -c["num_runs"]):
        s = c.get("stats") or {}
        sat = (s.get("feedback_stats") or {}).get("user_score", {}).get("avg")
        print(f"{c['name'][:40]:40s} {c['num_runs']:5d} {s.get('error_rate') or 0:7.0%} "
              f"{'—' if sat is None else f'{sat:.0%}':>8s} " + " ".join(f"{_attr_pct(s, a):>9s}" for a in attributes))

    print("\nHighlighted traces:")
    for h in report.get("highlighted_traces", [])[:3]:
        print(f"  #{h['rank']} {h['summary']}  ({h['highlight_reason']})")


def teardown(ls: LangSmithAPI, client, created: dict, prod_id: str, agent_record: dict, *, env: dict) -> None:
    """Delete the alerts, insight, dashboards, custom app, and agent (with its environment projects)."""
    from utils.utils import attempt

    for rid in created["alerts"]:
        attempt(f"alert {rid}", lambda rid=rid: ls("DELETE", f"/api/v1/platform/alerts/{prod_id}/{rid}"))
    for cid in created["insight_configs"]:
        attempt(f"insight {cid}", lambda cid=cid: langsmith_cli("insights", "config", "delete", cid,
                                                                  "--project-id", prod_id, "--yes", env=env))
    for sid in created["dashboards"]:
        attempt(f"dashboard {sid}", lambda sid=sid: ls("DELETE", f"/api/v1/charts/section/{sid}"))
    if created.get("app"):
        attempt(f"custom app {created['app']}",
                lambda: langsmith_cli("apps", "delete", created["app"], "--yes", env=env))
    if created.get("agent"):
        env_ids = [e["tracer_session_id"] for e in agent_record["env"].values()]
        attempt(f"agent {created['agent']}", lambda: ls("DELETE", f"/api/v1/agents/{created['agent']}"))
        for pid in env_ids:   # environment projects (and their traces), if deleting the agent left them behind
            try:
                client.read_project(project_id=pid)
            except Exception:
                continue
            attempt(f"environment project {pid}", lambda pid=pid: client.delete_project(project_id=pid))
