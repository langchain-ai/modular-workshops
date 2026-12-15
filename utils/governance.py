"""LLM Gateway and governance helpers for Module 6.

* `GatewayAdmin`: org-level calls that need `organization:gateway:manage` (an
  Organization Admin key): agent API keys and data / model-access policies.
* `secrets_detection_matrix()` / `provider_view()`: compare what the app saw with
  what the model provider received through the Gateway.
* `role_permissions()`, `sso_and_scim_status()`, `read_audit_log()`: who can do
  what inside LangSmith, and what they did.
* `gateway_model()` / `call_gateway()`: send model calls through the LLM Gateway.
* `gateway_trace()`: read a Gateway request's trace back (rules fired, stored body).
* `realistic_secrets()`: format-true, random fake credentials, assembled at runtime
  so they match real token shapes but are valid nowhere.
* `SECRET_DETECTORS` + `scan_attachment()` / `read_attachment`: the app-layer half of
  secrets detection, and in-loop scanning of attached files.
"""

from __future__ import annotations

import asyncio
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
    """Organization-level administration (Organization Admin key).

    Every key and policy it creates is named `<prefix>-<name>` and recorded, so
    `teardown()` can remove all of it at the end.
    """

    def __init__(self, admin_key: str, workspace_id: str, prefix: str = ""):
        self.workspace_id = workspace_id
        self.prefix = prefix
        self.headers = {"X-Api-Key": admin_key, "X-Tenant-Id": workspace_id}
        self.created: dict[str, list[str]] = {"policies": [], "keys": []}

    def _name(self, name: str) -> str:
        return f"{self.prefix}-{name}" if self.prefix else name

    def _req(self, method, path, **kw):
        resp = requests.request(method, _api() + path, headers=self.headers, timeout=60, **kw)
        if not resp.ok:
            raise RuntimeError(f"{method} {path} -> {resp.status_code}: {resp.text[:300]}")
        return resp

    def teardown(self) -> None:
        for pid in list(self.created["policies"]):
            try:
                self.delete_policy(pid)
                print("deleted Gateway policy", pid)
            except Exception as e:
                print("could not delete policy", pid, str(e)[:80])
        for key_id in list(self.created["keys"]):
            try:
                self.revoke_key(key_id)
                print("revoked agent key", key_id)
            except Exception as e:
                print("could not revoke key", key_id, str(e)[:80])

    # -- agent keys ---------------------------------------------------------
    def create_agent_key(self, label: str, hours: int = 4) -> dict:
        """A short-lived workspace key for one agent. Returns the record, including `key` (the secret)."""
        body = {"description": self._name(label), "workspaces": [self.workspace_id],
                "default_workspace_id": self.workspace_id,
                "expires_at": (datetime.now(timezone.utc) + timedelta(hours=hours)).isoformat()}
        record = self._req("POST", "/api/v1/api-key", json=body).json()
        self.created["keys"].append(record["id"])
        print(f"Created agent key {record['short_key']} for '{label}' (expires in {hours}h)")
        return record

    def revoke_key(self, key_id: str) -> None:
        self._req("DELETE", f"/api/v1/api-key/{key_id}")
        if key_id in self.created["keys"]:
            self.created["keys"].remove(key_id)

    # -- gateway policies ---------------------------------------------------
    def create_policy(self, name: str, policy_type: str, config: dict, *, api_key_id: str,
                      description: str = "") -> dict:
        body = {"name": self._name(name), "description": description or name, "policy_type": policy_type,
                "action": "block", "enabled": True, "config": config,
                "subject_matchers": [{"key": "api_key_id", "value": api_key_id}]}
        policy = self._req("POST", "/api/v1/platform/gateway-policies", json=body).json()
        self.created["policies"].append(policy["id"])
        return policy

    def create_data_policy(self, name: str, config: dict, *, api_key_id: str) -> dict:
        """A data ("guard") policy. Orgs without the PII entitlement can still redact secrets and custom
        patterns, so if PII redaction is refused, retry without it."""
        try:
            return self.create_policy(name, "guard", config, api_key_id=api_key_id)
        except RuntimeError:
            print("PII redaction isn't enabled for this org, so the policy uses secrets + the custom pattern.")
            config = {**config, "detect": {**config["detect"], "pii": False}}
            return self.create_policy(name, "guard", config, api_key_id=api_key_id)

    def delete_policy(self, policy_id: str) -> None:
        self._req("DELETE", f"/api/v1/platform/gateway-policies/{policy_id}")
        if policy_id in self.created["policies"]:
            self.created["policies"].remove(policy_id)

    def policies_for_key(self, api_key_id: str) -> list[dict]:
        return [p for p in self._req("GET", "/api/v1/platform/gateway-policies").json()
                if any(m.get("value") == api_key_id for m in p.get("subject_matchers", []))]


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


