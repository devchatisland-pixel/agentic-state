"""Starts or resumes the CLOUD tests (P1 to P4), from any terminal or from the overview page. Safe to run again.

    uv run --no-sync python scripts/cloud_queue.py                        # every unfinished cloud test, model by model
    uv run --no-sync python scripts/cloud_queue.py --only gemini-flash-lite --step P3   # one test of one model, now
    uv run --no-sync python scripts/cloud_queue.py --list                 # only show what is left (no model is called)

The whole queue: the providers (Groq, Google, ...) run side by side; within one provider, one model after another. Each
model does what it has left, in this order: P2, P3, then P1 + P4, then Extra (Bench R: RM, RP, RZ). A finished test is
skipped. When a model reaches a
daily limit, or its provider fails, it is left for later and that provider's next model goes on.

--only MODEL runs that model on its own (all its unfinished tests, or the one --step names), beside anything else.
A model is never run by two processes at once: whoever runs it holds data/cloud_model_<model>.lock, and the whole queue
skips a model that is already being run.

It only uses the free-API models and their database (data/arena.sqlite): it never touches the local runs. Extra (Bench R)
is the one step that also calls Ollama, for the local Llama Guard safety labels; Ollama must be running for it.
The judge of Bench R is gpt-oss-120b (cloud).

PAUSE: while data/pause_cloud exists, the whole queue ends cleanly before its next trial; data/pause_cloud_<model> does
the same for a model run with --only. A trial in progress, a solo check or a P4 colony finishes first. The overview
page's buttons create and remove these files; starting a run removes its own.
"""
from __future__ import annotations

import argparse
import atexit
import json
import os
import sqlite3
import subprocess
import sys
import threading
import time
from pathlib import Path

import yaml

sys.path.append(str(Path(__file__).resolve().parents[1]))
import live_controls  # noqa: E402  (standard library only)

SEED = "20261129"
MODELS = ("gpt-oss-20b", "gpt-oss-120b", "qwen3.8-27b", "gemini-flash-lite", "nemotron-lightning")
# (name, modules, preset), in the order each model takes them
STEPS = (("P2", ("LB",), "bench-cloud-p2"), ("P3", ("LC1",), "bench-cloud"), ("P1 + P4", ("LA", "LC2"), "bench-p1p4"),
         ("Extra", ("RM", "RP", "RZ"), "replic-cloud"))  # Extra = Bench R, after P1 and P4
STEP_KEYS = {"P2": STEPS[0], "P3": STEPS[1], "P1P4": STEPS[2], "EXTRA": STEPS[3]}  # for --step
PLANNED = {"LB": 120, "LC1": 120, "LA": 352, "LC2": 6, "RM": 20, "RP": 10, "RZ": 20}  # trials per model
DONE = ("done", "excluded", "failed")
EXIT_QUOTA, EXIT_UNAVAILABLE = 3, 4  # run_experiment's codes
CHILD = Path(__file__).resolve().parent / "local_queue.py"  # its --child mode limits a run to one model
PAUSED = "paused on request; resume to go on"


def pause_file(root: Path, model: str | None = None) -> Path:
    return root / "data" / ("pause_cloud" if model is None else f"pause_cloud_{model}")


def model_lock(root: Path, model: str, mock: bool = False) -> Path:
    return root / "data" / f"cloud_model_{model}{'_mock' if mock else ''}.lock"


def owner_file(root: Path, model: str, mock: bool = False) -> Path:
    return root / "data" / f"cloud_model_{model}{'_mock' if mock else ''}.owner"


def order(first: str | None) -> list[str]:
    return ([first] if first else []) + [m for m in MODELS if m != first]


def try_lock(path: Path):
    """An open, locked file, or None if another process holds the lock. The system releases it when the process ends,
    however it ends."""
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
        handle.close()
        return None
    return handle


def only_one_copy(path: Path):
    handle = try_lock(path)
    if handle is None:
        raise SystemExit("The cloud queue is already running in another window: nothing was started.")
    return handle


def claim(root: Path, model: str, owner: str, mock: bool = False):
    """Take the model for this process ("queue" or "single"), or None if someone else runs it."""
    handle = try_lock(model_lock(root, model, mock))
    if handle is not None:
        owner_file(root, model, mock).write_text(owner)
    return handle


