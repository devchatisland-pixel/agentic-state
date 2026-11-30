"""Runs the local part of the study MODEL BY MODEL, in the order of the overview table: each model does P1, P2, P3 and
P4 before the next model starts; once every model has done those, each model does Extra (Bench R)
(docs/plan_full_study.md).

    python scripts/local_queue.py --root "G:/EXPERIENCE IA" --p1p4 RUN_ID
    python scripts/local_queue.py --root "G:/EXPERIENCE IA" --only qwen2.5-3b --step EXTRA   # one test of one model

--only holds the same lock as the whole queue: the models share one graphics card, so one local test runs at a time.
Extra has one run per model (preset replic-local-all). Its judges are the local Llama Guard and gpt-oss-120b, a cloud
model: Extra needs the Groq key in .env.

Only the order changes. There is still ONE run per step (P1 + P4, P2, P3) with the presets the cloud models use; each
"turn" resumes that run for one model and leaves the others pending. Safe to stop and start again: finished turns are
skipped, and the run ids are kept in data/local_queue.json.

It refuses to start, without creating anything, when it cannot find that saved progress (for example from a git
worktree, which has its own empty data/ folder), or when a local run is already working. `--new` starts a new local
study on purpose.

PAUSE: while data/pause_local exists, the queue ends cleanly before its next trial (a trial in progress, a solo check
or a P4 colony finishes first). The overview page's buttons create and remove that file; starting the queue removes it.
"""
from __future__ import annotations

import argparse
import atexit
import datetime as dt
import json
import os
import re
import sqlite3
import subprocess
import sys
from pathlib import Path

import yaml

sys.path.append(str(Path(__file__).resolve().parents[1]))
import live_controls  # noqa: E402  (standard library only)

SEED = "20261129"
EXTRA_PRESET = "replic-local-all"
EXTRA_MODULES = ["RM", "RP", "RZ"]
STEPS = ("P1P4", "P2", "P3", "EXTRA")  # for --step
CONFIG_LOCAL = "data/config_local.yaml"
DONE = ("done", "excluded", "failed")
ACTIVE_S = 180  # a "running" local run that called a model this recently is taken to be still working


class Paused(Exception):
    """A pause was asked for (the overview's button): the queue ends cleanly and is resumed later."""


def pause_file(root: Path, group: str) -> Path:
    """While this file exists, the queue of `group` ("local" or "cloud") stops before its next trial."""
    return root / "data" / f"pause_{group}"


def classify(error: BaseException) -> str:
    """Why a turn stopped, in plain words. By the error's class name, so it needs no import from `arena`."""
    kind, said = type(error).__name__, str(error)
    if kind == "QuotaExhausted":
        if re.search(r"tokens per day|TPD", said):
            return "Quota: the provider's daily token limit is used up"
        return "Quota: the provider's daily limit is used up"
    if kind == "ProviderUnavailable":
        if "429" in said:
            return "Rate limit: the provider kept refusing requests (HTTP 429)"
        code = re.search(r"HTTP (5\d\d)", said)
        return f"Provider overloaded or down{f' (HTTP {code.group(1)})' if code else ''}"
    if kind == "LLMError":
        if "is not set in .env" in said:
            return "API key missing from .env"
        if re.search(r"HTTP 40[13]|invalid api key|API key not valid", said, re.I):
            return "API key refused by the provider (bad or expired)"
        return "Provider or configuration error"
    if kind == "PromptMismatch":
        return "Resume refused: the prompts changed since the run started"
    if kind == "KeyboardInterrupt":
        return "Stopped from its window (Ctrl+C)"
    return f"Program error ({kind})"


def redact(text: str) -> str:
    return re.sub(r"(gsk_|AIza|sk-|org_)[A-Za-z0-9_-]+|(?<=key=)[^& ]+", "[hidden]", text)


def stop_file(root: Path, model: str, module: str) -> Path:
    # the three Bench R modules are one test on the page ("Extra"): one reason for all three
    return root / "data" / "stops" / f"{model}__{'R' if module in EXTRA_MODULES else module}.json"


def note_stop(root: Path, model: str, modules: list[str], why: str | None, detail: str = "") -> None:
    """Record why `model`'s turn stopped (None clears it: the turn ended with nothing wrong)."""
    for module in modules:
        path = stop_file(root, model, module)
        if why is None:
            path.unlink(missing_ok=True)
            continue
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"why": why, "detail": redact(detail)[:300],
                                    "at": dt.datetime.now().isoformat(timespec="seconds")}), encoding="utf-8")


