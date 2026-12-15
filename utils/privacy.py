"""Data protection controls for Module 6.

Module 6 follows one request through the system and adds a control in each part. This file holds the two controls that run in your own process:

  Part 3 — PII middleware (``build_pii_middleware``)
      Runs inside the agent loop. Scrubs the user's message, the model's output,
      AND tool results (the most commonly missed switch) before the model sees
      them. A support agent never needs a customer's email, card number, or date
      of birth to resolve a ticket, so the model should never see them.

  Part 4 — LangSmith LLM Gateway
      Network-level redaction, configured in ``utils/governance.py``. Not here.

  Part 5 — LangSmith SDK trace masking (``build_tracing_client`` /
      ``install_trace_masking``)
      Runs in-process right before traces are sent. Catches what the middleware
      can't: the raw input recorded on the root run, raw model output before
      ``after_model`` rewrites it, and any code path outside the agent.

The middleware and trace masking share ONE set of detectors (``DETECTORS``), so a
pattern added here is enforced everywhere.

The bottom of the file has notebook helpers: ``ModelInputRecorder`` (what did the
model actually see?), ``run_and_record``, ``show_conversation``, ``read_root_run``.
"""

from __future__ import annotations

import re
from collections.abc import Callable

from langchain.agents.middleware.pii import (
    PIIMatch,
    PIIMiddleware,
    detect_credit_card,
    detect_email,
    detect_ip,
)
from langchain_core.callbacks import BaseCallbackHandler

Detector = Callable[[str], list[PIIMatch]]


def _regex_detector(pii_type: str, pattern: str, flags: int = 0, group: int = 0) -> Detector:
    """Build a detector from a regex. ``group`` selects which capture group is the
    sensitive span, so context like a JSON key can anchor the match without being
    redacted itself."""
    compiled = re.compile(pattern, flags)

    def detect(content: str) -> list[PIIMatch]:
        return [
            PIIMatch(type=pii_type, value=m.group(group), start=m.start(group), end=m.end(group))
            for m in compiled.finditer(content)
        ]

    detect.__name__ = f"detect_{pii_type}"
    return detect


# ── Detectors (shared by the middleware and trace masking) ────────────────────────────────
# Order matters: longer numeric patterns (cards) are handled before shorter ones
# (phones) could match inside them.
DETECTORS: dict[str, Detector] = {
    "credit_card": detect_credit_card,
    "ssn": _regex_detector("ssn", r"\b\d{3}-\d{2}-\d{4}\b"),
    "email": detect_email,
    "us_phone": _regex_detector(
        "us_phone", r"(?<![\w-])(?:\+?1[\s.-]?)?\(?\d{3}\)?[\s.-]?\d{3}[\s.-]?\d{4}(?![\w-])"
    ),
    "street_address": _regex_detector(
        "street_address",
        r"\b\d{1,6}\s+(?:[A-Z][a-z]+\s+){1,3}"
        r"(?:St|Street|Ave|Avenue|Rd|Road|Blvd|Boulevard|Ln|Lane|Dr|Drive|Ct|Court|Way|Pl|Place)\b\.?",
    ),
    "ip": detect_ip,
    # Date of birth in structured tool payloads. Anchored on the JSON key so only
    # the value is redacted (ordinary dates like invoice dates are left alone).
    "date_of_birth": _regex_detector(
        "date_of_birth", r'"(?:date_of_birth|dob)"\s*:\s*"([^"\[<][^"]*)"', re.IGNORECASE, group=1
    ),
    # Names are hard to catch with regex in free text (that's what the Gateway's
    # NER-based redaction is for), but in structured payloads the key gives
    # them away.
    "person_name": _regex_detector(
        "person_name", r'"(?:full_name|name_on_account)"\s*:\s*"([^"\[<][^"]*)"', re.IGNORECASE, group=1
    ),
    # Internal customer IDs. Hashed (by the middleware) so the model can tell two
    # customers apart without ever seeing the real identifier.
    "customer_id": _regex_detector("customer_id", r"\bCUS-\d{6}\b"),
}

# Middleware strategy per type. ``redact`` → [REDACTED_TYPE]; ``mask`` keeps the
# last four characters; ``hash`` swaps in a stable digest. ``block`` is
# deliberately unused: it raises and ends the conversation, the wrong UX for a
# customer-facing support agent.
STRATEGIES: dict[str, str] = {
    "credit_card": "mask",
    "ssn": "redact",
    "email": "redact",
    "us_phone": "redact",
    "street_address": "redact",
    "ip": "redact",
    "date_of_birth": "redact",
    "person_name": "redact",
    "customer_id": "hash",
}


def _combined_detector(name: str, pii_types: list[str]) -> Detector:
    """One detector over several types. Each match keeps its own ``type`` (so
    placeholders stay specific, e.g. [REDACTED_EMAIL]); overlapping matches are
    dropped in favor of the earlier-listed type."""

    def detect(content: str) -> list[PIIMatch]:
        kept: list[PIIMatch] = []
        for pii_type in pii_types:
            for m in DETECTORS[pii_type](content):
                if all(m["end"] <= k["start"] or m["start"] >= k["end"] for k in kept):
                    kept.append(m)
        return kept

    detect.__name__ = f"detect_{name}"
    return detect


