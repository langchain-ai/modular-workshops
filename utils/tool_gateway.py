"""LangSmith Tool Gateway helpers (Module 5, and the kill-switch drill in Module 6).

Two halves:

* `ToolGatewayAdmin` wraps the management API (servers, tool kits, policies,
  service keys). Creating kits and policies needs a *personal access token*
  (`lsv2_pt_...`) from a Workspace Admin; a service key can't.
* `GatewayCaller` / `kit_tools()` call tools over MCP protocol `2026-07-28`, the
  version that carries Tool Gateway's interactive prompts inside the MCP response:
  approval forms (a policy asks a person to confirm a call) and sign-in links (the
  caller hasn't connected their account yet). Standard MCP clients on older
  protocol versions get HTTP errors instead (`403` / `428`), which fail closed.

`kit_tools()` turns a kit into LangChain tools for any LangChain / LangGraph /
Deep Agents agent. Approval prompts become a LangGraph `interrupt()` so a person
answers them; blocks and sign-in links come back as readable tool results; and
every call forwards the agent's tracing headers so it nests under the agent's
trace in LangSmith.

The bottom of the file has small notebook helpers: reading Gateway runs back from
a trace, and running an agent turn that may stop for approval.
"""

from __future__ import annotations

import os
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Optional

import requests
from langchain_core.tools import StructuredTool

PROTOCOL = "2026-07-28"
BUILTIN_SERVERS = {"parallel", "base", "outlook"}


def api_url() -> str:
    return (os.environ.get("LANGSMITH_ENDPOINT") or "https://api.smith.langchain.com").rstrip("/")


def me_kit_url() -> str:
    """The `me` kit: every tool the caller can reach, whatever kit it was given."""
    return f"{api_url()}/v1/managed-tools/kits/me/mcp"


def kit_tool(server: str, tool_name: str) -> dict:
    """One entry in a kit's tool list. `server` is a built-in key (`parallel`, `outlook`, ...) or a server id."""
    if server in BUILTIN_SERVERS:
        return {"builtin_server_key": server, "tool_name": tool_name}
    return {"server_id": server, "tool_name": tool_name}


def _raise(resp: requests.Response) -> requests.Response:
    if not resp.ok:
        raise RuntimeError(f"{resp.request.method} {resp.url} -> {resp.status_code}: {resp.text[:400]}")
    return resp


# --------------------------------------------------------------------------- #
# Management API
# --------------------------------------------------------------------------- #

