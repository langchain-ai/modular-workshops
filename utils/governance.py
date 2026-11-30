"""LLM Gateway governance helpers for Module 6.

* `GatewayAdmin`: org-level calls that need `organization:gateway:manage` (an
  Organization Admin key): agent API keys, data / model-access policies, audit log.
* `gateway_model()` / `call_gateway()`: send model calls through the LLM Gateway.
* `gateway_trace()`: read a Gateway request's trace back (rules fired, stored body).
* `realistic_secrets()`: format-true, random fake credentials, assembled at runtime
  so they match real token shapes but are valid nowhere.
* `SECRET_DETECTORS` + `scan_attachment()` / `read_attachment`: the app-layer half of
  secrets detection, and in-loop scanning of attached files.
"""

from __future__ import annotations

import json
import os
import re
import secrets
import string
import time
import uuid
from datetime import datetime, timedelta, timezone
from typing import Optional

import requests
from langchain_core.tools import tool

from utils.privacy import find_sensitive, redact_text

GATEWAY_URL = os.environ.get("LANGSMITH_GATEWAY_URL", "https://gateway.smith.langchain.com")


def _api() -> str:
    return (os.environ.get("LANGSMITH_ENDPOINT") or "https://api.smith.langchain.com").rstrip("/")


class GatewayAdmin:
    """Organization-level administration (Organization Admin key)."""

    def __init__(self, admin_key: str, workspace_id: str):
        self.workspace_id = workspace_id
        self.headers = {"X-Api-Key": admin_key, "X-Tenant-Id": workspace_id}

    def _req(self, method, path, **kw):
        resp = requests.request(method, _api() + path, headers=self.headers, timeout=60, **kw)
        if not resp.ok:
            raise RuntimeError(f"{method} {path} -> {resp.status_code}: {resp.text[:300]}")
        return resp

    # -- agent keys ---------------------------------------------------------
    def create_agent_key(self, description: str, hours: int = 4) -> dict:
        body = {"description": description, "workspaces": [self.workspace_id],
                "default_workspace_id": self.workspace_id,
                "expires_at": (datetime.now(timezone.utc) + timedelta(hours=hours)).isoformat()}
        return self._req("POST", "/api/v1/api-key", json=body).json()

    def revoke_key(self, key_id: str) -> None:
        self._req("DELETE", f"/api/v1/api-key/{key_id}")

    # -- gateway policies ---------------------------------------------------
    def create_policy(self, name: str, policy_type: str, config: dict, *, api_key_id: str,
                      description: str = "") -> dict:
        body = {"name": name, "description": description or name, "policy_type": policy_type,
                "action": "block", "enabled": True, "config": config,
                "subject_matchers": [{"key": "api_key_id", "value": api_key_id}]}
        return self._req("POST", "/api/v1/platform/gateway-policies", json=body).json()

    def delete_policy(self, policy_id: str) -> None:
        self._req("DELETE", f"/api/v1/platform/gateway-policies/{policy_id}")

    def policies_for_key(self, api_key_id: str) -> list[dict]:
        return [p for p in self._req("GET", "/api/v1/platform/gateway-policies").json()
                if any(m.get("value") == api_key_id for m in p.get("subject_matchers", []))]

    # -- audit log ----------------------------------------------------------
    def audit_events(self, since: datetime, operations: Optional[list[str]] = None, limit: int = 100) -> list[dict]:
        params = {"start_time": since.isoformat(), "end_time": datetime.now(timezone.utc).isoformat(), "limit": limit}
        items = self._req("GET", "/api/v1/audit-logs", params=params).json().get("items", [])
        if operations:
            items = [e for e in items if (e.get("api") or {}).get("operation") in operations]
        return items


def data_policy_config(*, pii: bool = True, secrets: bool = True, custom_pattern: Optional[str] = None,
                       store_content: bool = True) -> dict:
    detect: dict = {"pii": pii, "secrets": secrets}
    if custom_pattern:
        detect["custom"] = [{"pattern": custom_pattern}]
    return {"version": 1, "detect": detect, "trace": {"capture_content": store_content}}