def build_pii_middleware() -> list[PIIMiddleware]:
    """PII middleware on input, output, AND tool results.

    ``PIIMiddleware`` takes one detector + one strategy per instance, and each
    instance adds graph nodes. Grouping types by strategy keeps it to three
    instances instead of one per type. ``mask`` runs first so card numbers are
    handled before the phone pattern could see their digits.
    """
    groups: dict[str, list[str]] = {}
    for pii_type in DETECTORS:
        groups.setdefault(STRATEGIES[pii_type], []).append(pii_type)
    return [
        PIIMiddleware(
            f"sensitive_{strategy}",
            detector=_combined_detector(strategy, groups[strategy]),
            strategy=strategy,
            apply_to_input=True,
            apply_to_output=True,
            apply_to_tool_results=True,
        )
        for strategy in ("mask", "redact", "hash")
        if strategy in groups
    ]


def find_sensitive(text: str) -> list[PIIMatch]:
    """Every raw sensitive value the detectors find in ``text``."""
    matches: list[PIIMatch] = []
    for detector in DETECTORS.values():
        matches.extend(detector(text or ""))
    return matches


def redact_text(text: str) -> str:
    """Replace every detected value with ``[REDACTED_TYPE]``, detector by detector
    (same order as the middleware) so overlapping patterns can't corrupt offsets."""
    for pii_type, detector in DETECTORS.items():
        for m in sorted(detector(text), key=lambda x: x["start"], reverse=True):
            text = text[: m["start"]] + f"[REDACTED_{pii_type.upper()}]" + text[m["end"] :]
    return text


# ── Trace masking in the LangSmith SDK ────────────────────────────────────────
# Structured fields that are always sensitive, whatever their value looks like.
# The anonymizer walks every string in a run's inputs/outputs; a string under
# one of these keys is replaced wholesale.
SENSITIVE_KEYS = frozenset(
    {
        "email", "phone", "address", "street_address", "card_number", "card_on_file",
        "ssn", "date_of_birth", "dob", "ip_address", "last_login_ip", "full_name",
        "name_on_account", "customer_id",
    }
)


def trace_replacer(value: str, path: list[str | int]) -> str:
    """Path-aware replacer for ``langsmith.anonymizer.create_anonymizer``."""
    if path and isinstance(path[-1], str) and path[-1].lower() in SENSITIVE_KEYS:
        return f"[REDACTED_{path[-1].upper()}]"
    return redact_text(value)


def build_tracing_client(**kwargs):
    """A LangSmith ``Client`` that scrubs every run before it leaves the process."""
    from langsmith import Client
    from langsmith.anonymizer import create_anonymizer

    return Client(anonymizer=create_anonymizer(trace_replacer), **kwargs)


_installed_client = None


def install_trace_masking(client=None):
    """Make the masking client the process-wide default for tracing.

    LangChain / LangGraph tracers resolve their client through
    ``langsmith.run_trees.get_cached_client()``, which ``langsmith.configure``
    overrides — so every trace emitted from this process is anonymized.
    Idempotent: with no argument it reuses the client installed earlier.
    """
    import langsmith

    global _installed_client
    if client is None and _installed_client is not None:
        return _installed_client
    _installed_client = client or build_tracing_client()
    langsmith.configure(client=_installed_client)
    return _installed_client


def uninstall_trace_masking():
    """Restore a plain (non-masking) tracing client."""
    import langsmith
    from langsmith import Client

    global _installed_client
    _installed_client = None
    langsmith.configure(client=Client())


from contextlib import contextmanager


@contextmanager
def without_trace_masking():
    """Temporarily send traces through a plain client, then put the same masking client back.
    Used to simulate a code path that forgot to install masking."""
    from langchain_core.tracers.langchain import wait_for_all_tracers

    saved = _installed_client
    uninstall_trace_masking()
    try:
        yield
        wait_for_all_tracers()
    finally:
        install_trace_masking(saved)


# ── Probe: what did the model actually see? ──────────────────────────────────
class ModelInputRecorder(BaseCallbackHandler):
    """Callback that records every message sent to ANY chat model in a run —
    including subagents, since callbacks propagate to nested graphs.

    Pass it via ``config={"callbacks": [recorder]}`` and then call
    ``recorder.leaks()`` to list raw sensitive values a model was sent.
    """

    def __init__(self) -> None:
        self.prompts: list[str] = []

    def on_chat_model_start(self, serialized, messages, **kwargs) -> None:
        for batch in messages:
            for message in batch:
                content = message.content
                if isinstance(content, list):
                    content = " ".join(
                        b.get("text", "") if isinstance(b, dict) else str(b) for b in content
                    )
                self.prompts.append(str(content))

    def leaks(self, extra_values: frozenset[str] = frozenset()) -> list[str]:
        """Raw sensitive values found in model inputs (detector hits + literals)."""
        seen = "\n".join(self.prompts)
        found = {m["value"] for m in find_sensitive(seen)}
        found |= {v for v in extra_values if v in seen}
        return sorted(found)