def wait_until_rejected(api_key: str, timeout: int = 120) -> float:
    """After a key is revoked, call the Gateway until it refuses the key. Returns the seconds it took."""
    start = time.time()
    while time.time() - start < timeout and call_gateway(api_key, "Say ok.").ok:
        time.sleep(1)
    return time.time() - start


def wait_until_ready(api_key: str, attempts: int = 12) -> bool:
    """New keys take a few seconds to propagate to the gateway."""
    for _ in range(attempts):
        if call_gateway(api_key, "Reply with: ready", max_tokens=4).ok:
            return True
        time.sleep(5)
    return False


async def _gateway_roots(client, project_id: str, test_id: str, since: datetime):
    page = await client.runs.query(
        project_ids=[project_id], is_root=True, min_start_time=since, page_size=100,
        selects=["ID", "TRACE_ID", "START_TIME", "METADATA"],
    )
    return [run for run in page.items if (run.metadata or {}).get("gateway.test_id") == test_id]


async def _gateway_spans(client, project_id: str, trace_id: str, since: datetime):
    return [run async for run in client.runs.query(
        project_ids=[project_id], trace_id=trace_id, min_start_time=since,
        selects=["ID", "NAME", "RUN_TYPE", "INPUTS"],
    )]


async def gateway_trace(client, test_id: str, since: datetime, timeout: int = 90) -> Optional[dict]:
    """Find the gateway request tagged `X-Gateway-Test-Id: test_id` and summarise it."""
    project_id = str((await client.aread_project(project_name="gateway")).id)
    deadline = time.time() + timeout
    while time.time() < deadline:
        roots = await _gateway_roots(client, project_id, test_id, since)
        if roots:
            root = roots[0]
            meta = root.metadata or {}
            runs = await _gateway_spans(client, project_id, root.trace_id, since)
            link = await client.runs.get_url(root.id, project_id=project_id, trace_id=root.trace_id)
            body = "".join(json.dumps(r.inputs or {}) for r in runs if r.run_type == "LLM")
            return {"outcome": meta.get("gateway.request.outcome"),
                    "error_reason": meta.get("gateway.request.error_reason"),
                    "api_key_id": meta.get("gateway.api_key_id"),
                    "rules": sorted({r.name.split(":", 1)[1].strip() for r in runs if r.name.startswith("rule:")}),
                    "policies": sorted({r.name.split(":", 1)[1].strip() for r in runs if r.name.startswith("policy:")}),
                    "stored_body": body, "url": link.url}
        await asyncio.sleep(5)
    return None


async def gateway_traces(client, test_id: str, since: datetime, settle: int = 30, timeout: int = 120) -> list[dict]:
    """Every gateway request tagged `test_id` (an agent turn makes one per model call).
    Waits until the count stops growing for `settle` seconds."""
    project_id = str((await client.aread_project(project_name="gateway")).id)
    deadline, last_count, stable_since, roots = time.time() + timeout, -1, time.time(), []
    while time.time() < deadline:
        roots = await _gateway_roots(client, project_id, test_id, since)
        if len(roots) != last_count:
            last_count, stable_since = len(roots), time.time()
        elif roots and time.time() - stable_since >= settle:
            break
        await asyncio.sleep(5)
    out = []
    for root in sorted(roots, key=lambda r: r.start_time):
        runs = await _gateway_spans(client, project_id, root.trace_id, since)
        out.append({"rules": sorted({r.name.split(":", 1)[1].strip() for r in runs if r.name.startswith("rule:")}),
                    "stored_body": "".join(json.dumps(r.inputs or {}) for r in runs if r.run_type == "LLM"),
                    "outcome": (root.metadata or {}).get("gateway.request.outcome")})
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


def secret_values(text: str) -> list[str]:
    return [m.group(0) for rx in SECRET_DETECTORS.values() for m in rx.finditer(text or "")]


def secret_types(text: str) -> list[str]:
    return [name for name, rx in SECRET_DETECTORS.items() if rx.search(text or "")]


# --------------------------------------------------------------------------- #
# Attachments: by reference, scanned before the model reads them
# --------------------------------------------------------------------------- #

ATTACHMENT_STORE: dict[str, tuple[str, bytes]] = {}

