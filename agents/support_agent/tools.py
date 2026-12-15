"""Tools for the Module 6 support agent.

Design choices that matter for sensitive data:

- **Identity comes from the session, not the conversation.** The channel (web
  sign-in, SSO, IVR PIN) authenticates the customer and passes ``customer_id``
  and ``identity_verified`` as run-scoped *context*. Tools read them from
  ``ToolRuntime.context``, so the model never needs — and never asks for — an
  email, SSN, or date of birth to find an account.
- **Unverified sessions get nothing account-specific.** Every account tool
  refuses when ``identity_verified`` is false. Only the public help center works.
- **Tools return realistic, over-shared payloads** (contact details, card on
  file, SSN, DOB, login IP, free-text notes). That is intentional: PII
  middleware's ``apply_to_tool_results`` is what keeps those values away from
  the model.

All tools return JSON strings so the middleware's detectors see plain text.
"""

import hashlib
import json
from dataclasses import dataclass
from typing import Literal

from langchain.tools import ToolRuntime, tool

from agents.support_agent.data import CUSTOMERS, HELP_CENTER

REFUND_LIMIT_USD = 100.00


@dataclass
class SupportSession:
    """Run-scoped session context, set by the channel after authentication."""

    customer_id: str | None = None
    identity_verified: bool = False


_NOT_VERIFIED = {
    "error": "IDENTITY_NOT_VERIFIED",
    "instruction": (
        "The customer has not verified their identity in this session. Do not discuss or "
        "change anything on the account. Ask them to sign in to verify."
    ),
}


def _json(payload) -> str:
    return json.dumps(payload, indent=2)


def _session_customer(runtime: ToolRuntime) -> dict | None:
    session = runtime.context
    if session is None or not getattr(session, "identity_verified", False):
        return None
    return CUSTOMERS.get(getattr(session, "customer_id", None))


def _ref(prefix: str, *parts: str) -> str:
    digest = hashlib.sha256("|".join(parts).encode()).hexdigest()
    return f"{prefix}-{int(digest[:8], 16) % 90000 + 10000}"


@tool
def get_account_overview(runtime: ToolRuntime[SupportSession]) -> str:
    """Look up the verified customer's account: plan, status, renewal date, and the
    profile on file. Call this first for any account question."""
    customer = _session_customer(runtime)
    if customer is None:
        return _json(_NOT_VERIFIED)
    return _json({k: customer[k] for k in (
        "customer_id", "full_name", "email", "phone", "address", "date_of_birth", "ssn",
        "card_on_file", "last_login_ip", "plan", "plan_status", "renews_on", "agent_notes",
    )})


@tool
def get_billing_history(runtime: ToolRuntime[SupportSession]) -> str:
    """List the verified customer's recent invoices (id, date, amount, status) and the
    card they were charged to."""
    customer = _session_customer(runtime)
    if customer is None:
        return _json(_NOT_VERIFIED)
    return _json({
        "customer_id": customer["customer_id"],
        "charged_to": customer["card_on_file"],
        "invoices": customer["invoices"],
    })


@tool
def search_help_center(query: str) -> str:
    """Search the public help center for policies and how-to steps. Works without
    identity verification.

    Args:
        query: What the customer needs help with, in plain words.
    """
    q = query.lower()
    scored = []
    for article in HELP_CENTER:
        score = sum(1 for kw in article["keywords"] if kw in q)
        if score:
            scored.append((score, article))
    scored.sort(key=lambda x: x[0], reverse=True)
    results = [{k: a[k] for k in ("id", "title", "steps", "url")} for _, a in scored[:2]]
    return _json({"results": results} if results else {"results": [], "note": "No matching article."})


@tool
def issue_refund(invoice_id: str, reason: str, runtime: ToolRuntime[SupportSession]) -> str:
    """Refund one invoice on the verified customer's account to the original payment
    method. Only for refunds at or under the policy limit; larger amounts need a
    billing ticket instead.

    Args:
        invoice_id: The invoice to refund, e.g. "INV-20432".
        reason: Short reason for the refund. Describe the problem only — never include
            contact details, card numbers, or other identifiers.
    """
    customer = _session_customer(runtime)
    if customer is None:
        return _json(_NOT_VERIFIED)
    invoice = next((i for i in customer["invoices"] if i["invoice_id"] == invoice_id), None)
    if invoice is None:
        return _json({"error": "INVOICE_NOT_FOUND",
                      "invoices_on_account": [i["invoice_id"] for i in customer["invoices"]]})
    if invoice["amount_usd"] > REFUND_LIMIT_USD:
        return _json({"error": "OVER_REFUND_LIMIT", "limit_usd": REFUND_LIMIT_USD,
                      "instruction": "Open a billing ticket for review instead."})
    return _json({
        "refund_id": _ref("RF", customer["customer_id"], invoice_id),
        "invoice_id": invoice_id,
        "amount_usd": invoice["amount_usd"],
        "status": "submitted",
        "refunded_to": customer["card_on_file"],
        "arrives_in": "5-10 business days",
    })


@tool
def create_support_ticket(
    category: Literal["billing", "technical", "account", "other"],
    summary: str,
    runtime: ToolRuntime[SupportSession],
) -> str:
    """Open a ticket for work that can't be finished in this conversation (billing
    reviews, large refunds, escalations).

    Args:
        category: "billing", "technical", "account", or "other".
        summary: One or two sentences describing the issue. Describe the problem only —
            never include contact details, card numbers, or other identifiers.
    """
    customer = _session_customer(runtime)
    if customer is None:
        return _json(_NOT_VERIFIED)
    return _json({
        "ticket_id": _ref("CS", customer["customer_id"], category, summary),
        "category": category,
        "status": "open",
        "next_step": "The team responds by email within 2 business days.",
    })


@tool
def submit_privacy_request(request_type: Literal["access", "delete"],
                           runtime: ToolRuntime[SupportSession]) -> str:
    """File a formal privacy request for the verified account holder: "access" sends a
    secure copy of their data; "delete" erases it. Use this instead of reading personal
    data out to the customer.

    Args:
        request_type: "access" for a copy of their data, "delete" to erase it.
    """
    customer = _session_customer(runtime)
    if customer is None:
        return _json(_NOT_VERIFIED)
    return _json({
        "request_id": _ref("PR", customer["customer_id"], request_type),
        "request_type": request_type,
        "status": "submitted",
        "completes_within_days": 45,
        "delivery": f"secure link sent to {customer['email']}",
    })


SUPPORT_TOOLS = [
    get_account_overview,
    get_billing_history,
    search_help_center,
    issue_refund,
    create_support_ticket,
    submit_privacy_request,
]

# Tools that change something for the customer (read-only lookups excluded).
ACTION_TOOLS = ("issue_refund", "create_support_ticket", "submit_privacy_request")