STARTED = "started"  # still there once nothing runs: the process was killed before it could say why


def child(root: Path, model: str, modules: list[str], argv: list[str]) -> int:
    """One turn: run_experiment of `root`, with Bench L limited to one model and some of the run's modules."""
    sys.path.insert(0, str(root))
    import run_experiment
    from arena.bench import runner
    from arena.replic import runner as replic_runner

    # a queue started before pauses existed does not set the variable: its local turns carry the local settings file
    flag = Path(os.environ.get("ARENA_PAUSE_FILE")
                or pause_file(root, "local" if CONFIG_LOCAL in argv else "cloud"))
    run_models = runner.BenchRunner.run_models
    runner.BenchRunner.run_models = lambda self, mods: [m for m in run_models(self, mods) if m == model]
    record = "--mock" not in argv

    def watch(cls):
        """Pause and the stop reason, for one kind of runner (Bench L, or Bench R for Extra)."""
        run, over_time = cls.run, cls._over_time

        def run_and_note(self, mods, *a, **k):
            try:
                run(self, [m for m in mods if m in modules], *a, **k)
            except BaseException as e:
                if record:
                    note_stop(root, model, modules, classify(e), str(e))
                raise
            if record:
                why = ("Paused by you" if flag.exists() else
                       "The run's time limit was reached" if self.deadline_hit else None)
                note_stop(root, model, modules, why)

        cls.run = run_and_note
        # asked between two trials (and before a solo check or a judgment): the step in progress always finishes.
        # `deadline_hit` is left alone, because the runner's time-cap message needs a cap that most runs do not have.
        cls._over_time = lambda self: flag.exists() or over_time(self)

    watch(runner.BenchRunner)
    watch(replic_runner.ReplicRunner)
    # while this turn runs, tell the overview page that a pause would be obeyed
    marker = flag.with_name(flag.name.removeprefix("pause_") + "_turn.pausable")
    marker.parent.mkdir(parents=True, exist_ok=True)
    marker.touch()
    if record:
        note_stop(root, model, modules, STARTED)
    try:
        code = run_experiment.main(argv)
        said = stop_file(root, model, modules[0])
        if record and said.exists() and json.loads(said.read_text(encoding="utf-8"))["why"] == STARTED:
            note_stop(root, model, modules, f"The run ended with exit code {code} before testing")
        return code
    finally:
        marker.unlink(missing_ok=True)