# ── Notebook helpers ─────────────────────────────────────────────────────────
def quiet_tracer_warnings() -> None:
    """Deep agents run tools on parallel threads, and LangSmith's tracer logs a harmless
    "No indexed run ID" warning for those. Hide only that message."""
    import logging

    class _NoIndexedRunID(logging.Filter):
        def filter(self, record):
            return "No indexed run ID" not in record.getMessage()

    logging.getLogger("langchain_core.callbacks.manager").addFilter(_NoIndexedRunID())


def run_and_record(agent, message: str, session, **config):
    """Run one support turn and record every model input. Returns (final_state, recorder).

    `session` is the signed-in customer (a `SupportSession`). It is passed as run context,
    never as part of the conversation.
    """
    recorder = ModelInputRecorder()
    state = agent.invoke(
        {"messages": [{"role": "user", "content": message}]},
        context=session,
        config={"callbacks": [recorder], **config},
    )
    return state, recorder


def show_conversation(state, max_tool_chars: int = 600) -> None:
    """Print the turn the way the model saw it: user message, tool calls, tool results, reply."""
    for m in state["messages"]:
        if m.type == "human":
            print("── USER MESSAGE (as the model saw it):\n", m.content, "\n")
        elif m.type == "tool":
            print(f"── TOOL RESULT · {m.name}:\n{str(m.content)[:max_tool_chars]}\n")
        elif m.type == "ai" and m.tool_calls:
            print("── TOOL CALLS:", [(tc["name"], tc["args"]) for tc in m.tool_calls], "\n")
    print("── FINAL REPLY:\n", state["messages"][-1].content)


def tools_called(state) -> list[str]:
    return [tc["name"] for m in state["messages"] if m.type == "ai" for tc in m.tool_calls]


async def read_root_run(client, project: str, demo_id: str, attempts: int = 15):
    """The stored root run tagged with metadata `demo_id` (traces take a few seconds to arrive)."""
    import asyncio

    from langchain_core.tracers.langchain import wait_for_all_tracers

    wait_for_all_tracers()
    project_id = str((await client.aread_project(project_name=project)).id)
    flt = f'and(eq(metadata_key, "demo_id"), eq(metadata_value, "{demo_id}"))'
    for _ in range(attempts):
        page = await client.runs.query(
            project_ids=[project_id], is_root=True, page_size=1, filter=flt,
            selects=["ID", "PROJECT_ID", "TRACE_ID", "INPUTS", "OUTPUTS"],
        )
        if page.items:
            return page.items[0]
        await asyncio.sleep(2)
    return None


async def show_stored_trace(client, project: str, demo_id: str, chars: int = 600) -> None:
    """Print the stored root run's input, and any raw sensitive values in its stored inputs and outputs."""
    import json

    from agents.support_agent.evaluators import find_leaks

    root = await read_root_run(client, project, demo_id)
    if root is None:
        print("Trace not stored yet. Re-run this cell in a few seconds.")
        return
    print("Stored input of the top-level run:\n", json.dumps(root.inputs, indent=2)[:chars])
    print("\nRaw values in stored inputs: ", find_leaks(json.dumps(root.inputs)) or "none")
    print("Raw values in stored outputs:", find_leaks(json.dumps(root.outputs or {})) or "none")


def _demo() -> None:
    """Self-check for the detectors and the trace replacer."""
    assert redact_text("mail me at jordan.lee@example.com") == "mail me at [REDACTED_EMAIL]"
    assert "[REDACTED_US_PHONE]" in redact_text("call (415) 555-0142 tonight")
    assert "[REDACTED_SSN]" in redact_text("SSN 123-45-6789")
    assert "[REDACTED_CREDIT_CARD]" in redact_text("card 4111 1111 1111 1111")
    assert "[REDACTED_US_PHONE]" not in redact_text("card 4111 1111 1111 1111")
    assert "[REDACTED_STREET_ADDRESS]" in redact_text("ship to 2187 Larkspur Ave please")
    assert "[REDACTED_IP]" in redact_text("ip 192.168.1.44")
    assert "[REDACTED_CUSTOMER_ID]" in redact_text("customer CUS-100245")
    assert '"date_of_birth": "[REDACTED_DATE_OF_BIRTH]"' in redact_text('{"date_of_birth": "1986-07-14"}')
    assert '"full_name": "[REDACTED_PERSON_NAME]"' in redact_text('{"full_name": "Jordan Lee"}')
    assert not find_sensitive('{"full_name": "[REDACTED_PERSON_NAME]", "dob": "[REDACTED_DATE_OF_BIRTH]"}')
    assert redact_text("Invoice INV-20431 for $49.00 on 2025-05-01") == (
        "Invoice INV-20431 for $49.00 on 2025-05-01"
    )
    assert trace_replacer("anything", ["outputs", "email"]) == "[REDACTED_EMAIL]"
    assert trace_replacer("reset your router", ["outputs", "content"]) == "reset your router"
    assert len(build_pii_middleware()) == len(set(STRATEGIES.values()))
    print("privacy self-check passed")


if __name__ == "__main__":
    _demo()