class ToolGatewayAdmin:
    """Management calls, authenticated as a person (personal access token).

    With a `prefix`, every server, kit, policy, and key this object creates is named
    `<prefix>-<name>`. Everything it creates is recorded so `teardown()` can delete it.
    """

    def __init__(self, api_key: str, workspace_id: str, prefix: str = ""):
        self.workspace_id = workspace_id
        self.prefix = prefix
        self.headers = {"X-Api-Key": api_key, "X-Tenant-Id": workspace_id}
        self.created: dict[str, list[str]] = {"policies": [], "kits": [], "servers": [], "keys": []}

    def _name(self, name: str) -> str:
        return f"{self.prefix}-{name}" if self.prefix else name

    def _req(self, method: str, path: str, **kwargs) -> requests.Response:
        return _raise(requests.request(method, api_url() + path, headers=self.headers, timeout=60, **kwargs))

    def teardown(self) -> None:
        """Delete everything this admin created: policies, kits, servers, then service keys."""
        steps = [("policies", "policy", self.delete_policy), ("kits", "kit", self.delete_kit),
                 ("servers", "server", self.delete_server), ("keys", "service key", self.revoke_service_key)]
        for kind, label, delete in steps:
            for rid in list(self.created[kind]):
                try:
                    delete(rid)
                    print(f"deleted {label} {rid}")
                except Exception as e:
                    print(f"could not delete {label} {rid}: {str(e)[:80]}")
                if rid in self.created[kind]:
                    self.created[kind].remove(rid)

    # -- who am I -----------------------------------------------------------
    def me(self) -> dict:
        """The workspace member behind this personal access token."""
        try:
            methods = self._req("GET", "/api/v1/orgs/current/user/login-methods").json()
        except RuntimeError:
            methods = []
        ls_user_id = methods[0]["ls_user_id"] if methods else None
        members = self._req("GET", "/api/v1/workspaces/current/members/active").json()
        match = [m for m in members if ls_user_id and m.get("ls_user_id") == ls_user_id]
        if not match:
            raise RuntimeError("LANGSMITH_API_KEY must be a personal access token (lsv2_pt_...).")
        return match[0]

    # -- servers ------------------------------------------------------------
    def list_servers(self) -> list[dict]:
        return self._req("GET", "/v1/managed-tools/servers").json()["items"]

    def add_server(self, name: str, url: str, connection: dict, scope: str = "personal") -> dict:
        body = {"name": self._name(name), "upstream_url": url, "scope": scope, "connection": connection}
        server = self._req("POST", "/v1/managed-tools/servers", json=body).json()
        self.created["servers"].append(server["id"])
        return server

    def find_or_add_server(self, name: str, url: str, connection: dict, scope: str = "workspace") -> dict:
        """Server URLs are unique per workspace, so reuse the server if a teammate already registered it."""
        existing = next((s for s in self.list_servers() if s.get("upstream_url") == url), None)
        return existing or self.add_server(name, url, connection, scope=scope)

    def delete_server(self, server_id: str) -> None:
        self._req("DELETE", f"/v1/managed-tools/servers/{server_id}")

    def set_server_enabled(self, server_id: str, enabled: bool) -> dict:
        """Workspace-wide on/off switch for a built-in or personal server (admins only)."""
        return self._req("PATCH", f"/v1/managed-tools/servers/{server_id}", json={"enabled": enabled}).json()

    # -- tool kits ----------------------------------------------------------
    def create_kit(self, name: str, tools: list[dict], scope: str = "workspace", description: str = "") -> dict:
        body = {"name": self._name(name), "scope": scope, "tools": tools, "description": description}
        kit = self._req("POST", "/v1/managed-tools/kits", json=body).json()
        self.created["kits"].append(kit["id"])
        return kit

    def get_kit(self, kit_id: str) -> dict:
        return self._req("GET", f"/v1/managed-tools/kits/{kit_id}").json()

    def set_kit_tools(self, kit_id: str, tools: list[dict]) -> dict:
        result = self._req("PATCH", f"/v1/managed-tools/kits/{kit_id}", json={"tools": tools}).json()
        time.sleep(2)
        return result

    def delete_kit(self, kit_id: str) -> None:
        self._req("DELETE", f"/v1/managed-tools/kits/{kit_id}")

    def kit_mcp_url(self, kit_id: str) -> str:
        return f"{api_url()}/v1/managed-tools/kits/{kit_id}/mcp"

    # -- policies -----------------------------------------------------------
    def create_policy(self, name: str, effect: str, principals: list[dict], actions: list[str],
                      description: str = "", workspace_only: bool = True) -> dict:
        """`effect` is "FORBID" or "REQUIRE_APPROVAL". Scoped to this workspace by default.

        New policies take a few seconds to apply, so this waits briefly before returning.
        """
        body = {"name": self._name(name), "description": description or name, "effect": effect,
                "scope": {"principals": principals, "actions": actions}}
        if workspace_only:
            body["workspace_id"] = self.workspace_id
        policy = self._req("POST", "/v1/agent-policies", json=body).json()
        self.created["policies"].append(policy["id"])
        time.sleep(3)
        return policy

    def set_policy_enabled(self, policy_id: str, enabled: bool) -> dict:
        result = self._req("PATCH", f"/v1/agent-policies/{policy_id}", json={"is_enabled": enabled}).json()
        time.sleep(3)
        return result

    def delete_policy(self, policy_id: str) -> None:
        self._req("DELETE", f"/v1/agent-policies/{policy_id}")

    # -- service keys (the backend's own credential) -------------------------
    def create_service_key(self, label: str, hours: int = 4) -> dict:
        """A workspace service key that expires on its own. Returns the record, including `key` (the secret).

        New keys take a few seconds to work everywhere, so this waits briefly before returning.
        """
        body = {"description": self._name(label), "workspaces": [self.workspace_id],
                "default_workspace_id": self.workspace_id,
                "expires_at": (datetime.now(timezone.utc) + timedelta(hours=hours)).isoformat()}
        record = self._req("POST", "/api/v1/api-key", json=body).json()
        self.created["keys"].append(record["id"])
        print(f"Created service key {record['short_key']} for '{label}' (expires in {hours}h)")
        time.sleep(5)
        return record

    def revoke_service_key(self, key_id: str) -> None:
        self._req("DELETE", f"/api/v1/api-key/{key_id}")
        if key_id in self.created["keys"]:
            self.created["keys"].remove(key_id)

    def tool_call_traces_enabled(self) -> bool:
        """Whether Tools → Usage → Record tool call traces is on for this workspace."""
        info = self._req("GET", "/v1/platform/workspaces/current/info").json()
        return bool((info.get("config") or {}).get("tool_gateway_traces_enabled"))


