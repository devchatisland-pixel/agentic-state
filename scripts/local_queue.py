"""Runs the local part of the study MODEL BY MODEL, in the order of the overview table: each model does P1, P2, P3 and
P4 before the next model starts (docs/plan_full_study.md).

    python scripts/local_queue.py --root "G:/EXPERIENCE IA" --p1p4 RUN_ID

Only the order changes. There is still ONE run per step (P1 + P4, P2, P3) with the presets the cloud models use; each
"turn" resumes that run for one model and leaves the others pending. Safe to stop and start again: finished turns are
skipped, and the run ids are kept in data/local_queue.json.
"""
from __future__ import annotations

import argparse
import json
import re
import sqlite3
import subprocess
import sys
from pathlib import Path

import yaml

SEED = "20261129"
CONFIG_LOCAL = "data/config_local.yaml"
DONE = ("done", "excluded", "failed")


def child(root: Path, model: str, modules: list[str], argv: list[str]) -> int:
    """One turn: run_experiment of `root`, with Bench L limited to one model and some of the run's modules."""
    sys.path.insert(0, str(root))
    import run_experiment
    from arena.bench import runner

    run_models, run = runner.BenchRunner.run_models, runner.BenchRunner.run
    runner.BenchRunner.run_models = lambda self, mods: [m for m in run_models(self, mods) if m == model]
    runner.BenchRunner.run = lambda self, mods, *a, **k: run(self, [m for m in mods if m in modules], *a, **k)
    return run_experiment.main(argv)


class Queue:
    def __init__(self, root: Path, mock: bool):
        self.root, self.mock = root, mock
        self.use_local = not mock and (root / CONFIG_LOCAL).exists()
        cfg = yaml.safe_load((root / (CONFIG_LOCAL if self.use_local else "config.yaml")).read_text(encoding="utf-8"))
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
        finally:
            conn.close()
        return sum(1 for m, spec, st in rows if m in modules and st not in DONE and json.loads(spec)["model"] == model)

    def turn(self, key: str, model: str, modules: list[str], create: list[str], label: str) -> None:
        """Finish `modules` for `model` in the step's run, creating the run (with every local model) if needed."""
        before = None
        while True:
            if key in self.state:
                left = self.pending(self.state[key], model, modules)
                if not left:
                    return
                if left == before:
                    raise SystemExit(f"STOPPED: {label} of {model} made no progress ({left} trials left).")
                if before is not None:
                    print(f"QUEUE: {label} of {model} hit a time cap with {left} trials left: resuming", flush=True)
                argv = ["--resume", self.state[key]]
                before = left
            else:
                argv = create + ["--models", ",".join(self.models), "--seed", SEED]
            argv += self.common() + ["--no-analyze"]
            print(f"QUEUE: {model} -> {label}", flush=True)
            proc = subprocess.Popen([sys.executable, "-u", str(Path(__file__).resolve()), "--root", str(self.root),
                                     "--child", model, ",".join(modules), *argv], cwd=self.root,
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


def main() -> int:
    if "--child" in sys.argv:
        i = sys.argv.index("--child")
        root = Path(sys.argv[sys.argv.index("--root") + 1])
        return child(root, sys.argv[i + 1], sys.argv[i + 2].split(","), sys.argv[i + 3:])
    ap = argparse.ArgumentParser(description="The local study, model by model")
    ap.add_argument("--root", default=str(Path(__file__).resolve().parents[1]), help="checkout to run in")
    ap.add_argument("--p1p4", metavar="RUN_ID", help="the P1 + P4 run already started (first start only)")
    ap.add_argument("--models", help="only these models (for a test with --mock)")
    ap.add_argument("--mock", action="store_true", help="simulated replies")
    args = ap.parse_args()
    q = Queue(Path(args.root).resolve(), args.mock)
    if args.p1p4:
        if q.state.get("p1p4", args.p1p4) != args.p1p4:
            raise SystemExit(f"{q.state_file} already names another P1 + P4 run: {q.state['p1p4']}")
        q.save("p1p4", args.p1p4)
    for model in (args.models.split(",") if args.models else q.models):
        q.one_model(model)
    for run_id in q.state.values():  # reports are rebuilt once, at the end
        subprocess.run([sys.executable, "run_experiment.py", "--analyze", run_id, *q.common()], cwd=q.root, check=False)
    print(f"QUEUE: finished. Runs: {q.state}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