ATTACHMENT_PROMPT = ("You are a support agent. Read every attachment the customer references with read_attachment, "
                     "then summarise what you found. Never repeat identifiers.")


def sample_attachments(fakes: dict[str, str]) -> dict[str, bytes]:
    """Two synthetic customer files: a receipt with a card number and email, and a log with a credential."""
    return {
        "receipt.csv": b"item,detail\nplan,Business Pro (annual)\npaid with,4111 1111 1111 1111\n"
                       b"email,jordan.lee@example.com\n",
        "app_logs.txt": ("ERROR sync failed\nconfig: " + fakes["connection_string"] + "\n").encode(),
    }


def attachment_message(refs: list[dict]) -> str:
    """The customer's message: it names each attachment by its reference, never its contents."""
    return "I attached my receipt and the app logs: " + ", ".join(f"{r['filename']} ({r['uri']})" for r in refs)


async def check_attachment_trace(client, project: str, demo_id: str, files: dict[str, bytes]) -> None:
    """Print each file's `attachment_scan` result, then whether any raw value from the files is in the trace."""
    from utils.privacy import read_root_run

    root = await read_root_run(client, project, demo_id)
    if root is None:
        print("Trace not stored yet. Re-run this cell in a few seconds.")
        return
    runs = [run async for run in client.runs.query(
        project_ids=[root.project_id], trace_id=root.trace_id,
        selects=["ID", "NAME", "INPUTS", "OUTPUTS"],
    )]
    for r in runs:
        if r.name == "attachment_scan":
            print(f"  {r.inputs.get('filename'):14s} -> {r.outputs}")
    stored = json.dumps([[r.inputs, r.outputs] for r in runs], default=str)
    raw = [m["value"] for data in files.values() for m in find_sensitive(data.decode())]
    raw += [v for v in secret_values(b"\n".join(files.values()).decode())]
    leaked = [v[:14] + "…" for v in raw if v in stored]
    print("\nRaw values anywhere in the stored trace:", leaked or "none")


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


# --------------------------------------------------------------------------- #
# What the provider received (Gateway traces)
# --------------------------------------------------------------------------- #

async def provider_view(client, test_id: str, since: datetime, app_side: list[str]) -> dict:
    """Compare raw values the app sent with what the Gateway stored for one agent turn.

    `app_side` is the list of raw sensitive values in the app's own model inputs.
    """
    traces = await gateway_traces(client, test_id, since)
    sent = "".join(t["stored_body"] for t in traces)
    return {
        "requests": len(traces),
        "rules_fired": sorted({r for t in traces for r in t["rules"]}),
        "placeholders": sorted(set(re.findall(r"\[SAFE_TO_USE:([A-Z_]+)_", sent))),
        "reached_provider": [s for s in app_side if s in sent],
        "stopped_at_gateway": [s for s in app_side if s not in sent],
    }


async def secrets_detection_matrix(client, api_key: str, fakes: dict[str, str], tag: str, since: datetime) -> list[dict]:
    """Send each fake credential through the Gateway, then report which layer caught it.

    Returns one row per credential: whether the app-layer detectors caught it, and whether
    the Gateway redacted it before the provider saw it (with the rule that fired).
    """
    for name, value in fakes.items():
        call_gateway(api_key, f"Here's the config line from my error log, reply 'ok': {value}",
                     test_id=f"{tag}-sec-{name}")
    rows = []
    for name, value in fakes.items():
        t = await gateway_trace(client, f"{tag}-sec-{name}", since)
        raw = value.split()[-1]
        gateway = "no trace" if t is None else ("LEAKED" if raw in t["stored_body"] else "redacted")
        rows.append({"credential": name, "app_layer": "caught" if name in secret_types(value) else "MISSED",
                     "gateway": gateway, "rules": t["rules"] if t else []})
    return rows


# --------------------------------------------------------------------------- #
# Access control inside LangSmith, and the audit log
# --------------------------------------------------------------------------- #

def _get(api_key: str, workspace_id: str, path: str, **params):
    resp = requests.get(_api() + path, headers={"X-Api-Key": api_key, "X-Tenant-Id": workspace_id},
                        params=params or None, timeout=60)
    if not resp.ok:
        raise RuntimeError(f"GET {path} -> {resp.status_code}: {resp.text[:200]}")
    return resp.json()


TOOL_AND_MODEL_PERMISSIONS = ("mcp-servers", "gateway", "workspaces:credentials")