# --------------------------------------------------------------------------- #
# MCP calls (protocol 2026-07-28)
# --------------------------------------------------------------------------- #

@dataclass
class Outcome:
    """The result of one tool call, normalised for humans and agents."""
    status: str                 # ok | tool_error | blocked | needs_approval | declined | needs_sign_in | error
    http_status: int
    text: str
    sign_in_url: Optional[str] = None
    raw: dict = field(default_factory=dict)

    def __str__(self) -> str:
        return f"{self.status} ({self.http_status}): {self.text[:160]}"


class GatewayCaller:
    """Calls one Tool Gateway MCP endpoint (a kit, the `me` kit, or a server) as one identity.

    Exactly one identity per caller: a personal access token alone (acts as you), or a service
    key plus `identity="provider:user-id"` (acts as that end user), or a service key plus
    `profile=<profile-id>` (shared credentials for unattended agents).
    """

    def __init__(self, mcp_url: str, api_key: str, workspace_id: str, *,
                 identity: Optional[str] = None, profile: Optional[str] = None):
        if identity and profile:
            raise ValueError("A call acts as one identity: pass identity or profile, not both.")
        self.mcp_url = mcp_url
        self.headers = {"X-Api-Key": api_key, "X-Tenant-Id": workspace_id,
                        "Content-Type": "application/json",
                        "Accept": "application/json, text/event-stream",
                        "MCP-Protocol-Version": PROTOCOL}
        if identity:
            self.headers["X-LangSmith-Identity"] = identity
        if profile:
            self.headers["X-LangSmith-Profile"] = profile

    def _post(self, method: str, params: dict, name: Optional[str] = None,
              extra_headers: Optional[dict] = None) -> requests.Response:
        headers = {**self.headers, "Mcp-Method": method, **(extra_headers or {})}
        if name:
            headers["Mcp-Name"] = name
        params = {**params, "_meta": {"io.modelcontextprotocol/protocolVersion": PROTOCOL,
                                      "io.modelcontextprotocol/clientCapabilities":
                                          {"elicitation": {"form": {}, "url": {}}}}}
        return requests.post(self.mcp_url, headers=headers, timeout=90,
                             json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params})

    def list_tools(self) -> tuple[list[dict], Any]:
        """Returns (tools, problem). `problem` is None, or an Outcome explaining why listing failed."""
        resp = self._post("tools/list", {})
        if not resp.ok:
            return [], _http_outcome(resp)
        return resp.json()["result"]["tools"], None

    def call_tool(self, name: str, arguments: dict, *,
                  approve: Optional[Callable[[dict], str]] = None,
                  extra_headers: Optional[dict] = None) -> Outcome:
        """Call a tool. If a policy asks for approval, `approve(request) -> "accept" | "decline"` decides;
        with no `approve`, the call is reported as needing approval and does not run."""
        params = {"name": name, "arguments": arguments}
        resp = self._post("tools/call", params, name, extra_headers)
        if not resp.ok:
            return _http_outcome(resp)
        result = resp.json().get("result", {})
        if result.get("resultType") == "input_required":
            requests_ = result.get("inputRequests", {})
            url_req = next((r for r in requests_.values() if r.get("params", {}).get("mode") == "url"), None)
            if url_req:
                p = url_req["params"]
                return Outcome("needs_sign_in", 200, p.get("message", "Sign in to continue"), p.get("url"), result)
            form_id, form = next(iter(requests_.items()))
            request = {"id": form_id, "message": form["params"].get("message", ""), "tool": name,
                       "arguments": arguments}
            if approve is None:
                return Outcome("needs_approval", 200, request["message"], raw=result)
            decision = approve(request)
            action = "accept" if str(decision).lower() in ("accept", "approve", "y", "yes") else "decline"
            answer = {"action": action, "content": {}} if action == "accept" else {"action": "decline"}
            resp = self._post("tools/call", {**params, "inputResponses": {form_id: answer}}, name, extra_headers)
            if not resp.ok:
                return _http_outcome(resp)
            result = resp.json().get("result", {})
            if action == "decline":
                return Outcome("declined", 200, _content_text(result), raw=result)
        text = _content_text(result)
        return Outcome("tool_error" if result.get("isError") else "ok", 200, text, raw=result)


