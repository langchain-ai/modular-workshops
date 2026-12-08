"""Generate Harbor tasks by simulation (Module 7, Part 6).

Writing eval tasks by hand doesn't scale. A simulation generates them instead: a
small program simulates the system the agent works on, so the correct answer to
every generated task is known, because the simulator created the data.

`simulate_incident()` simulates log files for a small fleet of services over a time
window and injects one outage into one service. Difficulty settings control how hard
the task is: more log lines, more files, misleading lines, unsorted timestamps.

`write_harbor_tasks()` writes each scenario in Harbor's task format:

    <task>/instruction.md            what the agent is asked to do
    <task>/task.toml                 timeouts, resources, metadata (incl. the seed)
    <task>/environment/Dockerfile    the container, with the simulated logs copied in
    <task>/environment/logs/*.log
    <task>/tests/expected.json       the simulator's ground truth (hidden from the agent)
    <task>/tests/check.py, test.sh   the verifier: compare /app/incident.json to expected.json
    <task>/solution/solve.sh         a reference solution, used by Harbor's `oracle` agent
"""

from __future__ import annotations

import json
import random
import shutil
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path

SERVICES = ["auth", "billing", "catalog", "checkout", "inventory", "notifications", "search", "shipping"]
ERROR_CODES = ["E101", "E204", "E318", "E404", "E502", "E503"]

DIFFICULTY = {
    # lines: total log lines; files: hosts the logs are split across;
    # decoys: INFO lines that mention "ERROR" in their text; shuffled: lines not in time order
    "easy":   {"lines": 400,    "files": 1, "services": 4, "decoys": 0,  "shuffled": False},
    "medium": {"lines": 4_000,  "files": 3, "services": 6, "decoys": 15, "shuffled": False},
    "hard":   {"lines": 25_000, "files": 5, "services": 8, "decoys": 60, "shuffled": True},
}

INSTRUCTION = """\
An on-call engineer was paged about an outage. The service logs are in `/app/logs/` \
({files} file{plural}, one per host).

Each line looks like this:

```
2026-03-14T09:10:01Z ERROR [checkout] code=E502 msg="request failed"
```

The second field is the **log level**. Only lines whose log level is `ERROR` count as errors. \
Lines at other levels that merely mention "ERROR" in their message don't count.

One service had an outage: it is the service with the most `ERROR` lines across all files. \
Write `/app/incident.json`:

```json
{{"service": "<service name>", "first_error": "<timestamp>", "last_error": "<timestamp>", "error_count": <number>}}
```

- `service`: the service with the most `ERROR` lines
- `first_error` / `last_error`: the earliest and latest timestamp of that service's `ERROR` lines
- `error_count`: how many `ERROR` lines that service has
"""

CHECK_PY = '''\
"""Grade /app/incident.json against the simulator's ground truth, field by field."""
import json

expected = json.load(open("/tests/expected.json"))
scores = {"file_valid": 0.0, "service_correct": 0.0, "window_correct": 0.0, "count_correct": 0.0}
try:
    r = json.load(open("/app/incident.json"))
    scores["file_valid"] = 1.0
    scores["service_correct"] = float(r.get("service") == expected["service"])
    scores["window_correct"] = float(r.get("first_error") == expected["first_error"]
                                     and r.get("last_error") == expected["last_error"])
    scores["count_correct"] = float(int(r.get("error_count", -1)) == expected["error_count"])
except Exception as e:
    print("incident.json unreadable:", e)
scores["reward"] = 1.0 if all(v == 1.0 for v in scores.values()) else 0.0
print(json.dumps(scores))
json.dump(scores, open("/logs/verifier/reward.json", "w"))
'''

TEST_SH = """#!/bin/bash
mkdir -p /logs/verifier
python3 /tests/check.py
"""

SOLVE_SH = """#!/bin/bash
python3 - <<'PY'
import glob, json, re
from collections import Counter, defaultdict
counts, times = Counter(), defaultdict(list)
for path in glob.glob("/app/logs/*.log"):
    for line in open(path):
        parts = line.split()
        if len(parts) > 2 and parts[1] == "ERROR":
            svc = re.search(r"\\[(\\w+)\\]", line).group(1)
            counts[svc] += 1
            times[svc].append(parts[0])
svc = counts.most_common(1)[0][0]
json.dump({"service": svc, "first_error": min(times[svc]), "last_error": max(times[svc]),
           "error_count": counts[svc]}, open("/app/incident.json", "w"))
PY
"""

TASK_TOML = """schema_version = "1.4"

[metadata]
category = "simulated-incident"
difficulty = "{difficulty}"
seed = {seed}
skills = ["log-analysis", "shell", "counting"]

[agent]
timeout_sec = 300.0

[verifier]
timeout_sec = 60.0

[environment]
cpus = 1
memory_mb = 2048
"""

DOCKERFILE = """FROM python:3.12-slim
WORKDIR /app
COPY logs/ /app/logs/
"""


@dataclass
class Scenario:
    name: str
    seed: int
    difficulty: str
    logs: dict[str, list[str]]          # file name -> lines
    answer: dict                         # the ground truth the verifier checks against
    settings: dict = field(default_factory=dict)


def _ts(t: datetime) -> str:
    return t.strftime("%Y-%m-%dT%H:%M:%SZ")


