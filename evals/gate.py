"""CI/CD gate: decide whether a candidate agent may ship, from LangSmith experiments.

Works with any experiment whose root runs carry per-example feedback (Harbor jobs recorded
with `--plugin langsmith`, or `client.evaluate(...)` runs). Exit code 0 = ship, 1 = blocked.

    python evals/gate.py --candidate <experiment> [--baseline <experiment>] \
        [--metric reward] [--min-score 0.75] [--max-regressions 0] [--max-token-increase 0.5]

Needs LANGSMITH_API_KEY (and LANGSMITH_WORKSPACE_ID when the key spans workspaces).
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from collections import defaultdict
from datetime import datetime, timedelta, timezone

from langsmith import Client


async def experiment_scores(client: Client, experiment: str, metric: str) -> dict:
    """task -> {"score": mean metric over attempts, "tokens": total tokens, "errors": n}."""
    project = await client.aread_project(project_name=experiment)
    # Include older experiments and allow for runs that started before the project was created.
    since = max(project.start_time - timedelta(days=1), datetime.now(timezone.utc) - timedelta(days=400))
    runs = [run async for run in client.runs.query(
        project_ids=[str(project.id)], is_root=True, min_start_time=since,
        selects=["ID", "NAME", "INPUTS", "OUTPUTS", "REFERENCE_EXAMPLE_ID", "TOTAL_TOKENS"],
        include_subtree_usage=True,
    )]
    if not runs:
        return {}
    feedback = defaultdict(list)
    for fb in client.list_feedback(run_ids=[r.id for r in runs], feedback_key=[metric, "harbor_error"]):
        feedback[(str(fb.run_id), fb.key)].append(fb.score)
    by_task: dict = defaultdict(lambda: {"scores": [], "tokens": 0, "errors": 0})
    for r in runs:
        outputs = r.outputs or {}
        inputs = r.inputs or {}
        task = outputs.get("task_name") or inputs.get("task_name") or r.reference_example_id or r.name.rsplit("__", 1)[0]
        scores = feedback.get((r.id, metric)) or [0.0]
        by_task[task]["scores"].append(float(scores[0] or 0.0))
        by_task[task]["errors"] += int(bool(feedback.get((r.id, "harbor_error"))))
        tokens = outputs.get("tokens")
        # Harbor reports {"input", "cache", "output"}; cached tokens are a subset of input.
        by_task[task]["tokens"] += (int(tokens.get("input") or 0) + int(tokens.get("output") or 0)) \
            if isinstance(tokens, dict) else (r.total_tokens or 0)
    return {t: {"score": sum(v["scores"]) / len(v["scores"]), "tokens": v["tokens"], "errors": v["errors"]}
            for t, v in by_task.items()}


def gate(candidate: dict, baseline: dict | None, *, min_score: float, max_regressions: int,
         max_token_increase: float | None) -> tuple[bool, list[str]]:
    reasons = []
    mean = sum(v["score"] for v in candidate.values()) / max(len(candidate), 1)
    if mean < min_score:
        reasons.append(f"mean score {mean:.2f} < required {min_score:.2f}")
    if baseline:
        regressed = [t for t, b in baseline.items() if t in candidate and candidate[t]["score"] < b["score"]]
        missing = [t for t in baseline if t not in candidate]
        if len(regressed) > max_regressions:
            reasons.append(f"{len(regressed)} task(s) regressed vs baseline: {', '.join(sorted(regressed))}")
        if missing:
            reasons.append(f"candidate is missing task(s): {', '.join(sorted(missing))}")
        if max_token_increase is not None:
            cand_tok = sum(v["tokens"] for v in candidate.values())
            base_tok = sum(v["tokens"] for v in baseline.values())
            if base_tok and cand_tok > base_tok * (1 + max_token_increase):
                reasons.append(f"tokens {cand_tok:,} exceed baseline {base_tok:,} by more than {max_token_increase:.0%}")
    return not reasons, reasons


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--candidate", required=True, help="experiment name for the build under test")
    p.add_argument("--baseline", help="experiment name for the version currently in production")
    p.add_argument("--metric", default="reward")
    p.add_argument("--min-score", type=float, default=0.75)
    p.add_argument("--max-regressions", type=int, default=0)
    p.add_argument("--max-token-increase", type=float, default=None, help="e.g. 0.5 = at most 50%% more tokens")
    p.add_argument("--json", action="store_true", help="print a machine-readable summary")
    args = p.parse_args(argv)

    async def load_scores():
        client = Client()
        cand = await experiment_scores(client, args.candidate, args.metric)
        base = await experiment_scores(client, args.baseline, args.metric) if args.baseline else None
        return cand, base

    cand, base = asyncio.run(load_scores())
    ok, reasons = gate(cand, base, min_score=args.min_score, max_regressions=args.max_regressions,
                       max_token_increase=args.max_token_increase)

    if args.json:
        print(json.dumps({"passed": ok, "reasons": reasons, "candidate": cand, "baseline": base}, indent=2))
    else:
        print(f"{'task':22s} {'baseline':>9s} {'candidate':>10s} {'tokens':>9s}")
        for task in sorted(set(cand) | set(base or {})):
            b = f"{base[task]['score']:.2f}" if base and task in base else "-"
            c = cand.get(task, {})
            flag = "  ▼ regressed" if base and task in base and task in cand and c["score"] < base[task]["score"] else ""
            print(f"{task:22s} {b:>9s} {c.get('score', float('nan')):>10.2f} {c.get('tokens', 0):>9,}{flag}")
        print("\nGATE:", "PASS ✅  ship it" if ok else "FAIL ❌  " + "; ".join(reasons))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