def model_access_config(**providers: list | str) -> dict:
    """model_access_config(anthropic="all", openai=["gpt-4.1-mini"])"""
    out = []
    for provider, models in providers.items():
        if models == "all":
            out.append({"provider": provider, "access": "all"})
        else:
            out.append({"provider": provider, "access": "selected", "allowed_models": list(models)})
    return {"providers": out}


# --------------------------------------------------------------------------- #
# Calling models through the gateway
# --------------------------------------------------------------------------- #

def gateway_model(api_key: str, model: str = "gpt-4.1-mini", headers: Optional[dict] = None, **kw):
    """A LangChain chat model whose calls go through the LLM Gateway with `api_key`."""
    from langchain.chat_models import init_chat_model
    return init_chat_model(model=model, model_provider="openai", base_url=f"{GATEWAY_URL}/openai",
                           api_key=api_key, default_headers=headers or {}, **kw)


def call_gateway(api_key: str, prompt: str, *, model: str = "gpt-4.1-mini", test_id: Optional[str] = None,
                 headers: Optional[dict] = None, max_tokens: int = 16) -> requests.Response:
    h = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json", **(headers or {})}
    if test_id:
        h["X-Gateway-Test-Id"] = test_id
    return requests.post(f"{GATEWAY_URL}/openai/v1/chat/completions", headers=h, timeout=60,
                         json={"model": model, "max_tokens": max_tokens,
                               "messages": [{"role": "user", "content": prompt}]})


def wait_until_ready(api_key: str, attempts: int = 12) -> bool:
    """New keys take a few seconds to propagate to the gateway."""
    for _ in range(attempts):
        if call_gateway(api_key, "Reply with: ready", max_tokens=4).ok:
            return True
        time.sleep(5)
    return False


def gateway_trace(client, test_id: str, since: datetime, timeout: int = 90) -> Optional[dict]:
    """Find the gateway request tagged `X-Gateway-Test-Id: test_id` and summarise it."""
    deadline = time.time() + timeout
    while time.time() < deadline:
        for root in client.list_runs(project_name="gateway", is_root=True, start_time=since, limit=100):
            meta = (root.extra or {}).get("metadata", {})
            if meta.get("gateway.test_id") == test_id:
                runs = list(client.list_runs(project_name="gateway", trace_id=root.trace_id))
                body = "".join(json.dumps(r.inputs or {}) for r in runs if r.run_type == "llm")
                return {"outcome": meta.get("gateway.request.outcome"),
                        "error_reason": meta.get("gateway.request.error_reason"),
                        "api_key_id": meta.get("gateway.api_key_id"),
                        "rules": sorted({r.name.split(":", 1)[1].strip() for r in runs if r.name.startswith("rule:")}),
                        "policies": sorted({r.name.split(":", 1)[1].strip() for r in runs if r.name.startswith("policy:")}),
                        "stored_body": body, "url": client.get_run_url(run=root, project_name="gateway")}
        time.sleep(5)
    return None


def gateway_traces(client, test_id: str, since: datetime, settle: int = 30, timeout: int = 120) -> list[dict]:
    """Every gateway request tagged `test_id` (an agent turn makes one per model call).
    Waits until the count stops growing for `settle` seconds."""
    deadline, last_count, stable_since, roots = time.time() + timeout, -1, time.time(), []
    while time.time() < deadline:
        roots = [r for r in client.list_runs(project_name="gateway", is_root=True, start_time=since, limit=100)
                 if (r.extra or {}).get("metadata", {}).get("gateway.test_id") == test_id]
        if len(roots) != last_count:
            last_count, stable_since = len(roots), time.time()
        elif roots and time.time() - stable_since >= settle:
            break
        time.sleep(5)
    out = []
    for root in sorted(roots, key=lambda r: r.start_time):
        runs = list(client.list_runs(project_name="gateway", trace_id=root.trace_id))
        out.append({"rules": sorted({r.name.split(":", 1)[1].strip() for r in runs if r.name.startswith("rule:")}),
                    "stored_body": "".join(json.dumps(r.inputs or {}) for r in runs if r.run_type == "llm"),
                    "outcome": (root.extra or {}).get("metadata", {}).get("gateway.request.outcome")})
    return out