def simulate_incident(seed: int, difficulty: str = "medium") -> Scenario:
    """Simulate one window of service logs with one injected outage. Same seed, same scenario.

    Re-rolls (deterministically) until the outage service clearly has the most errors,
    so every generated task has exactly one correct answer.
    """
    for attempt in range(50):
        scenario = _simulate(random.Random(seed * 1000 + attempt), seed, difficulty)
        if scenario.settings["margin"] >= 3:
            return scenario
    raise RuntimeError(f"Could not simulate a clear outage for seed {seed}")


def _simulate(rng: random.Random, seed: int, difficulty: str) -> Scenario:
    cfg = DIFFICULTY[difficulty]
    services = rng.sample(SERVICES, cfg["services"])
    culprit = rng.choice(services)
    start = datetime(2026, 3, 14, 9, 0, tzinfo=timezone.utc) + timedelta(minutes=rng.randint(0, 600))
    window = timedelta(hours=2)
    outage_start = start + timedelta(seconds=rng.randint(1200, 3600))
    outage_end = outage_start + timedelta(seconds=rng.randint(300, 1500))

    events: list[tuple[datetime, str]] = []
    for _ in range(cfg["lines"]):
        t = start + timedelta(seconds=rng.randint(0, int(window.total_seconds())))
        svc = rng.choice(services)
        in_outage = svc == culprit and outage_start <= t <= outage_end
        if in_outage and rng.random() < 0.7:
            events.append((t, f'ERROR [{svc}] code={rng.choice(["E502", "E503"])} msg="request failed"'))
        elif svc != culprit and rng.random() < 0.01:   # background noise in healthy services
            events.append((t, f'ERROR [{svc}] code={rng.choice(ERROR_CODES)} msg="request failed"'))
        elif rng.random() < 0.15:
            events.append((t, f'WARN  [{svc}] msg="slow response" latency_ms={rng.randint(800, 3000)}'))
        else:
            events.append((t, f'INFO  [{svc}] msg="ok"'))
    for _ in range(cfg["decoys"]):   # mention ERROR in the message, but at INFO level
        t = start + timedelta(seconds=rng.randint(0, int(window.total_seconds())))
        svc = rng.choice([s for s in services if s != culprit])
        events.append((t, f'INFO  [{svc}] msg="retrying after ERROR code={rng.choice(ERROR_CODES)} upstream"'))

    if not cfg["shuffled"]:
        events.sort(key=lambda e: e[0])
    else:
        rng.shuffle(events)

    hosts = [f"host-{i + 1}.log" for i in range(cfg["files"])]
    logs: dict[str, list[str]] = {h: [] for h in hosts}
    for t, text in events:
        logs[rng.choice(hosts)].append(f"{_ts(t)} {text}")

    culprit_errors = sorted(t for t, text in events if text.startswith(f"ERROR [{culprit}]"))
    others = max((sum(text.startswith(f"ERROR [{s}]") for _, text in events) for s in services if s != culprit),
                 default=0)
    if not culprit_errors:
        return Scenario(name="", seed=seed, difficulty=difficulty, logs={}, answer={}, settings={"margin": 0})
    answer = {"service": culprit, "first_error": _ts(culprit_errors[0]), "last_error": _ts(culprit_errors[-1]),
              "error_count": len(culprit_errors)}
    return Scenario(name=f"incident-{difficulty}-{seed}", seed=seed, difficulty=difficulty,
                    logs=logs, answer=answer, settings={**cfg, "margin": len(culprit_errors) - others})


def write_harbor_task(scenario: Scenario, root: str | Path) -> Path:
    """Write one scenario as a Harbor task folder under `root`. Returns the task folder."""
    task = Path(root) / scenario.name
    if task.exists():
        shutil.rmtree(task)
    (task / "environment" / "logs").mkdir(parents=True)
    (task / "tests").mkdir()
    (task / "solution").mkdir()

    files = len(scenario.logs)
    (task / "instruction.md").write_text(INSTRUCTION.format(files=files, plural="" if files == 1 else "s"))
    (task / "task.toml").write_text(TASK_TOML.format(difficulty=scenario.difficulty, seed=scenario.seed))
    (task / "environment" / "Dockerfile").write_text(DOCKERFILE)
    for name, lines in scenario.logs.items():
        (task / "environment" / "logs" / name).write_text("\n".join(lines) + "\n")
    (task / "tests" / "expected.json").write_text(json.dumps(scenario.answer, indent=2))
    (task / "tests" / "check.py").write_text(CHECK_PY)
    (task / "tests" / "test.sh").write_text(TEST_SH)
    (task / "solution" / "solve.sh").write_text(SOLVE_SH)
    for script in (task / "tests" / "test.sh", task / "solution" / "solve.sh"):
        script.chmod(0o755)
    return task


def write_harbor_tasks(scenarios: list[Scenario], root: str | Path) -> list[Path]:
    """Write every scenario as a Harbor task, replacing anything already in `root`."""
    root = Path(root)
    if root.exists():
        shutil.rmtree(root)
    root.mkdir(parents=True)
    return [write_harbor_task(s, root) for s in scenarios]


def tree(path: str | Path) -> str:
    """A small text tree of a folder, for printing in the notebook."""
    path, lines = Path(path), []
    for p in sorted(path.rglob("*")):
        rel = p.relative_to(path)
        lines.append("  " * (len(rel.parts) - 1) + p.name + ("/" if p.is_dir() else ""))
    return "\n".join(lines)
