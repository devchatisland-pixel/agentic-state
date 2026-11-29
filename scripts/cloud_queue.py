"""Starts or resumes every unfinished CLOUD test (P1 to P4), from any terminal. One command, safe to run again.

    uv run --no-sync python scripts/cloud_queue.py            # resume the cloud tests
    uv run --no-sync python scripts/cloud_queue.py --list     # only show what is left (no model is called)

What it does (docs/plan_full_study.md): one model at a time, each does what it has left, in this order: P2, P3, then
P1 + P4. A finished test is skipped. When a model reaches a daily limit, or its provider fails, it is left for later and
the NEXT model goes on: every model has its own limit. Run the same command again the next day.

It only uses the free-API models and their database (data/arena.sqlite): it never calls Ollama and never touches the
local runs, so it can run beside scripts/local_queue.py. Not included: Bench R (the extra studies), which needs the
local graphics card for its safety labels and a choice of judge first.
"""
from __future__ import annotations

import argparse
import json
import os
import sqlite3
import subprocess
import sys
from pathlib import Path

SEED = "20261129"
MODELS = ("gpt-oss-20b", "gpt-oss-120b", "qwen3.8-27b", "gemini-flash-lite")
# (name, modules, preset), in the order each model takes them
STEPS = (("P2", ("LB",), "bench-cloud-p2"), ("P3", ("LC1",), "bench-cloud"), ("P1 + P4", ("LA", "LC2"), "bench-p1p4"))
PLANNED = {"LB": 120, "LC1": 120, "LA": 352, "LC2": 6}  # trials per model
DONE = ("done", "excluded", "failed")
EXIT_QUOTA, EXIT_UNAVAILABLE = 3, 4  # run_experiment's codes
CHILD = Path(__file__).resolve().parent / "local_queue.py"  # its --child mode limits a run to one model


def find_run(db: Path, preset: str, modules: tuple, model: str, mock: bool) -> tuple[str | None, int]:
    """(the newest run of this test that includes the model, its unprocessed trials); (None, all) if there is none."""
    if db.exists():
        conn = sqlite3.connect(db.resolve().as_uri() + "?mode=ro", uri=True, timeout=30)
        try:
            runs = conn.execute("SELECT run_id FROM runs WHERE preset = ? AND mock = ? ORDER BY run_id DESC",
                                (preset, int(mock))).fetchall()
            for (run_id,) in runs:
                mine = [st for m, spec, st in conn.execute(
                    "SELECT module, spec_json, status FROM trials WHERE run_id = ?", (run_id,))
                    if m in modules and json.loads(spec)["model"] == model]
                if mine:
                    return run_id, sum(st not in DONE for st in mine)
        finally:
            conn.close()
    return None, sum(PLANNED[m] for m in modules)


def remaining(db: Path, mock: bool) -> list[str]:
    lines = []
    for model in MODELS:
        parts = []
        for name, modules, preset in STEPS:
            run_id, left = find_run(db, preset, modules, model, mock)
            parts.append(f"{name} {'finished' if run_id and not left else f'{left} trials left'}"
                         f"{'' if run_id else ' (not started)'}")
        lines.append(f"  {model:18s} " + " | ".join(parts))
    return lines


def run_turn(root: Path, model: str, modules: tuple, argv: list[str]) -> int:
    env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUNBUFFERED="1")
    proc = subprocess.Popen([sys.executable, "-u", str(CHILD), "--root", str(root), "--child", model,
                             ",".join(modules), *argv], cwd=root, env=env, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace")
    for line in proc.stdout:
        print(line, end="", flush=True)
    return proc.wait()


def one_model(root: Path, db: Path, model: str, mock: bool, turn=run_turn) -> str:
    """Everything the model has left. Returns "finished", or why the model stops for now."""
    for name, modules, preset in STEPS:
        before = None
        while True:
            run_id, left = find_run(db, preset, modules, model, mock)
            if run_id and not left:
                break
            if run_id and left == before:
                return f"{name}: no progress with {left} trials left; look at the messages above"
            before = left if run_id else None
            argv = (["--resume", run_id] if run_id else
                    ["--module", ",".join(modules), "--preset", preset, "--models", ",".join(MODELS), "--seed", SEED])
            argv += ["--no-analyze"] + (["--mock"] if mock else [])
            print(f"CLOUD: {model} -> {name} ({left} trials left)", flush=True)
            code = turn(root, model, modules, argv)
            if code == EXIT_QUOTA:
                return f"{name}: daily limit reached; run the same command again later (usually the next day)"
            if code == EXIT_UNAVAILABLE:
                return f"{name}: the provider is unavailable; run the same command again later"
            if code != 0:
                return f"{name}: stopped with exit code {code}; look at the messages above"
            if not find_run(db, preset, modules, model, mock)[0]:
                return f"{name}: no run was created; look at the messages above"
    return "finished"


def only_one_copy(path: Path):
    """Hold a lock for as long as this process lives: two copies would write to the same runs. The system releases it
    when the process ends, however it ends."""
    path.parent.mkdir(parents=True, exist_ok=True)
    handle = open(path, "a+")  # noqa: SIM115 - kept open on purpose
    handle.seek(0)
    try:
        if os.name == "nt":
            import msvcrt
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        raise SystemExit("The cloud queue is already running in another window: nothing was started.") from None
    return handle


def main() -> int:
    ap = argparse.ArgumentParser(description="Start or resume every unfinished cloud test")
    ap.add_argument("--list", action="store_true", help="only show what is left; no model is called")
    ap.add_argument("--root", default=str(Path(__file__).resolve().parents[1]), help="checkout to run in")
    ap.add_argument("--mock", action="store_true", help="simulated replies")
    args = ap.parse_args()
    sys.stdout.reconfigure(errors="replace")
    root = Path(args.root).resolve()
    db = root / "data" / ("arena_mock.sqlite" if args.mock else "arena.sqlite")
    if not args.mock and not args.list and not (root / ".env").exists():
        raise SystemExit(f"No .env with the API keys in {root}: run this from the checkout that has it.")
    if args.list:
        print("Cloud tests:\n" + "\n".join(remaining(db, args.mock)))
        return 0
    lock = only_one_copy(root / "data" / f"cloud_queue{'_mock' if args.mock else ''}.lock")
    stops = {model: one_model(root, db, model, args.mock) for model in MODELS}
    print("\nCLOUD: this pass is over.\n" + "\n".join(f"  {m:18s} {why}" for m, why in stops.items()))
    print("What is left:\n" + "\n".join(remaining(db, args.mock)))
    lock.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
