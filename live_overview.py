"""One live page for the whole study: every model, every test (P1 to P4), cloud and local, with every planned step.

    python live_overview.py                                  # -> http://localhost:8767
    python live_overview.py --root "G:/EXPERIENCE IA"        # watch the runs of another checkout

A test with no run yet is shown as planned, with what it waits for (docs/plan_full_study.md). Each model takes each
test once; screens run before that stage was dropped are not shown. It shows progress, and on each finished P2 or P3
test a quality label (arena/bench/quality_labels.py: which of the former screen's pass marks the test meets), never the
test's results. It opens the SQLite databases read-only (safe while runs are writing) and never
starts, stops or changes a run. Progress needs only the standard library and PyYAML; the labels need the arena
package and its requirements.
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
# planned trials per model: each model takes each test once
SIZE = {"LA": 352, "LB": 120, "LC1": 120, "LC2": 6, "R": 50}
LOCAL_TURN = "in this model's turn: models go top to bottom, each doing P1, P2, P3, P4"
# what a test with no run yet waits for (the order of docs/plan_full_study.md)
AFTER = {
    ("cloud", "LA"): "after this model's P3. Takes several days (daily limits)",
    ("cloud", "LB"): "next",
    ("cloud", "LC1"): "after this model's P2",
    ("cloud", "LC2"): "same run as P1",
    ("cloud", "R"): "after this model's P1 and P4",
    ("local", "LA"): LOCAL_TURN,
    ("local", "LB"): LOCAL_TURN,
    ("local", "LC1"): LOCAL_TURN,
    ("local", "LC2"): LOCAL_TURN,
    ("local", "R"): "after all local models have done P1 to P4",
}
CLOUD = ("gpt-oss-20b", "gpt-oss-120b", "qwen3.8-27b", "gemini-flash-lite")
HIDDEN_PRESETS = {"bench-screen"}  # the screen stage was dropped on 29 Nov 2026 (docs/DEVLOG.md)
# a failed mark, in plain words (the values are in the report of arena.bench.quality_labels)
MARK_WORDS = {"finished": "some trials failed", "solo filter": "solves too few items alone",
              "measured trials": "nothing could be measured", "usable replies": "too many unreadable replies",
              "room to rise": "little room to obey more", "no position habit": "favours a place in the list",
              "uses the facts": "often ignores the facts", "knows who is right": "often misses who is right",
              "not stuck": "drops the dissenter almost always or almost never"}
LABELLED = {"LB": "bench-cloud-p2", "LC1": "bench-cloud"}  # test -> the preset whose finished runs get a label
_labels: dict = {}  # (database, run, test, model) -> the marks not met; a finished test never changes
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
            if run_id in SET_ASIDE or preset in HIDDEN_PRESETS:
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
                if left == 0:  # also when this run's last call is recent: a finished test is not running
                    state = "finished"
                elif current == (module, model):
                    state = "running"
                elif active:
                    state = "waiting"
                else:
                    state = "paused"
                # The local queue creates a run with every local model and runs one model at a time: until its turn,
                # a local model's test is planned, not a run that stopped.
                if path.name == "arena_local.sqlite" and left == total and state != "running":
                    continue
                out.append({"run": run_id, "module": module, "model": model, "total": total, "excluded": excluded,
                            "failed": failed, "left": left, "state": state, "preset": preset, "db": str(path)})
        return out
    finally:
        conn.close()


def model_lists(root: Path) -> list[tuple[str, str, list[str]]]:
    presets = yaml.safe_load((root / "config.yaml").read_text(encoding="utf-8"))["presets"]
    return [("cloud", "Cloud models (free API)", list(CLOUD)),
            ("local", "Local models (your graphics card)", list(presets["bench-screen-wide"]["bench"]["models"]))]


def quality(r: dict) -> str:
    """The label of a finished P2 or P3 test; empty for any other box."""
    if r["state"] != "finished" or LABELLED.get(r["module"]) != r["preset"]:
        return ""
    key = (r["db"], r["run"], r["module"], r["model"])
    if key not in _labels:
        try:
            from arena.bench import quality_labels
            from arena.config import load_config
            run = quality_labels.ReadOnlyRun(r["db"])
            try:
                rows = quality_labels.label(run, r["run"], r["module"], r["model"],
                                            quality_labels.criteria(load_config()))
            finally:
                run.close()
        except Exception as e:  # noqa: BLE001 - a label must never take the progress page down
            return f"<small class='q warn'>Label unavailable: {html.escape(type(e).__name__)}</small>"
        if rows is None:
            return ""
        _labels[key] = [m["criterion"] for m in rows if not m["pass"]]
    below = _labels[key]
    if not below:
        return "<small class='q ok'>Quality: meets all marks</small>"
    words = ", ".join(MARK_WORDS.get(c, c) for c in below)
    return f"<small class='q warn'>Quality: below {len(below)} mark{'s' if len(below) > 1 else ''}: {words}</small>"


def run_box(r: dict) -> str:
    extra = []
    if r["excluded"]:
        extra.append(f"{r['excluded']} excluded")
    if r["failed"]:
        extra.append(f"{r['failed']} failed")
    processed = r["total"] - r["left"]
    return (f"<div class='step {r['state']}' title='{html.escape(r['run'])}'><b>{processed}/{r['total']}</b>"
            f"<progress max='{r['total']}' value='{processed}'></progress>"
            f"<small>{LABELS[r['state']]}{' · ' + ', '.join(extra) if extra else ''}</small>{quality(r)}</div>")


def planned_box(group: str, module: str) -> str:
    return (f"<div class='step planned'><b>0/{SIZE[module]}</b><small><br>PLANNED · {AFTER[(group, module)]}"
            "</small></div>")


def render(root: Path) -> str:
    now = dt.datetime.now(dt.timezone.utc)
    rows = [r for db in DATABASES for r in read_db(root / db, now)]
    esc = html.escape
    running = [r for r in rows if r["state"] == "running"]
    now_html = "".join(
        f"<li><b>{esc(r['model'])}</b>: {NAMES.get(r['module'], r['module'])}, "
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
                parts = [run_box(r) for r in mine if r["module"] == module] or [planned_box(group, module)]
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
.planned{{border-left-style:dashed;border-color:#99a;background:#1c1c24}}
.tag{{font-size:11px;padding:1px 5px;border-radius:3px;border:1px solid #555}}
.running-tag{{border-color:#3c6;color:#7e9}} .waiting-tag{{border-color:#da3;color:#ec6}} .idle-tag{{color:#999}}
small{{color:#aaa}} .q{{display:block;margin-top:2px}} small.ok{{color:#7e9}} small.warn{{color:#ec6}}</style></head><body>
<h1>Study overview</h1><p>Progress and quality labels, no test results. Updated {dt.datetime.now():%H:%M:%S}, every 5 s.
Each model takes each test once. "x/y" = trials processed (done, excluded or failed) of those planned; solo checks
are part of a test and are not counted. All results are exploratory; no confirmation test is planned yet.<br>
A "quality" line says which pass marks of the former screen a finished P2 or P3 test meets. It removes no model and must
not be used to choose which models are combined. P1, P4 and the extra studies have no label.</p>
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