def _content_text(result: dict) -> str:
    return "\n".join(c.get("text", "") for c in result.get("content", []) if c.get("type") == "text")


def _http_outcome(resp: requests.Response) -> Outcome:
    try:
        body = resp.json()
    except ValueError:
        body = {"detail": resp.text}
    if not isinstance(body, dict):
        body = {"detail": str(body)}
    error = body.get("error")
    detail = body.get("detail") or (error.get("message") if isinstance(error, dict) else error)
    if resp.status_code == 428:
        creds = body.get("credentials") or [body]
        url = creds[0].get("verification_url")
        names = ", ".join(c.get("display_name", "?") for c in creds)
        return Outcome("needs_sign_in", 428, f"Connect {names} to continue", url, body)
    if resp.status_code == 403 and body.get("code") == "tool_call_blocked":
        return Outcome("blocked", 403, detail or "Blocked by policy", raw=body)
    if resp.status_code == 403 and body.get("code") == "tool_call_requires_approval":
        return Outcome("needs_approval", 403, detail or "Approval required", raw=body)
    return Outcome("error", resp.status_code, str(detail or body)[:400], raw=body)


# --------------------------------------------------------------------------- #
# LangChain tools for an agent
# --------------------------------------------------------------------------- #

def _trace_headers() -> dict:
    """Distributed-tracing headers for the current run, so the Gateway nests its run under it."""
    try:
        from langsmith.run_helpers import get_current_run_tree
        run = get_current_run_tree()
        return run.to_headers() if run else {}
    except Exception:
        return {}


async def forward_trace_headers(request, handler):
    """A `langchain-mcp-adapters` tool interceptor: send the current run's tracing headers with each
    MCP call, so the Gateway's own run nests under the agent's trace in LangSmith."""
    headers = _trace_headers()
    if headers:
        request = request.override(headers={**(request.headers or {}), **headers})
    return await handler(request)


def _interrupt_approval(request: dict) -> str:
    """Pause the graph and let a person answer. Resume with Command(resume="accept"|"decline")."""
    from langgraph.types import interrupt
    return interrupt({"type": "tool_gateway_approval", **request})


def kit_tools(caller: GatewayCaller, approval: Optional[Callable[[dict], str]] = _interrupt_approval,
              include: Optional[Callable[[str], bool]] = None) -> list[StructuredTool]:
    """LangChain tools for every tool the caller can list on its endpoint.

    `approval` answers policy approval prompts (default: a LangGraph interrupt, so a person decides;
    needs a checkpointer on the agent). Blocks and sign-in links are returned to the model as text.
    """
    listed, problem = caller.list_tools()
    if problem:
        raise RuntimeError(f"Could not list tools: {problem}")
    tools = []
    for spec in listed:
        if include and not include(spec["name"]):
            continue

        def run(_name=spec["name"], **kwargs) -> str:
            out = caller.call_tool(_name, kwargs, approve=approval, extra_headers=_trace_headers())
            if out.status == "ok":
                return out.text
            if out.status == "needs_sign_in":
                return f"NEEDS_SIGN_IN: the user must connect their account first: {out.sign_in_url}"
            if out.status == "blocked":
                return f"BLOCKED_BY_POLICY: {out.text}"
            if out.status == "declined":
                return f"DECLINED: {out.text}"
            return f"{out.status.upper()}: {out.text}"

        tools.append(StructuredTool.from_function(
            func=run, name=spec["name"], description=(spec.get("description") or spec["name"])[:1024],
            args_schema=spec.get("inputSchema") or {"type": "object", "properties": {}}))
    return tools


