"""One live page for the whole study: every model, every test (P1 to P4), cloud and local, with every planned step.

    python live_overview.py                                  # -> http://localhost:8767
    python live_overview.py --root "G:/EXPERIENCE IA"        # watch the runs of another checkout

A step with no run yet is shown as planned, with what it waits for (docs/plan_full_study.md). Progress only: the page
never shows what the models answered. It opens the SQLite databases read-only (safe while runs are writing) and never
starts, stops or changes a run. Standard library and PyYAML only.
"""
from __future__ import annotations

import argparse
import datetime as dt
import html
import json
import sqlite3
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import yaml

DATABASES = ("data/arena.sqlite", "data/arena_local.sqlite")
# column key, name on the page, question. The key is the module code of the runs; "R" groups RM, RP and RZ.
TESTS = (("LA", "P1", "Does a model follow a wrong majority?"),
         ("LB", "P2", "Does it obey more through a chain of command?"),
         ("LC1", "P3", "Does it drop the member who is right?"),
         ("LC2", "P4", "What happens to a colony without its dissenter?"),
         ("R", "Extra", "3 published studies (Bench R). Not a test of P1 to P4"))
NAMES = {key: name for key, name, _ in TESTS}
# every step each model has to go through: (stage, planned trials per model)
STEPS = {"LA": (("Pilot", 352),), "LB": (("Screen", 36), ("Pilot", 120)), "LC1": (("Screen", 60), ("Pilot", 120)),
         "LC2": (("Pilot", 6),), "R": (("Replication", 50),)}
# what a planned step waits for (the order of docs/plan_full_study.md)
AFTER = {
    ("cloud", "LC1", "Pilot"): "after this model's P2 pilot",
    ("cloud", "LA", "Pilot"): "after this model's P3 pilot. Takes several days (daily limits)",
    ("cloud", "LC2", "Pilot"): "same run as P1",
    ("cloud", "R", "Replication"): "after this model's P1 and P4",
    ("local", "LB", "Screen"): "after the local P1 + P4 run",
    ("local", "LC1", "Screen"): "same run as the P2 screen",
    ("local", "LB", "Pilot"): "after the local screen",
    ("local", "LC1", "Pilot"): "after the local P2 pilot",
    ("local", "R", "Replication"): "after the local P3 pilot",
}
CLOUD = ("gpt-oss-20b", "gpt-oss-120b", "qwen3.8-27b", "gemini-flash-lite")
STAGE = {"bench-screen": "Screen", "bench-cloud-p2": "Pilot", "bench-cloud": "Pilot", "bench-local": "Pilot",
         "bench-p1p4": "Pilot", "replic-cloud": "Replication"}
# runs stopped on purpose and not to be analysed (docs/DEVLOG.md, 29 Nov 2026)
SET_ASIDE = {"20261129-160304-bench-local-LALC2"}
ACTIVE_S = 180  # a run that made no call for this long is shown as not running (rate-limit waits are under a minute)
LABELS = {"running": "RUNNING", "waiting": "WAITING ITS TURN", "paused": "PAUSED, unfinished: to be resumed",
          "finished": "FINISHED"}


def column(module: str) -> str:
    return "R" if module in ("RM", "RP", "RZ") else module


