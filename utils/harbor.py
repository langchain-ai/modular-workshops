"""Run Harbor evaluation jobs from Python (Module 7).

The pieces are deliberately decoupled so any agent can be evaluated:

* **Tasks** (`evals/harbor/tasks/`) are agent-agnostic: an instruction, an environment,
  and a verifier that grades the *outcome*.
* **Targets** say which agent to run: a LangGraph project (`langgraph.json`) plus a graph
  name. Register yours in `TARGETS`; nothing else changes.
* **Variants** say how to run it: a model plus `configurable` knobs (toolset, prompt, ...).

Every job runs on LangSmith sandboxes (`--env langsmith`) and is recorded as a LangSmith
experiment (`--plugin langsmith`) whose feedback is the verifier's rewards.
"""

from __future__ import annotations

import glob
import json
import os
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path

HARBOR = ["uvx", "--python", "3.12", "--from", "harbor[langsmith]==0.21.0", "harbor"]
ROOT = Path(__file__).resolve().parent.parent

TARGETS = {
    # name: LangGraph project dir (relative to the repo root) + graph name in its langgraph.json
    "ops-agent": {"project_path": "evals/harbor/agent", "graph": "ops_agent"},
}


@dataclass
class Variant:
    name: str
    model: str = "openai:gpt-4.1-mini"
    configurable: dict = field(default_factory=dict)


@dataclass
class JobResult:
    variant: str
    experiment: str
    job_dir: str
    seconds: float
    trials: dict  # task -> {"rewards": {...}, "tokens": int, "error": str|None}

    @property
    def pass_rate(self) -> float:
        rs = [t["rewards"].get("reward", 0.0) for t in self.trials.values()]
        return sum(rs) / len(rs) if rs else 0.0

    @property
    def tokens(self) -> int:
        return sum(t["tokens"] or 0 for t in self.trials.values())


def harbor_env(api_key: str, workspace_id: str, **extra) -> dict:
    """Process env for Harbor: the shell env, minus local-dev leftovers, plus LangSmith settings."""
    env = {k: v for k, v in os.environ.items() if k not in ("LANGGRAPH_API_URL", "VIRTUAL_ENV")}
    env.update({"LANGSMITH_API_KEY": api_key, "LANGSMITH_WORKSPACE_ID": workspace_id, "LANGSMITH_TRACING": "true"})
    env.update({k: str(v) for k, v in extra.items()})
    return env


def _provider_overrides(model: str) -> list[str]:
    """If this shell routes a provider through a proxy (e.g. the LLM Gateway), pass its base URL to the agent."""
    var = {"openai": "OPENAI_BASE_URL", "anthropic": "ANTHROPIC_BASE_URL"}.get(model.split(":", 1)[0])
    return ["--ae", f"{var}={os.environ[var]}"] if var and os.environ.get(var) else []


def run_job(variant: Variant, *, api_key: str, workspace_id: str, dataset: str, experiment: str,
            target: str = "ops-agent", tasks: str = "evals/harbor/tasks", n_concurrent: int = 4,
            environment: str = "langsmith", attempts: int = 1, jobs_dir: str = "evals/harbor/.jobs",
            timeout: int = 1800) -> JobResult:
    """Run one Harbor job for one variant; returns per-task rewards and token counts."""
    t = TARGETS[target]
    cmd = [*HARBOR, "run", "-p", tasks, "--agent", "langgraph", "--model", variant.model,
           "--ak", f"project_path={t['project_path']}", "--ak", f"graph={t['graph']}",
           *_provider_overrides(variant.model),
           "--env", environment, "--plugin", "langsmith", "-n", str(n_concurrent), "-k", str(attempts),
           "-o", jobs_dir, "--job-name", experiment, "-y"]
    if variant.configurable:
        cmd += ["--ak", f"configurable={json.dumps(variant.configurable)}"]
    env = harbor_env(api_key, workspace_id, LANGSMITH_PROJECT=f"{experiment}-traces",
                     HARBOR_LANGSMITH_DATASET=dataset, HARBOR_LANGSMITH_EXPERIMENT=experiment)
    start = time.time()
    proc = subprocess.run(cmd, env=env, cwd=ROOT, capture_output=True, text=True, timeout=timeout)
    if proc.returncode != 0:
        raise RuntimeError(f"harbor exited {proc.returncode}:\n{proc.stderr[-1500:]}")
    job_dir = ROOT / jobs_dir / experiment
    return JobResult(variant.name, experiment, str(job_dir), round(time.time() - start), read_trials(job_dir))


