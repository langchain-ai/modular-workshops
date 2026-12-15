"""Reference agent under test for Module 7.

A Deep Agent that works on the task's real filesystem inside the Harbor sandbox.
Everything an eval might vary arrives through `config["configurable"]`, so one
graph serves every experiment in the build phase:

- `model`    provider:model string (Harbor's `--model` flag fills this in)
- `toolset`  "shell"  -> file tools + `execute` (LocalShellBackend)
             "files"  -> file tools only (FilesystemBackend), no shell
- `prompt`   "default" | "tool-first" | "terse"  (prompt variants to compare)
- `cwd`      working directory (Harbor sets the task's workdir)

To evaluate a different agent, point Harbor at its own `langgraph.json` and graph
name instead; the tasks and the gate don't change.
"""

from deepagents import create_deep_agent
from deepagents.backends import FilesystemBackend, LocalShellBackend

PROMPTS = {
    "default": (
        "You are a careful data and operations engineer working in a Linux container. "
        "Inspect the input files before you act, do the work with your tools, write outputs to exactly the "
        "paths and formats requested, then re-read your output files to check them before you finish."
    ),
    "tool-first": (
        "You are a careful data and operations engineer working in a Linux container. "
        "Never compute, count, or parse in your head: write a short Python script and run it with the `execute` "
        "tool for every calculation, and run any tests that exist. Write outputs to exactly the paths and formats "
        "requested, then re-read your output files to check them before you finish."
    ),
    "terse": "Complete the task.",
}


def make_graph(config):
    cfg = (config or {}).get("configurable", {})
    cwd = cfg.get("cwd") or "/app"
    if cfg.get("toolset", "shell") == "shell":
        backend = LocalShellBackend(root_dir=cwd, virtual_mode=False, inherit_env=True, timeout=120)
    else:
        backend = FilesystemBackend(root_dir=cwd, virtual_mode=False)
    return create_deep_agent(
        model=cfg["model"],
        backend=backend,
        system_prompt=PROMPTS[cfg.get("prompt", "default")],
    )
