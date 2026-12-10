"""Permission-aware retrieval over a tiny internal knowledge base (Module 5).

Each document carries the access labels synced from its source system. The retriever
drops documents the user can't read *before* ranking, so a restricted document is never
a candidate and can't leak into the agent's answer. Each search is a `retriever` run
whose inputs record the user's labels and whose outputs record each document's labels.
"""

from __future__ import annotations

import re

from langsmith import traceable

KB = [
    {"id": "KB-101", "acl": ["all-staff"], "title": "Refund policy",
     "text": "Refunds within 30 days of purchase are approved by tier 1. Beyond 30 days, escalate to tier 2."},
    {"id": "KB-204", "acl": ["support-tier2"], "title": "Goodwill credit playbook",
     "text": "Tier 2 may issue a goodwill credit of up to one month for outages over 4 hours."},
    {"id": "KB-305", "acl": ["finance"], "title": "Chargeback dispute procedure",
     "text": "Finance files chargeback disputes within 7 days; include invoice and usage logs."},
    {"id": "KB-410", "acl": ["all-staff", "contractor"], "title": "Password reset steps",
     "text": "Send the customer the self-service reset link; never reset passwords on their behalf."},
    {"id": "KB-512", "acl": ["support-tier2", "finance"], "title": "Refund exceptions beyond 30 days",
     "text": "Exceptions beyond 30 days need a documented outage or billing error and tier 2 sign-off."},
]

GROUP_LABELS = {
    "staff": {"all-staff"},
    "support-tier1": {"all-staff"},
    "support-tier2": {"all-staff", "support-tier2"},
    "finance": {"all-staff", "finance"},
    "contractor": {"contractor"},
}


def labels_for(groups: list[str]) -> list[str]:
    return sorted(set().union(*(GROUP_LABELS.get(g, set()) for g in groups)) if groups else set())


def _score(question: str, doc: dict) -> int:
    words = set(re.findall(r"[a-z]+", question.lower()))
    return len(words & set(re.findall(r"[a-z]+", (doc["title"] + " " + doc["text"]).lower())))


@traceable(run_type="retriever", name="internal_kb_retriever")
def retrieve_internal(question: str, allowed_labels: list[str], k: int = 3) -> list[dict]:
    """Return the top-k readable documents, as LangChain-style retriever outputs."""
    candidates = [d for d in KB if set(d["acl"]) & set(allowed_labels)]
    ranked = sorted(candidates, key=lambda d: _score(question, d), reverse=True)[:k]
    return [{"page_content": d["text"], "type": "Document",
             "metadata": {"id": d["id"], "title": d["title"], "acl": d["acl"]}} for d in ranked if _score(question, d)]