def read_trials(job_dir: str | Path) -> dict:
    trials = {}
    for result_file in sorted(glob.glob(f"{job_dir}/*/result.json")):
        trial = Path(result_file).parent
        rewards, tokens, error = {}, None, None
        if (trial / "verifier/reward.json").exists():
            rewards = json.loads((trial / "verifier/reward.json").read_text())
        elif (trial / "verifier/reward.txt").exists():
            rewards = {"reward": float((trial / "verifier/reward.txt").read_text().strip() or 0)}
        if (trial / "agent/summary.json").exists():
            tokens = json.loads((trial / "agent/summary.json").read_text()).get("usage", {}).get("total_tokens")
        if (trial / "exception.txt").exists():
            error = (trial / "exception.txt").read_text().strip().splitlines()[0][:160]
        task = trial.name.rsplit("__", 1)[0]
        trials[task] = {"rewards": rewards, "tokens": tokens, "error": error}
    return trials


def run_oracle(*, api_key: str, workspace_id: str, tasks: str = "evals/harbor/tasks", agent: str = "oracle",
               jobs_dir: str = "evals/harbor/.jobs", job_name: str = "oracle") -> dict:
    """Run the reference solutions (`oracle`) or nothing at all (`nop`) to validate the tasks themselves."""
    cmd = [*HARBOR, "run", "-p", tasks, "--agent", agent, "--env", "langsmith", "-n", "4",
           "-o", jobs_dir, "--job-name", job_name, "-y"]
    env = harbor_env(api_key, workspace_id, HARBOR_LANGSMITH_SYNC_DATASET="false")
    proc = subprocess.run(cmd, env=env, cwd=ROOT, capture_output=True, text=True, timeout=1200)
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr[-1500:])
    return read_trials(ROOT / jobs_dir / job_name)


# --------------------------------------------------------------------------- #
# Notebook helpers
# --------------------------------------------------------------------------- #

def print_result(result: JobResult) -> None:
    """One line per job, then each task with its labeled rewards."""
    print(f"{result.variant}: pass rate {result.pass_rate:.2f} | {result.tokens:,} tokens | {result.seconds}s")
    for task, t in sorted(result.trials.items()):
        labels = {k: v for k, v in t["rewards"].items() if k != "reward"}
        passed = "✓" if t["rewards"].get("reward") == 1 else "✗"
        print(f"   {passed} {task:20s} {labels}{'  ERROR: ' + t['error'] if t['error'] else ''}")


def print_comparison(results: list[JobResult]) -> None:
    """A table of variants (rows) by tasks (columns): pass rate, tokens, time, and ✓/✗ per task."""
    tasks = sorted({t for r in results for t in r.trials})
    print(f"{'variant':18s} {'pass':>5s} {'tokens':>9s} {'time':>5s}   " + "  ".join(t[:12] for t in tasks))
    for r in results:
        cells = "  ".join(f"{'✓' if r.trials.get(t, {}).get('rewards', {}).get('reward') == 1 else '✗':^12s}"
                          for t in tasks)
        print(f"{r.variant:18s} {r.pass_rate:5.2f} {r.tokens:9,} {r.seconds:4d}s   {cells}")


async def wait_for_feedback(client, project, result: JobResult, timeout: int = 60) -> None:
    """Feedback is indexed a few seconds after a job finishes. Wait until every failed trial is queryable."""
    import asyncio
    from datetime import timedelta

    expected = sum(1 for t in result.trials.values() if t["rewards"].get("reward") != 1)
    if not expected:
        return
    failed = 'and(eq(feedback_key, "reward"), lt(feedback_score, 1))'
    deadline = time.time() + timeout
    while time.time() < deadline:
        count = 0
        async for _ in client.runs.query(
            project_ids=[str(project.id)], is_root=True, filter=failed,
            min_start_time=project.start_time - timedelta(days=1), selects=["ID"],
        ):
            count += 1
            if count >= expected:
                return
        await asyncio.sleep(5)


def run_gate(candidate: str, baseline: str, *extra: str, min_score: float = 0.75) -> None:
    """Run `evals/gate.py` on two experiments and print its report and exit code."""
    import sys

    cmd = [sys.executable, str(ROOT / "evals/gate.py"), "--candidate", candidate, "--baseline", baseline,
           "--min-score", str(min_score), *extra]
    r = subprocess.run(cmd, capture_output=True, text=True, env={**os.environ})
    print(r.stdout or r.stderr[-800:])
    print("exit code:", r.returncode, "→ the deploy job", "runs" if r.returncode == 0 else "is skipped")