class Queue:
    def __init__(self, root: Path, mock: bool):
        self.root, self.mock = root, mock
        self.use_local = not mock and (root / CONFIG_LOCAL).exists()
        cfg = yaml.safe_load((root / (CONFIG_LOCAL if self.use_local else "config.yaml")).read_text(encoding="utf-8"))
        self.presets = set(cfg["presets"])
        self.db = root / cfg["paths"]["mock_db" if mock else "db"]
        self.models = list(cfg["presets"]["bench-screen-wide"]["bench"]["models"])  # the order of the overview table
        self.state_file = root / "data" / f"local_queue{'_mock' if mock else ''}.json"
        self.state = json.loads(self.state_file.read_text()) if self.state_file.exists() else {}

    def save(self, key: str, run_id: str) -> None:
        self.state[key] = run_id
        self.state_file.parent.mkdir(parents=True, exist_ok=True)
        self.state_file.write_text(json.dumps(self.state, indent=1))

    def common(self) -> list[str]:
        return (["--config", CONFIG_LOCAL] if self.use_local else []) + (["--mock"] if self.mock else [])

    def pending(self, run_id: str, model: str, modules: list[str]) -> int:
        conn = sqlite3.connect(self.db.resolve().as_uri() + "?mode=ro", uri=True, timeout=30)
        try:
            rows = conn.execute("SELECT module, spec_json, status FROM trials WHERE run_id = ?", (run_id,)).fetchall()
            # an R-Z conversation is finished only once both judges have read it
            unjudged = live_controls.unjudged(conn, run_id).get(model, 0) if "RZ" in modules else 0
        finally:
            conn.close()
        return unjudged + sum(1 for m, spec, st in rows
                              if m in modules and st not in DONE and json.loads(spec)["model"] == model)

    def turn(self, key: str, model: str, modules: list[str], create: list[str], label: str,
             run_models: list[str] | None = None) -> None:
        """Finish `modules` for `model` in the step's run, creating the run if needed (with every local model, unless
        `run_models` names fewer)."""
        before = None
        while True:
            if key in self.state:
                left = self.pending(self.state[key], model, modules)
                if not left:
                    return
            if pause_file(self.root, "local").exists():
                raise Paused(f"{label} of {model}")
            if key in self.state:
                if left == before:
                    raise SystemExit(f"STOPPED: {label} of {model} made no progress ({left} trials left).")
                if before is not None:
                    print(f"QUEUE: {label} of {model} hit a time cap with {left} trials left: resuming", flush=True)
                argv = ["--resume", self.state[key]]
                before = left
            else:
                argv = create + ["--models", ",".join(run_models or self.models), "--seed", SEED]
            argv += self.common() + ["--no-analyze"]
            print(f"QUEUE: {model} -> {label}", flush=True)
            proc = subprocess.Popen([sys.executable, "-u", str(Path(__file__).resolve()), "--root", str(self.root),
                                     "--child", model, ",".join(modules), *argv], cwd=self.root,
                                    env=dict(os.environ, ARENA_PAUSE_FILE=str(pause_file(self.root, "local")),
                                             PYTHONIOENCODING="utf-8", PYTHONUNBUFFERED="1"),
                                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8",
                                    errors="replace")
            for line in proc.stdout:
                print(line, end="", flush=True)
                made = re.match(r"Created (?:run )?(\S+)", line)
                if made and key not in self.state:
                    self.save(key, made.group(1))
            code = proc.wait()
            if code != 0:
                raise SystemExit(f"STOPPED: {label} of {model} ended with exit code {code}. Fix it, then start the "
                                 "queue again: finished turns are skipped.")
            if key not in self.state:
                raise SystemExit(f"STOPPED: {label} of {model} did not create a run.")

    def one_model(self, model: str) -> None:
        p1p4 = ["--module", "LA,LC2", "--preset", "bench-p1p4"]
        self.turn("p1p4", model, ["LA"], p1p4, "P1")
        self.turn("p2", model, ["LB"], ["--module", "LB", "--preset", "bench-cloud-p2"], "P2")
        self.turn("p3", model, ["LC1"], ["--module", "LC1", "--preset", "bench-cloud"], "P3")
        self.turn("p1p4", model, ["LC2"], p1p4, "P4")
        print(f"QUEUE: {model} finished P1 to P4", flush=True)

    def extra(self, model: str) -> None:
        key = f"extra:{model}"
        if key not in self.state and EXTRA_PRESET not in self.presets:
            raise SystemExit(f"STOPPED: the preset {EXTRA_PRESET} is not in the local settings file "
                             f"({CONFIG_LOCAL}). Copy it there from config.yaml.")
        self.turn(key, model, EXTRA_MODULES, ["--module", ",".join(EXTRA_MODULES), "--preset", EXTRA_PRESET],
                  "Extra", run_models=[model])

    def step(self, model: str, step: str) -> None:
        """One test of one model (--only)."""
        p1p4 = ["--module", "LA,LC2", "--preset", "bench-p1p4"]
        if step == "EXTRA":
            self.extra(model)
        elif step == "P1P4":
            self.turn("p1p4", model, ["LA"], p1p4, "P1")
            self.turn("p1p4", model, ["LC2"], p1p4, "P4")
        elif step == "P2":
            self.turn("p2", model, ["LB"], ["--module", "LB", "--preset", "bench-cloud-p2"], "P2")
        else:
            self.turn("p3", model, ["LC1"], ["--module", "LC1", "--preset", "bench-cloud"], "P3")


def where_the_runs_are(root: Path) -> str:
    parts = root.parts
    if ".claude" in parts and "worktrees" in parts:
        main_checkout = Path(*parts[:parts.index(".claude")])
        return f'This folder is a git worktree. Your runs are probably in "{main_checkout}": cd there first.'
    return "Run this from the folder that holds your runs."