# --------------------------------------------------------------------------- #
# Kill switch drill (Module 6)
# --------------------------------------------------------------------------- #

class KillSwitchDrill:
    """A small kit (web search + URL fetch) and a service key to practice kill switches on.

    `probe()` makes one web search call through the kit and returns the outcome status.
    """

    SEARCH = "langsmith_parallel_parallel_web_search"

    def __init__(self, admin: ToolGatewayAdmin, workspace_id: str):
        self.tools = [kit_tool("parallel", "parallel_web_search"), kit_tool("base", "read_url_content")]
        self.kit = admin.create_kit("incident-drill", self.tools, description="Module 6: kill switch drill")
        self.key = admin.create_service_key("incident-drill")
        self.caller = GatewayCaller(admin.kit_mcp_url(self.kit["id"]), self.key["key"], workspace_id,
                                    identity="acme-idp:incident-drill")

    def probe(self) -> str:
        return self.caller.call_tool(self.SEARCH, {"search_queries": ["LangSmith"]}).status

    def wait_until_refused(self, timeout: int = 60) -> tuple[str, float]:
        """After revoking the key, probe until calls fail. Returns (status, seconds it took)."""
        start = time.time()
        while (status := self.probe()) != "error" and time.time() - start < timeout:
            time.sleep(2)
        return status, time.time() - start


# --------------------------------------------------------------------------- #
# Notebook helpers
# --------------------------------------------------------------------------- #

def run_with_approvals(agent, message: str, thread_id: str, metadata: Optional[dict] = None) -> dict:
    """Run one agent turn. Each time a policy asks for approval, ask the person at the keyboard
    (or use $WORKSHOP_AUTO_DECISION), then resume the agent with their answer."""
    from langgraph.types import Command

    config = {"configurable": {"thread_id": thread_id}, "metadata": metadata or {}}
    result = agent.invoke({"messages": [{"role": "user", "content": message}]}, config)
    while result.get("__interrupt__"):
        request = result["__interrupt__"][0].value
        print(f"\n--- approval requested ---\n{request['message']}\n")
        answer = os.environ.get("WORKSHOP_AUTO_DECISION") or input("Approve this tool call? [y/N] ")
        decision = "accept" if answer.strip().lower() in ("y", "yes", "accept") else "decline"
        print("Decision:", decision)
        result = agent.invoke(Command(resume=decision), config)
    return result


async def show_gateway_runs(client, project: str, demo_id: str, timeout: int = 90) -> None:
    """Print the tool runs in the trace tagged `demo_id`, with each Tool Gateway run's metadata.

    The Gateway's own runs arrive a little after the agent's, so this polls until they appear.
    """
    import asyncio

    from langchain_core.tracers.langchain import wait_for_all_tracers

    wait_for_all_tracers()
    project_id = str((await client.aread_project(project_name=project)).id)
    flt = f'and(eq(metadata_key, "demo_id"), eq(metadata_value, "{demo_id}"))'
    deadline, runs = time.time() + timeout, []
    while time.time() < deadline:
        roots = await client.runs.query(
            project_ids=[project_id], is_root=True, filter=flt, page_size=1,
            selects=["ID", "TRACE_ID"],
        )
        if roots.items:
            runs = [run async for run in client.runs.query(
                project_ids=[project_id], trace_id=roots.items[0].trace_id,
                selects=["ID", "NAME", "RUN_TYPE", "START_TIME", "METADATA"],
            )]
            runs.sort(key=lambda r: r.start_time)
            if any(r.name.startswith("Tool Gateway") for r in runs):
                break
        await asyncio.sleep(5)
    for r in runs:
        meta = {k.replace("ls_tool_gateway_", ""): v for k, v in (r.metadata or {}).items()
                if k.startswith("ls_tool_gateway_")}
        if r.run_type == "TOOL" or meta:
            print(f"{(r.run_type or '').lower():5s} {r.name[:45]:45s} {meta or ''}")
    if not any(r.name.startswith("Tool Gateway") for r in runs):
        print("\n(No `Tool Gateway:` run yet. They can take a few minutes, so re-run this cell. If they never "
              "appear, turn on Tools → Usage → Record tool call traces.)")