# --------------------------------------------------------------------------- #
# Fake credentials and the app-layer secrets detectors
# --------------------------------------------------------------------------- #

_ALNUM = string.ascii_letters + string.digits


def _rand(n: int, alphabet: str = _ALNUM) -> str:
    return "".join(secrets.choice(alphabet) for _ in range(n))


def realistic_secrets() -> dict[str, str]:
    """Format-true, random fake credentials. They match real token shapes, so scanners
    anchored to those shapes fire; readable fakes like `sk-DEMO-not-real` prove nothing."""
    return {
        "github_pat": "ghp_" + _rand(36),
        "slack_bot_token": f"xoxb-{_rand(11, string.digits)}-{_rand(13, string.digits)}-{_rand(24)}",
        "openai_api_key": "sk-proj-" + _rand(48) + "T3BlbkFJ" + _rand(48),
        "aws_access_key_id": "AKIA" + _rand(16, string.ascii_uppercase + "234567"),
        "aws_secret_access_key": "aws_secret_access_key = " + _rand(40, _ALNUM + "/+"),
        "connection_string": f"postgres://app_user:{_rand(16)}@db.internal.example:5432/billing",
        "password": "password: " + _rand(14),
    }


SECRET_DETECTORS = {
    "github_pat": re.compile(r"\bghp_[A-Za-z0-9]{36}\b"),
    "slack_bot_token": re.compile(r"\bxox[abp]-[0-9]{10,13}-[0-9]{10,13}-[A-Za-z0-9]{24,}\b"),
    "openai_api_key": re.compile(r"\bsk-(?:proj-)?[A-Za-z0-9_-]{20,}"),
    "aws_access_key_id": re.compile(r"\b(?:AKIA|ASIA)[A-Z2-7]{16}\b"),
    "aws_secret_access_key": re.compile(r"(?i)aws_secret_access_key\s*[:=]\s*[A-Za-z0-9/+=]{40}"),
    "connection_string": re.compile(r"\b[a-z][a-z0-9+.-]*://[^\s:/@]+:[^\s@/]+@[^\s/]+"),
    "password": re.compile(r"(?i)\b(?:password|passwd|pwd)\s*[:=]\s*\S+"),
}


def secret_types(text: str) -> list[str]:
    return [name for name, rx in SECRET_DETECTORS.items() if rx.search(text or "")]


# --------------------------------------------------------------------------- #
# Attachments: by reference, scanned before the model reads them
# --------------------------------------------------------------------------- #

ATTACHMENT_STORE: dict[str, tuple[str, bytes]] = {}


def stage_attachment(filename: str, data: bytes) -> dict:
    """Store the bytes server-side; graph input only ever carries this reference."""
    uri = f"att://{uuid.uuid4().hex[:12]}"
    ATTACHMENT_STORE[uri] = (filename, data)
    return {"filename": filename, "uri": uri}


def scan_attachment(filename: str, data: bytes) -> dict:
    """Extract text, scan it with the shared PII detectors and the secret detectors, decide."""
    text = data.decode("utf-8", errors="replace")
    pii = sorted({m["type"] for m in find_sensitive(text)})
    creds = secret_types(text)
    if creds:
        return {"action": "withheld", "pii": pii, "secrets": creds, "text": ""}
    return {"action": "redacted" if pii else "clean", "pii": pii, "secrets": [], "text": redact_text(text)}


@tool
def read_attachment(uri: str) -> str:
    """Read a file the customer attached, by its att:// reference. Returns scanned, redacted text."""
    from langsmith import traceable

    filename, data = ATTACHMENT_STORE[uri]

    @traceable(name="attachment_scan", run_type="tool")
    def _scan(filename: str, size_bytes: int) -> dict:
        result = scan_attachment(filename, data)
        return {k: v for k, v in result.items() if k != "text"}  # types and counts only, never values

    verdict = _scan(filename, len(data))
    if verdict["action"] == "withheld":
        return (f"{filename} was withheld: it contains credentials ({', '.join(verdict['secrets'])}). "
                "Ask the customer to remove them and re-send.")
    return f"{filename} ({verdict['action']}):\n" + scan_attachment(filename, data)["text"]