def read_db(path: Path, now: dt.datetime) -> list[dict]:
    """One entry per run x test x model, with its progress and what it is doing."""
    if not path.exists():
        return []
    conn = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=5)
    try:
        out = []
        runs = conn.execute("SELECT run_id, preset, status FROM runs WHERE mock = 0 ORDER BY run_id").fetchall()
        for run_id, preset, run_status in runs:
            if run_id in SET_ASIDE:
                continue
            last = conn.execute("SELECT created_at, model_id, trial_id FROM calls WHERE run_id = ? "
                                "ORDER BY id DESC LIMIT 1", (run_id,)).fetchone()
            # a run that ended or paused says so in its status; a killed one keeps "running", hence the age of its calls
            active = (run_status == "running" and bool(last)
                      and (now - dt.datetime.fromisoformat(last[0])).total_seconds() < ACTIVE_S)
            cells: dict = {}
            for module, spec, status in conn.execute("SELECT module, spec_json, status FROM trials WHERE run_id = ?",
                                                     (run_id,)):
                c = cells.setdefault((column(module), json.loads(spec)["model"]), {})
                c[status] = c.get(status, 0) + 1
            current = None
            if active:
                module = next((m for m in ("LA", "LB", "LC1", "LC2", "RM", "RP", "RZ")
                               if f"-{m}-" in last[2] or last[2].startswith(f"gate-{m}-")), None)
                current = (column(module or ""), last[1])
            for (module, model), c in cells.items():
                total = sum(c.values())
                done, excluded, failed = c.get("done", 0), c.get("excluded", 0), c.get("failed", 0)
                left = total - done - excluded - failed
                if current == (module, model):
                    state = "running"
                elif left == 0:
                    state = "finished"
                elif active:
                    state = "waiting"
                else:
                    state = "paused"
                out.append({"run": run_id, "stage": STAGE.get(preset, preset), "module": module, "model": model,
                            "total": total, "excluded": excluded, "failed": failed, "left": left, "state": state})
        return out
    finally:
        conn.close()


def screen_verdicts(root: Path) -> dict:
    """{(run, module, model): passed?} from the screen.json of each screen (a run in progress has none yet)."""
    out = {}
    for path in (root / "results").glob("*/screen.json"):
        res = json.loads(path.read_text(encoding="utf-8"))
        for module, m in res["modules"].items():
            for model in m["rows"]:
                out[(res["run_id"], module, model)] = model in m["passed"]
    return out


def model_lists(root: Path) -> list[tuple[str, str, list[str]]]:
    presets = yaml.safe_load((root / "config.yaml").read_text(encoding="utf-8"))["presets"]
    return [("cloud", "Cloud models (free API)", list(CLOUD)),
            ("local", "Local models (your graphics card)", list(presets["bench-screen-wide"]["bench"]["models"]))]


def run_box(r: dict, verdict: bool | None) -> str:
    extra = []
    if r["excluded"]:
        extra.append(f"{r['excluded']} excluded")
    if r["failed"]:
        extra.append(f"{r['failed']} failed")
    if r["stage"] == "Screen" and verdict is not None:
        extra.append("screen PASSED" if verdict else
                     "not passed yet (unfinished)" if r["left"] else "screen NOT passed")
    processed = r["total"] - r["left"]
    return (f"<div class='step {r['state']}' title='{html.escape(r['run'])}'><b>{html.escape(r['stage'])}</b> "
            f"{processed}/{r['total']}<progress max='{r['total']}' value='{processed}'></progress>"
            f"<small>{LABELS[r['state']]}{' · ' + ', '.join(extra) if extra else ''}</small></div>")


def planned_box(group: str, module: str, stage: str, size: int, screens: list[tuple[dict, bool | None]]) -> str:
    """A step that has no run yet. A P2 or P3 pilot also depends on the model's screen."""
    css, label, notes = "planned", "PLANNED", []
    if stage == "Pilot" and any(s == "Screen" for s, _ in STEPS[module]):
        if any(v for _, v in screens):
            notes.append("screen passed")
        elif any(v is False and not r["left"] for r, v in screens):
            css, label = "wont", "WILL NOT RUN: failed its screen"
        else:
            notes.append("only if it passes its screen")
    if css == "planned":
        notes.append(AFTER.get((group, module, stage), "queued"))
    return (f"<div class='step {css}'><b>{stage}</b> 0/{size}<small><br>{label}"
            f"{' · ' + ' · '.join(notes) if notes else ''}</small></div>")


