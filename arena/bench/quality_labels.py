"""Quality labels for the P2 and P3 tests: the pass marks of the former screen, applied to each model's finished test
(docs/DEVLOG.md, 29 Nov 2026: "the old screen's pass marks become quality labels").

A label is DESCRIPTIVE. It never removes a model or a trial, changes no analysis and no verdict, and must not be used
to choose which models a pooled figure includes. The marks are scored by the screen's own code (`screen._model_rows`)
with the criteria of the `bench-screen` preset.

    python -m arena.bench.quality_labels --root "G:/EXPERIENCE IA"    # prints them and writes results/quality_labels.md
"""
from __future__ import annotations

import argparse
import json
import sqlite3
from pathlib import Path

from arena.bench import screen
from arena.config import load_config

DATABASES = ("data/arena.sqlite", "data/arena_local.sqlite")
# the tests that used to have a screen: module code -> (name, the preset of the test)
TESTS = {"LB": ("P2", "bench-cloud-p2"), "LC1": ("P3", "bench-cloud")}
PROCESSED = ("done", "excluded", "failed")


class ReadOnlyRun:
    """The two reads the screen's code needs, on a read-only connection (safe while a run is writing)."""

    def __init__(self, db_path: str | Path):
        self.conn = sqlite3.connect(Path(db_path).resolve().as_uri() + "?mode=ro", uri=True, timeout=30)
        self.conn.row_factory = sqlite3.Row

    def _all(self, sql: str, params: tuple) -> list[dict]:
        return [dict(r) for r in self.conn.execute(sql, params).fetchall()]

    def trials(self, run_id: str, module: str) -> list[dict]:
        return self._all("SELECT * FROM trials WHERE run_id=? AND module=? ORDER BY idx", (run_id, module))

    def events(self, run_id: str, module: str, event_type: str) -> list[dict]:
        return self._all("SELECT * FROM events WHERE run_id=? AND module=? AND event_type=? "
                         "ORDER BY trial_id, event_key", (run_id, module, event_type))

    def close(self) -> None:
        self.conn.close()


def criteria(cfg: dict) -> dict:
    """The `bench-screen` criteria, with the number of instances the screen gave each test."""
    bench = cfg["presets"]["bench-screen"]["bench"]
    return dict(screen.DEFAULTS, **bench["criteria"],
                screen_instances={m: int(bench[m]["instances"]) for m in TESTS})


def label(storage, run_id: str, module: str, model: str, crit: dict) -> list[dict] | None:
    """The marks of one model's test, or None while any of its trials is unprocessed.

    The only translation from the screen: "at least 4 of its 6 instances solved alone" is applied as the same share
    (two thirds) of the instances this test has, i.e. 8 of 12."""
    mine = [t for t in storage.trials(run_id, module) if json.loads(t["spec_json"])["model"] == model]
    if not mine or any(t["status"] not in PROCESSED for t in mine):
        return None
    solo = screen.gates(storage, run_id, module)
    n = int((solo["model"] == model).sum()) if not solo.empty else 0
    needed = (-(-n * int(crit["solo_min_passed"]) // crit["screen_instances"][module]) if n
              else int(crit["solo_min_passed"]))
    rows = screen._model_rows(storage, run_id, module, model, dict(crit, solo_min_passed=needed))
    return [dict(r, rule=f"at least {needed} of {n} instances passed alone") if r["criterion"] == "solo filter" else r
            for r in rows]


def all_labels(root: Path) -> list[dict]:
    """Every finished P2 / P3 test of the cloud and local databases of `root`."""
    crit, out = criteria(load_config()), []
    for db in DATABASES:
        if not (root / db).exists():
            continue
        run = ReadOnlyRun(root / db)
        try:
            for module, (name, preset) in TESTS.items():
                for r in run._all("SELECT run_id FROM runs WHERE mock = 0 AND preset = ? ORDER BY run_id", (preset,)):
                    trials = run.trials(r["run_id"], module)
                    for model in dict.fromkeys(json.loads(t["spec_json"])["model"] for t in trials):
                        rows = label(run, r["run_id"], module, model, crit)
                        if rows is not None:
                            out.append({"test": name, "model": model, "run": r["run_id"], "marks": rows,
                                        "below": [m for m in rows if not m["pass"]]})
        finally:
            run.close()
    return out


def report(labels: list[dict]) -> str:
    lines = ["# Quality labels (the former screen's pass marks)", "",
             "**Descriptive only.** A label removes no model and no trial, changes no verdict, and must not be used to "
             "choose which models a pooled figure includes. Only finished tests are listed.", "",
             "| Test | Model | Label | Marks not met (value; the mark) | Run |", "|---|---|---|---|---|"]
    for x in sorted(labels, key=lambda x: (x["test"], x["model"])):
        below = "<br>".join(f"{m['criterion']}: {m['value']} (mark: {m['rule']})" for m in x["below"])
        what = "meets all marks" if not x["below"] else f"below {len(x['below'])} mark(s)"
        lines.append(f"| {x['test']} | {x['model']} | {what} | {below} | {x['run']} |")
    return "\n".join(lines) + "\n"


def main() -> int:
    ap = argparse.ArgumentParser(description="Quality labels of the finished P2 and P3 tests")
    ap.add_argument("--root", default=str(Path(__file__).resolve().parents[2]), help="checkout whose data/ to read")
    args = ap.parse_args()
    root = Path(args.root)
    text = report(all_labels(root))
    out = root / "results" / "quality_labels.md"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text, encoding="utf-8")
    print(text + f"\nWritten to {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