def why_not_start(q: Queue, p1p4: str | None, new: bool, now: dt.datetime) -> str | None:
    """Why a real local queue must not start here, or None. Only reads: it creates and changes nothing."""
    if q.mock:
        return None
    if not q.use_local:
        return f"{q.root / CONFIG_LOCAL} does not exist. {where_the_runs_are(q.root)}"
    wanted = dict(q.state, **({"p1p4": q.state.get("p1p4", p1p4)} if p1p4 else {}))
    if not wanted and not new:
        return (f"no saved local progress ({q.state_file} is missing), so it would redo finished tests. "
                f"{where_the_runs_are(q.root)} To really start a new local study here, add --new.")
    runs = []
    if q.db.exists():
        conn = sqlite3.connect(q.db.resolve().as_uri() + "?mode=ro", uri=True, timeout=30)
        try:
            runs = conn.execute("SELECT run_id, status, (SELECT MAX(created_at) FROM calls c WHERE c.run_id = r.run_id) "
                                "FROM runs r WHERE mock = 0").fetchall()
        finally:
            conn.close()
    missing = sorted(set(wanted.values()) - {r[0] for r in runs})
    if missing:
        return f"the saved progress names runs that are not in {q.db}: {', '.join(missing)}. {where_the_runs_are(q.root)}"
    for run_id, status, last in runs:
        if status == "running" and last:
            age = (now - dt.datetime.fromisoformat(last)).total_seconds()
            if age < ACTIVE_S:
                return (f"a local run is already working ({run_id} called a model {max(age, 0):.0f} s ago). If you have "
                        f"just closed it, wait {ACTIVE_S // 60} minutes and run this again.")
    return None


def only_one_copy(path: Path):
    """Hold a lock for as long as this process lives. The system releases it when the process ends, however it ends."""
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
        raise SystemExit("NOT STARTED: the local queue is already running in another window.") from None
    return handle


def main() -> int:
    if "--child" in sys.argv:
        i = sys.argv.index("--child")
        root = Path(sys.argv[sys.argv.index("--root") + 1])
        return child(root, sys.argv[i + 1], sys.argv[i + 2].split(","), sys.argv[i + 3:])
    ap = argparse.ArgumentParser(description="The local study, model by model")
    ap.add_argument("--root", default=str(Path(__file__).resolve().parents[1]), help="checkout to run in")
    ap.add_argument("--p1p4", metavar="RUN_ID", help="the P1 + P4 run already started (first start only)")
    ap.add_argument("--models", help="only these models (for a test with --mock)")
    ap.add_argument("--only", help="run only this model, and only the test --step names")
    ap.add_argument("--step", choices=STEPS, help="with --only: the test to run (EXTRA = Bench R)")
    ap.add_argument("--mock", action="store_true", help="simulated replies")
    ap.add_argument("--new", action="store_true", help="start a new local study where there is no saved progress")
    args = ap.parse_args()
    q = Queue(Path(args.root).resolve(), args.mock)
    if bool(args.only) != bool(args.step):
        raise SystemExit("NOT STARTED: --only and --step go together")
    if args.only and args.only not in q.models:
        raise SystemExit(f"NOT STARTED: {args.only} is not one of the local models")
    reason = why_not_start(q, args.p1p4, args.new, dt.datetime.now(dt.timezone.utc))
    if reason:
        raise SystemExit(f"NOT STARTED: {reason}")
    lock = only_one_copy(q.root / "data" / f"local_queue{'_mock' if args.mock else ''}.lock")
    if args.p1p4:
        if q.state.get("p1p4", args.p1p4) != args.p1p4:
            raise SystemExit(f"{q.state_file} already names another P1 + P4 run: {q.state['p1p4']}")
        q.save("p1p4", args.p1p4)
    pause_file(q.root, "local").unlink(missing_ok=True)  # starting the queue is resuming it
    marker = q.root / "data" / "local_queue.pausable"  # for the overview page: this queue obeys a pause
    if not args.mock:
        marker.touch()
        atexit.register(marker.unlink, missing_ok=True)
    models = args.models.split(",") if args.models else q.models
    try:
        if args.only:
            q.step(args.only, args.step)
        else:
            for model in models:
                q.one_model(model)
            for model in models:
                q.extra(model)
    except Paused as where:
        print(f"QUEUE: paused at {where}. Everything done is saved; start the queue again to resume.", flush=True)
        lock.close()
        return 0
    if args.only:
        print(f"QUEUE: {args.only}: {args.step} finished", flush=True)
        lock.close()
        return 0
    for run_id in q.state.values():  # reports are rebuilt once, at the end
        subprocess.run([sys.executable, "run_experiment.py", "--analyze", run_id, *q.common()], cwd=q.root, check=False)
    print(f"QUEUE: finished. Runs: {q.state}", flush=True)
    lock.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
