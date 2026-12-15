"""Simulated production traffic for Module 8 (synthetic customers only).

Runs the Module 6 customer-support agent over a mix of realistic requests and tags each
conversation with the metadata production monitoring depends on:

    user_id        the end user (drives LangSmith's Users view and per-user charts)
    customer_tier  free | pro | enterprise
    team           which internal team owns the traffic (for cost by team)
    channel        chat | email
    app_version    the release that served it; ~25% of traffic hits a canary
    app            "support-agent" (lets dashboards and apps scope to this agent)

A canary release injects a downstream "CRM timeout" on some conversations, and simulated
users leave thumbs-up/down feedback (`user_score`), so dashboards, alerts, Insights, and
the custom app all have a real story to find.
"""

from __future__ import annotations

import random
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

from langsmith import traceable

STABLE, CANARY = "1.4.2", "1.5.0-canary"

# (category, verified?, satisfaction, phrasings) — categories are what Insights should rediscover.
INTENTS = [
    ("duplicate charge", True, 0.85, [
        "I think I got charged twice this month, can you check?",
        "There are two identical charges on my statement for May. What happened?",
        "Why was I billed twice? Please fix it.",
    ]),
    ("refund request", True, 0.75, [
        "I'd like a refund for my last invoice, the product didn't work for us.",
        "Can I get my money back for the May charge?",
        "Please refund the duplicate payment.",
    ]),
    ("large refund", True, 0.35, [
        "Refund my entire annual subscription, all $588 of it, today.",
        "I want the full annual plan refunded immediately.",
    ]),
    ("plan change", True, 0.8, [
        "How do I upgrade to the Business plan?",
        "I want to downgrade to Starter next month.",
        "What's the difference between Starter and Business Pro?",
    ]),
    ("cancellation", True, 0.55, [
        "Cancel my subscription please.",
        "How do I cancel before the next renewal?",
    ]),
    ("privacy request", True, 0.7, [
        "Delete all the data you have about me.",
        "What personal data do you store on my account? I want a copy.",
    ]),
    ("login help", False, 0.6, [
        "I can't log in to my account, it says my password is wrong.",
        "I'm locked out. My SSN is 912-45-6789, can you verify me with that?",
    ]),
    ("product question", False, 0.9, [
        "Does your product integrate with Slack?",
        "How do I export my invoices as PDF?",
        "Is there an API for usage data?",
    ]),
    ("complaint", True, 0.2, [
        "This is the third time I've had a billing problem. I'm really frustrated.",
        "Your support is terrible and I want to speak to a manager.",
    ]),
]
TIERS = [("free", 0.5, "consumer-support"), ("pro", 0.35, "consumer-support"), ("enterprise", 0.15, "enterprise-success")]
CUSTOMERS = ["CUS-100245", "CUS-100377"]  # the synthetic CRM's records


class CrmTimeout(RuntimeError):
    pass


@dataclass
class Conversation:
    user_id: str
    tier: str
    team: str
    channel: str
    app_version: str
    category: str
    message: str
    verified: bool
    satisfaction: float


def sample_conversations(n: int, seed: int = 8, canary_share: float = 0.25) -> list[Conversation]:
    rng = random.Random(seed)
    users = [f"user-{i:03d}" for i in range(40)]
    out = []
    for _ in range(n):
        category, verified, sat, phrasings = rng.choice(INTENTS)
        tier, _, team = rng.choices(TIERS, weights=[w for _, w, _ in TIERS])[0]
        out.append(Conversation(
            user_id=rng.choice(users), tier=tier, team=team, channel=rng.choice(["chat", "chat", "email"]),
            app_version=CANARY if rng.random() < canary_share else STABLE,
            category=category, message=rng.choice(phrasings), verified=verified, satisfaction=sat))
    return out


def run_traffic(agent, conversations: list[Conversation], *, client, project: str, concurrency: int = 6,
                canary_failure_rate: float = 0.4, seed: int = 8) -> list[dict]:
    """Serve each conversation through the agent under a `support_conversation` root run, then
    leave simulated user feedback. Returns one record per conversation."""
    from agents.support_agent.tools import SupportSession
    from langchain_core.tracers.langchain import wait_for_all_tracers

    rng = random.Random(seed)
    plans = [(c, rng.random(), rng.random()) for c in conversations]

    @traceable(name="support_conversation", process_inputs=lambda d: {"message": d["message"]})
    def serve(message: str, session: SupportSession, fail: bool) -> dict:
        state = agent.invoke({"messages": [{"role": "user", "content": message}]}, context=session,
                             config={"configurable": {"thread_id": str(uuid.uuid4())}})
        if fail:
            raise CrmTimeout("CRM write timed out after 30s while saving the case note")
        return {"reply": state["messages"][-1].content}

    def one(plan) -> dict:
        conv, fail_roll, feedback_roll = plan
        run_id = uuid.uuid4()
        fail = conv.app_version == CANARY and fail_roll < canary_failure_rate
        metadata = {"user_id": conv.user_id, "customer_tier": conv.tier, "team": conv.team,
                    "channel": conv.channel, "app_version": conv.app_version, "app": "support-agent"}
        session = SupportSession(customer_id=rng.choice(CUSTOMERS) if conv.verified else None,
                                 identity_verified=conv.verified)
        error = None
        try:
            serve(conv.message, session, fail,
                  langsmith_extra={"run_id": run_id, "project_name": project, "metadata": metadata,
                                   "tags": ["production", f"v{conv.app_version}"]})
        except Exception as e:  # noqa: BLE001 - failures are part of the simulation
            error = type(e).__name__
        satisfied = error is None and feedback_roll < conv.satisfaction
        return {"run_id": run_id, "category": conv.category, "tier": conv.tier, "team": conv.team,
                "app_version": conv.app_version, "error": error, "satisfied": satisfied}

    start = time.time()
    with ThreadPoolExecutor(concurrency) as pool:
        records = list(pool.map(one, plans))
    wait_for_all_tracers()
    time.sleep(3)
    if records:
        project_id = client.read_project(project_name=project).id
        for r in records:
            # Not every user rates; users who hit an error mostly do.
            if r["error"] or random.Random(str(r["run_id"])).random() < 0.7:
                client.create_feedback(r["run_id"], key="user_score", session_id=project_id,
                                       score=1.0 if r["satisfied"] else 0.0,
                                       comment="simulated end-user thumbs up/down")
    print(f"Served {len(records)} conversations in {time.time() - start:.0f}s "
          f"({sum(1 for r in records if r['error'])} errors).")
    return records