def print_secrets_matrix(rows: list[dict]) -> None:
    print(f"{'credential':24s} {'app layer':10s} {'gateway':10s} rules")
    for row in rows:
        print(f"{row['credential']:24s} {row['app_layer']:10s} {row['gateway']:10s} {row['rules']}")


def role_permissions(api_key: str, workspace_id: str) -> list[dict]:
    """Each organization role and the tool and model permissions it carries."""
    rows = []
    for r in _get(api_key, workspace_id, "/api/v1/orgs/current/roles"):
        perms = sorted(p for p in (r.get("permissions") or []) if p.startswith(TOOL_AND_MODEL_PERMISSIONS))
        if perms:
            rows.append({"role": r.get("display_name") or r["name"], "scope": r.get("access_scope", ""),
                         "permissions": perms})
    return rows


def sso_and_scim_status(api_key: str, workspace_id: str) -> dict:
    """How many SSO providers and SCIM tokens are configured (needs an Organization Admin)."""
    out = {}
    for label, path in (("sso_providers", "/api/v1/orgs/current/sso-settings"),
                        ("scim_tokens", "/api/v1/platform/orgs/current/scim/tokens")):
        try:
            out[label] = len(_get(api_key, workspace_id, path))
        except RuntimeError as e:
            out[label] = f"needs an Organization Admin ({str(e)[:50]})"
    return out


def print_role_permissions(api_key: str, workspace_id: str) -> None:
    """Each role's tool and model permissions, then how many SSO providers and SCIM tokens exist."""
    print(f"{'role':22s} {'scope':12s} tool and model permissions")
    for row in role_permissions(api_key, workspace_id):
        print(f"{row['role'][:22]:22s} {row['scope']:12s} {', '.join(row['permissions'])}")
    print("\n", sso_and_scim_status(api_key, workspace_id))


# Key, policy, and tool operations worth watching in the audit log.
AUDIT_OPERATIONS = {"create_api_key", "delete_api_key", "create_gateway_policy", "update_gateway_policy",
                    "delete_gateway_policy", "create_agent_policy", "update_agent_policy", "delete_agent_policy",
                    "update_mcp_gateway", "invoke_mcp_gateway"}


def print_audit_log(api_key: str, workspace_id: str, since: datetime, operations: set[str] = AUDIT_OPERATIONS,
                    limit: int = 12) -> None:
    """Print recent key, policy, and tool events from the audit log (newest first)."""
    try:
        events = read_audit_log(api_key, workspace_id, since, operations)
    except RuntimeError as e:
        print("The audit log needs an Organization Admin or Operator key on an Enterprise plan:", str(e)[:100])
        return
    print(f"{len(events)} key, policy, and tool events since {since:%Y-%m-%d %H:%M} UTC (newest first)")
    for e in events[:limit]:
        print(f"  {e['when']}  {e['operation']:24s} {e['status']:8s} by key {e['api_key']}… user {e['user']}…")
    print("\nNew events can take a while to appear. Re-run this cell later to see this session's changes.")


def read_audit_log(api_key: str, workspace_id: str, since: datetime, operations: set[str],
                   limit: int = 100) -> list[dict]:
    """Audit events since `since` whose operation is in `operations`, newest first.

    Needs an Organization Admin or Operator key on an Enterprise plan.
    """
    items = _get(api_key, workspace_id, "/api/v1/audit-logs", start_time=since.isoformat(),
                 end_time=datetime.now(timezone.utc).isoformat(), limit=limit).get("items", [])
    rows = []
    for e in sorted(items, key=lambda e: -e["time"]):
        op = (e.get("api") or {}).get("operation", "")
        if op in operations or "gateway-polic" in json.dumps(e.get("http_request", {})):
            raw = (e.get("unmapped") or {}).get("original_audit_log", {})
            rows.append({"when": datetime.fromtimestamp(e["time"], tz=timezone.utc).strftime("%m-%d %H:%M"),
                         "operation": op, "status": e.get("status", ""),
                         "api_key": str(raw.get("api_key_id") or "")[:8],
                         "user": str(raw.get("ls_user_id") or "")[:8]})
    return rows


def tls_versions(hosts=("api.smith.langchain.com", "gateway.smith.langchain.com")) -> dict:
    """The TLS version and cipher each LangSmith host negotiates."""
    import socket
    import ssl

    ctx, out = ssl.create_default_context(), {}
    for host in hosts:
        with socket.create_connection((host, 443), timeout=10) as sock, \
                ctx.wrap_socket(sock, server_hostname=host) as tls:
            out[host] = f"{tls.version()} {tls.cipher()[0]}"
    return out