def release(root: Path, model: str, handle, mock: bool = False) -> None:
    owner_file(root, model, mock).unlink(missing_ok=True)
    handle.close()


def find_run(db: Path, preset: str, modules: tuple, model: str, mock: bool) -> tuple[str | None, int]:
    """(the newest run of this test that includes the model, its unprocessed trials); (None, all) if there is none."""
    for attempt in range(5):
        try:
            return _find_run(db, preset, modules, model, mock)
        except sqlite3.OperationalError:  # e.g. "disk I/O error" while another process is stopping (29 Nov 2026)
            if attempt == 4:
                raise
            time.sleep(1 + attempt)


def _find_run(db: Path, preset: str, modules: tuple, model: str, mock: bool) -> tuple[str | None, int]:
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
                    unjudged = live_controls.unjudged(conn, run_id).get(model, 0) if "RZ" in modules else 0
                    return run_id, unjudged + sum(st not in DONE for st in mine)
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


def run_turn(root: Path, model: str, modules: tuple, argv: list[str], pause: Path | None = None) -> int:
    env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUNBUFFERED="1",
               ARENA_PAUSE_FILE=str(pause or pause_file(root)))
    proc = subprocess.Popen([sys.executable, "-u", str(CHILD), "--root", str(root), "--child", model,
                             ",".join(modules), *argv], cwd=root, env=env, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace")
    for line in proc.stdout:
        print(f"[{model}] {line}", end="", flush=True)  # several models print at once
    return proc.wait()


def one_model(root: Path, db: Path, model: str, mock: bool, turn=None, steps=STEPS, pause: Path | None = None) -> str:
    """What the model has left of `steps`. Returns "finished", or why the model stops for now."""
    pause = pause or pause_file(root)
    if turn is None:
        def turn(r, m, mods, argv):
            return run_turn(r, m, mods, argv, pause)
    for name, modules, preset in steps:
        before = None
        while True:
            run_id, left = find_run(db, preset, modules, model, mock)
            if run_id and not left:
                break
            if pause.exists():
                return PAUSED
            if run_id and left == before:
                return f"{name}: no progress with {left} trials left; look at the messages above"
            creating = None
            if not run_id:
                # one creator at a time, across processes: run ids have one-second resolution, and the run created
                # holds every cloud model's trials, so the others then resume it instead of creating their own
                creating = creation_lock(root, mock)
                run_id, left = find_run(db, preset, modules, model, mock)
                if run_id:
                    creating.close()
                    creating = None
                    continue
            before = left if run_id else None
            argv = (["--resume", run_id] if run_id else
                    ["--module", ",".join(modules), "--preset", preset, "--models", model, "--seed", SEED])
            # a new run holds THIS model only: a run with every model made the other models' trials look new, so their
            # finished tests were run again (30 Nov 2026: P2, P3 and P1 of four models duplicated)
            argv += ["--no-analyze"] + (["--mock"] if mock else [])
            print(f"CLOUD: {model} -> {name} ({left} trials left)", flush=True)
            if creating is None:
                code = turn(root, model, modules, argv)
            else:
                code = turn_releasing_once_created(turn, creating, root, db, model, modules, preset, mock, argv)
            if code == EXIT_QUOTA:
                return f"{name}: daily limit reached; run the same command again later (usually the next day)"
            if code == EXIT_UNAVAILABLE:
                return f"{name}: the provider is unavailable; run the same command again later"
            if code != 0:
                return f"{name}: stopped with exit code {code}; look at the messages above"
            if not find_run(db, preset, modules, model, mock)[0]:
                return f"{name}: no run was created; look at the messages above"
    return "finished"


def creation_lock(root: Path, mock: bool):
    """Wait for, then hold, the right to create a new cloud run."""
    path = root / "data" / f"cloud_create{'_mock' if mock else ''}.lock"
    while (handle := try_lock(path)) is None:
        time.sleep(0.5)
    return handle


def turn_releasing_once_created(turn, creating, root, db, model, modules, preset, mock, argv) -> int:
    """Run a turn that creates a run, and let the next creator go as soon as the run exists (or the turn ends)."""
    ended = threading.Event()

    def watch() -> None:
        while not ended.is_set() and not find_run(db, preset, modules, model, mock)[0]:
            ended.wait(1)
        creating.close()

    watcher = threading.Thread(target=watch, daemon=True)
    watcher.start()
    try:
        return turn(root, model, modules, argv)
    finally:
        ended.set()
        watcher.join()


def by_provider(root: Path, models: list[str]) -> dict[str, list[str]]:
    """{provider: its models, in the given order}. Each provider has its own limits, so they can run side by side;
    one provider's models run one after another (OpenRouter's free limit, for one, is shared by all its models)."""
    cfg = yaml.safe_load((root / "config.yaml").read_text(encoding="utf-8"))["models"]
    out: dict[str, list[str]] = {}
    for model in models:
        out.setdefault(cfg[model]["provider"], []).append(model)
    return out


def run_pass(root: Path, db: Path, mock: bool, models: list[str], turn=None) -> dict[str, str]:
    """The whole queue: one worker per provider, side by side, each skipping a model another process is running."""
    stops: dict[str, str] = {}

    def worker(group: list[str]) -> None:
        for model in group:
            if pause_file(root).exists():
                stops[model] = PAUSED
                return
            handle = claim(root, model, "queue", mock)
            if handle is None:
                stops[model] = "being run on its own by another process: skipped in this pass"
                continue
            try:
                stops[model] = one_model(root, db, model, mock, turn=turn)
            except Exception as e:  # noqa: BLE001 - one provider's failure must not stop the others
                stops[model] = f"stopped by an error: {e!r}"
            finally:
                release(root, model, handle, mock)
            if stops[model] == PAUSED:
                return

    workers = [threading.Thread(target=worker, args=(group,), name=provider)
               for provider, group in by_provider(root, models).items()]
    for w in workers:
        w.start()
    for w in workers:
        w.join()
    return {m: stops[m] for m in models if m in stops}


def older_queue_running(root: Path, mock: bool = False) -> bool:
    """A whole queue that predates model locks: it may reach any model, so no model can be run on its own beside it."""
    handle = try_lock(root / "data" / f"cloud_queue{'_mock' if mock else ''}.lock")
    if handle is not None:
        handle.close()
        return False
    return not (root / "data" / f"cloud_queue{'_mock' if mock else ''}.pausable").exists()


def main() -> int:
    ap = argparse.ArgumentParser(description="Start or resume the cloud tests")
    ap.add_argument("--list", action="store_true", help="only show what is left; no model is called")
    ap.add_argument("--first", choices=MODELS, help="start the whole queue with this model, then the others of its provider")
    ap.add_argument("--only", choices=MODELS, help="run only this model, on its own, now")
    ap.add_argument("--step", choices=sorted(STEP_KEYS), help="with --only: only this test (P1P4 = P1 and P4)")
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
    if args.step and not args.only:
        raise SystemExit("--step needs --only MODEL")

    if args.only:
        if older_queue_running(root, args.mock):
            raise SystemExit("NOT STARTED: an older cloud queue is running and may reach this model. Stop it first "
                             "(Ctrl+C in its window; everything done is saved).")
        handle = claim(root, args.only, "single", args.mock)
        if handle is None:
            raise SystemExit(f"NOT STARTED: {args.only} is already being run by another process.")
        pause = pause_file(root, args.only)
        pause.unlink(missing_ok=True)  # starting is resuming
        steps = [STEP_KEYS[args.step]] if args.step else STEPS
        try:
            why = one_model(root, db, args.only, args.mock, steps=steps, pause=pause)
        finally:
            release(root, args.only, handle, args.mock)
        print(f"\nCLOUD: {args.only}: {why}")
        print("What is left:\n" + "\n".join(remaining(db, args.mock)))
        return 0

    lock = only_one_copy(root / "data" / f"cloud_queue{'_mock' if args.mock else ''}.lock")
    pause_file(root).unlink(missing_ok=True)  # starting the queue is resuming it
    marker = root / "data" / f"cloud_queue{'_mock' if args.mock else ''}.pausable"  # for the page: obeys a pause
    marker.write_text("obeys pause and model locks")
    atexit.register(marker.unlink, missing_ok=True)
    stops = run_pass(root, db, args.mock, order(args.first))
    print("\nCLOUD: this pass is over.\n" + "\n".join(f"  {m:18s} {why}" for m, why in stops.items()))
    print("What is left:\n" + "\n".join(remaining(db, args.mock)))
    lock.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