def render(root: Path) -> str:
    now = dt.datetime.now(dt.timezone.utc)
    rows = [r for db in DATABASES for r in read_db(root / db, now)]
    verdicts = screen_verdicts(root)
    esc = html.escape
    running = [r for r in rows if r["state"] == "running"]
    now_html = "".join(
        f"<li><b>{esc(r['model'])}</b>: {NAMES.get(r['module'], r['module'])} {r['stage'].lower()}, "
        f"{r['total'] - r['left']}/{r['total']}</li>" for r in running) or "<li>No call in the last 3 minutes.</li>"
    tables = []
    for group, title, models in model_lists(root):
        body = []
        for model in models:
            mine = [r for r in rows if r["model"] == model]
            busy = any(r["state"] == "running" for r in mine)
            queued = any(r["state"] == "waiting" for r in mine)
            who = "running" if busy else "waiting" if queued else "idle"
            tds = [f"<th>{esc(model)}<br><span class='tag {who}-tag'>{who.upper()}</span></th>"]
            for module, *_ in TESTS:
                parts = [] if any(s == "Screen" for s, _ in STEPS[module]) or module == "R" else [
                    "<small class='noscreen'>This test has no screen</small>"]
                screens = [(r, verdicts.get((r["run"], module, model)))
                           for r in mine if r["module"] == module and r["stage"] == "Screen"]
                for stage, size in STEPS[module]:
                    runs = [r for r in mine if r["module"] == module and r["stage"] == stage]
                    parts += ([run_box(r, verdicts.get((r["run"], module, model))) for r in runs]
                              or [planned_box(group, module, stage, size, screens)])
                tds.append(f"<td>{''.join(parts)}</td>")
            body.append(f"<tr>{''.join(tds)}</tr>")
        head = "".join(f"<th>{name}<br><small>{question}</small></th>" for _, name, question in TESTS)
        tables.append(f"<h2>{title}</h2><table><tr><th>Model</th>{head}</tr>{''.join(body)}</table>")
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8"><meta http-equiv="refresh" content="5">
<title>Study overview</title><style>
body{{font:13px system-ui,sans-serif;margin:16px;background:#111;color:#eee}} h1{{margin:0 0 4px}}
table{{border-collapse:collapse;width:100%;table-layout:fixed}}
th,td{{border:1px solid #333;padding:5px;vertical-align:top;text-align:left;overflow-wrap:anywhere}}
.step{{margin-bottom:5px;padding:3px 5px;border-left:4px solid #666}} .step progress{{width:100%;display:block}}
.running{{border-color:#3c6;background:#143222}} .waiting{{border-color:#da3;background:#33290f}}
.paused{{border-color:#e65;background:#361a17}} .finished{{border-color:#59d}}
.planned{{border-left-style:dashed;border-color:#99a;background:#1c1c24}} .wont{{border-color:#555;color:#888}}
.tag{{font-size:11px;padding:1px 5px;border-radius:3px;border:1px solid #555}}
.running-tag{{border-color:#3c6;color:#7e9}} .waiting-tag{{border-color:#da3;color:#ec6}} .idle-tag{{color:#999}}
small{{color:#aaa}} .noscreen{{display:block;margin-bottom:4px}}</style></head><body>
<h1>Study overview</h1><p>Progress only, no answers. Updated {dt.datetime.now():%H:%M:%S}, every 5 s.
"x/y" = trials processed (done, excluded or failed) of those planned; solo checks are not counted.
Every step is exploratory. Confirmation tests come later: each needs its own plan, fixed before it starts.</p>
<h3>Working now</h3><ul>{now_html}</ul>{''.join(tables)}</body></html>"""


def make_server(root: Path, port: int) -> ThreadingHTTPServer:
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            try:
                code, body = 200, render(root).encode()
            except Exception as e:  # noqa: BLE001 - a busy database must not end the monitor; the page reloads
                code, body = 503, f"<meta http-equiv=refresh content=5>Retrying: {html.escape(repr(e))}".encode()
            self.send_response(code)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    return ThreadingHTTPServer(("127.0.0.1", port), Handler)


def main() -> None:
    ap = argparse.ArgumentParser(description="One live page for every model and test")
    ap.add_argument("--root", default=str(Path(__file__).parent), help="checkout whose data/ and results/ to watch")
    ap.add_argument("--port", type=int, default=8767)
    args = ap.parse_args()
    server = make_server(Path(args.root), args.port)
    print(f"Study overview: http://localhost:{args.port}  (Ctrl+C to stop)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
