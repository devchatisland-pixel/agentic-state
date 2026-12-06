"""One live page for the whole study: every model, every test (P1 to P4), cloud and local, with every planned step.

    python live_overview.py                                  # -> http://localhost:8767
    python live_overview.py --root "G:/EXPERIENCE IA"        # watch the runs of another checkout

A test with no run yet is shown as planned, with what it waits for (docs/plan_full_study.md). Each model takes each
test once; screens run before that stage was dropped are not shown. It shows progress, and on each finished P2 or P3
test a quality label (arena/bench/quality_labels.py: which of the former screen's pass marks the test meets), never the
test's results. A running test shows an estimate of the time it has left. It opens the SQLite databases read-only (safe
while runs are writing).

Its Start, Pause and Resume buttons are the only things that act (live_controls.py): Pause makes a queue end before its next
trial; Resume starts the queue again, and a resumed cloud queue calls the free-API models. The page listens on this
computer only, refuses requests for any other host name, and accepts a button press only with the token written in the
page it served. Progress needs only the standard library and PyYAML; the labels need the arena
package and its requirements.
"""
from __future__ import annotations

import argparse
import base64
import datetime as dt
import html
import json
import re
import secrets
import sqlite3
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs

import yaml

import live_controls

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
    ("local", "R"): "in the whole queue: after all local models have done P1 to P4",
}
CLOUD = ("gpt-oss-20b", "gpt-oss-120b", "qwen3.8-27b", "gemini-flash-lite", "nemotron-lightning")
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
LABELS = {"running": "RUNNING", "waiting": "WAITING ITS TURN", "paused": "STOPPED, unfinished",
          "finished": "FINISHED"}


def column(module: str) -> str:
    return "R" if module in ("RM", "RP", "RZ") else module


def working_now(conn: sqlite3.Connection, path: Path, now: dt.datetime) -> dict:
    """{model: (run, test)} for each model working now, from its own latest call. A cloud model that a process holds
    (its lock) is working; otherwise a call in the last 3 minutes in a run marked running (a run killed keeps that mark;
    a run that ended or paused says so)."""
    status = dict(conn.execute("SELECT run_id, status FROM runs"))
    cloud = path.name == "arena.sqlite"
    # a cloud model runs only in a process holding its lock, or in an older whole queue that takes no locks
    older = cloud and live_controls.older_cloud_queue(path.parent.parent)
    out = {}
    # a model's calls as a judge are grouped apart, run by run: they must not hide its own test's latest call
    for model, run_id, trial_id, created in conn.execute(
            "SELECT model_id, run_id, trial_id, created_at FROM calls WHERE id IN "
            "(SELECT MAX(id) FROM calls GROUP BY model_id, CASE WHEN step_key LIKE 'judge|%' THEN run_id ELSE '' END) "
            "ORDER BY id"):
        if "-RZ-" in trial_id:  # a judge's call counts for the model whose conversation it reads
            said = conn.execute("SELECT spec_json FROM trials WHERE trial_id = ?", (trial_id,)).fetchone()
            model = json.loads(said[0])["model"] if said else model
        age = (now - dt.datetime.fromisoformat(created)).total_seconds()
        owned = cloud and live_controls.model_owner(path.parent.parent, model) is not None
        recent = age < ACTIVE_S and status.get(run_id) == "running" and (older or not cloud)
        if owned or recent:
            module = next((m for m in ("LA", "LB", "LC1", "LC2", "RM", "RP", "RZ")
                           if f"-{m}-" in trial_id or trial_id.startswith(f"gate-{m}-")), "")
            out[model] = (run_id, column(module))
    return trials_in_progress(conn, path, out)


def trials_in_progress(conn: sqlite3.Connection, path: Path, by_calls: dict) -> dict:
    """A call is saved only once its reply has arrived, so calls alone miss a test just started (loading a model and
    its first reply can take minutes) or one slow reply. A process holding the lock with a trial marked running, started
    after the latest saved call, is working on that trial."""
    root, local = path.parent.parent, path.name == "arena_local.sqlite"
    if local and not live_controls.lock_held(root, "local"):
        return by_calls
    # oldest first: the latest one wins (a run killed long ago keeps its trial marked running)
    running = [r for r in conn.execute(
        "SELECT t.run_id, t.trial_id, t.module, t.spec_json, t.started_at FROM trials t JOIN runs r "
        "ON r.run_id = t.run_id WHERE t.status = 'running' AND r.status = 'running' AND r.mock = 0 "
        "AND t.started_at IS NOT NULL ORDER BY t.started_at") if r[0] not in SET_ASIDE]
    latest = {}
    for run_id, trial_id, module, spec, started in running:
        model = json.loads(spec)["model"]
        latest["" if local else model] = (model, run_id, trial_id, column(module), started)
    out = dict(by_calls)
    for key, (model, run_id, trial_id, col, started) in latest.items():
        if not local and live_controls.model_owner(root, model) is None:
            continue
        # the latest saved call: of any model on the one graphics card, or of this cloud model
        last = conn.execute("SELECT trial_id, created_at FROM calls"
                            + ("" if local else " WHERE model_id = ? AND step_key NOT LIKE 'judge|%'")
                            + " ORDER BY id DESC LIMIT 1", () if local else (model,)).fetchone()
        if last and last[0] != trial_id and (dt.datetime.fromisoformat(last[1])
                                             > dt.datetime.fromisoformat(started)):
            continue  # something was called since: this trial is not the one being worked on
        if local:
            out = {}  # one graphics card: nothing else local is working
        out[model] = (run_id, col)
    return out


def read_db(path: Path, now: dt.datetime) -> list[dict]:
    """One entry per run x test x model, with its progress and what it is doing."""
    if not path.exists():
        return []
    conn = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=5)
    try:
        out = []
        runs = conn.execute("SELECT run_id, preset, status FROM runs WHERE mock = 0 ORDER BY run_id").fetchall()
        working = working_now(conn, path, now)
        for run_id, preset, run_status in runs:
            if run_id in SET_ASIDE or preset in HIDDEN_PRESETS:
                continue
            cells: dict = {}
            for module, spec, status in conn.execute("SELECT module, spec_json, status FROM trials WHERE run_id = ?",
                                                     (run_id,)):
                c = cells.setdefault((column(module), json.loads(spec)["model"]), {})
                c[status] = c.get(status, 0) + 1
            unjudged = live_controls.unjudged(conn, run_id) if any(m == "R" for m, _ in cells) else {}
            unusable = live_controls.unusable_verdicts(conn, run_id) if any(m == "R" for m, _ in cells) else {}
            for (module, model), c in cells.items():
                total = sum(c.values())
                done, excluded, failed = c.get("done", 0), c.get("excluded", 0), c.get("failed", 0)
                waiting_judge = unjudged.get(model, 0) if module == "R" else 0
                # the test is over once every conversation is judged; the count shows the conversations, so that it
                # moves while they are played (5 Dec 2026: it stayed at 30/50 for hours, until the judging)
                to_play = total - done - excluded - failed
                left = to_play + waiting_judge
                if left == 0:  # also when this run's last call is recent: a finished test is not running
                    state = "finished"
                elif working.get(model) == (run_id, module):
                    state = "running"
                else:
                    state = "paused"  # the local queue's own turn order turns some into "waiting" in render()
                # The local queue creates a run with every local model and runs one model at a time: until its turn,
                # a local model's test is planned, not a run that stopped.
                if (path.name == "arena_local.sqlite" and left == total and state != "running"
                        and not (path.parent / "stops" / f"{model}__{module}.json").exists()):
                    continue
                row = {"run": run_id, "module": module, "model": model, "total": total, "excluded": excluded,
                       "failed": failed, "left": to_play, "state": state, "preset": preset, "db": str(path)}
                if waiting_judge and not to_play:  # every conversation is over: only the judging is left
                    row["judging"] = waiting_judge
                if module == "R" and unusable.get(model):
                    row["unscored"] = unusable[model]
                if state == "running":
                    names = ("RM", "RP", "RZ") if module == "R" else (module,)
                    if to_play or not waiting_judge:
                        row["eta"] = live_controls.eta_text(live_controls.seconds_left(
                            conn, run_id, names, model, total, to_play, done, excluded))
                out.append(row)
        return out
    finally:
        conn.close()


_settings: dict = {}  # config.yaml of each root, parsed again only when the file changes


def settings(root: Path) -> dict:
    """Parsing the file takes seconds on a busy computer: once per row, a page took over a minute (30 Nov 2026)."""
    path = root / "config.yaml"
    seen = path.stat()
    key = (str(path), seen.st_mtime_ns, seen.st_size)
    if key not in _settings:
        _settings[key] = yaml.load(path.read_text(encoding="utf-8"),
                                   Loader=getattr(yaml, "CSafeLoader", yaml.SafeLoader))
    return _settings[key]


def model_lists(root: Path) -> list[tuple[str, str, list[str]]]:
    presets = settings(root)["presets"]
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


def button(token: str, action: str, group: str, label: str, tip: str, first: str = "", model: str = "",
           step: str = "") -> str:
    fields = {"token": token, "action": action, "group": group, "first": first, "model": model, "step": step}
    inputs = "".join(f"<input type='hidden' name='{k}' value='{html.escape(v)}'>" for k, v in fields.items())
    return (f"<form method='post' action='/control'>{inputs}<button class='{action}' title='{html.escape(tip)}'>"
            f"{html.escape(label)}</button></form>")


def local_control(model: str, module: str, state: str, queue: str, token: str, can_pause: bool = True) -> str:
    """Local boxes. The local models share one graphics card: one local test runs at a time, so Start and Resume are
    offered while nothing local runs, and Pause on the box that runs."""
    if state == "finished":
        return ""
    if state == "running":
        if queue == "pausing":
            return ("<small class='note'>pausing after this step…</small>" if can_pause else
                    "<small class='note'>a pause was asked, but this step keeps running</small>")
        if not can_pause:
            return ""
        return button(token, "pause", "local", "Pause", "Pauses the local tests after the step in progress")
    if queue != "stopped":
        return ""
    step = live_controls.CLOUD_STEPS[module]
    together = " (P1 and P4 run together)" if step == "P1P4" else ""
    judge = " Its judge is gpt-oss-120b, a free-API cloud model." if step == "EXTRA" else ""
    return button(token, "resume_model", "local", "Resume" if state == "paused" else "Start now",
                  f"Runs this test of {model} now, on your graphics card{together}.{judge}", model=model, step=step)


def cloud_control(model: str, module: str, state: str, root: Path, token: str) -> str:
    """Cloud boxes: any test of any model can be started or resumed on its own, whatever the queue does."""
    if state == "finished":
        return ""
    owner = live_controls.model_owner(root, model)
    step = live_controls.CLOUD_STEPS[module]
    together = " (P1 and P4 run together)" if step == "P1P4" else ""
    if state == "running":
        if owner == "single":
            if live_controls.pause_file(root, "cloud", model).exists():
                return ("<small class='note'>pausing after this step…</small>"
                        + button(token, "resume_model", "cloud", "Cancel pause", "Lets it go on", model=model, step=step))
            return button(token, "pause", "cloud", "Pause", f"Pauses {model} after the step in progress", model=model)
        if owner == "queue":
            if live_controls.pause_file(root, "cloud").exists():
                return "<small class='note'>pausing after this step…</small>"
            return button(token, "pause", "cloud", "Pause", "This model runs in the whole cloud queue: pauses the queue "
                          "after the step in progress", model=model)
        return ("<small class='note'>Run by an older cloud queue, which has no Pause: press Ctrl+C in its window to "
                "stop it (everything done is saved).</small>")
    if owner:
        return f"<small class='note'>{html.escape(model)} is busy with another test now (one test at a time).</small>"
    if live_controls.older_cloud_queue(root):
        return ("<small class='note'>To start it now, first stop the older cloud queue (Ctrl+C in its window; "
                "everything done is saved).</small>")
    label = "Resume" if state == "paused" else "Start now"
    return button(token, "resume_model", "cloud", label,
                  f"Runs this test of {model} now, on its own{together}. Calls the free-API model.", model=model,
                  step=step)


def queue_bar(group: str, queue: str, unfinished: bool, cancellable: bool, token: str,
              can_pause: bool = True, working: str = "") -> str:
    """The local queue's controls."""
    words = {"running": "RUNNING", "pausing": "PAUSING: waiting for the step in progress to end", "stopped": "STOPPED"}
    control = ""
    if queue == "running":
        control = button(token, "pause", group, f"Pause {group} tests", "Stops before the next step; nothing is lost")
    elif queue == "pausing" and cancellable:
        control = button(token, "resume", group, "Cancel pause", "Lets the running queue go on")
    elif queue == "stopped" and unfinished:
        control = button(token, "resume", group, "Run the whole local queue",
                         "All unfinished local tests, one after the other, on your graphics card. Extra's judge is "
                         "gpt-oss-120b, a free-API cloud model")
    state = words[queue] if unfinished or queue != "stopped" else "nothing left to run"
    if queue == "running" and not can_pause:
        control = ("<span class='note'>No Pause button: this step started before pausing existed. To stop it now, press "
                   "Ctrl+C in the window that started it (progress is saved).</span>")
    if queue != "stopped":
        control += (f"<span>{html.escape(working or 'starting…')} · One local test at a time (one graphics card): the "
                    "other Start buttons come back when it stops.</span>")
    return f"<div class='bar'><b>{group.capitalize()} queue: {state}</b>{control}</div>"


def cloud_bar(root: Path, models: list[str], unfinished: bool, token: str) -> str:
    """The cloud's controls: the whole queue, and the models run on their own."""
    singles = [m for m in models if live_controls.model_owner(root, m) == "single"]
    asked = live_controls.pause_file(root, "cloud").exists()
    parts = []
    if live_controls.older_cloud_queue(root):
        state = ("whole queue RUNNING, started before models could be chosen: it has no Pause and blocks starting "
                 "other models. To choose models freely, press Ctrl+C in its window (everything done is saved).")
        if asked:
            parts.append(button(token, "resume", "cloud", "Cancel pause request",
                                "Clears the pause request this queue ignores"))
    elif live_controls.lock_held(root, "cloud"):
        state = "whole queue PAUSING after its step" if asked else "whole queue RUNNING"
        parts.append(button(token, "resume", "cloud", "Cancel pause", "Lets the queue go on") if asked else
                     button(token, "pause", "cloud", "Pause all cloud tests",
                            "The queue and every model run on its own stop before their next step"))
    else:
        state = "whole queue STOPPED" if unfinished else "nothing left to run"
        if singles:
            parts.append(button(token, "pause", "cloud", "Pause all cloud tests",
                                "Every model run on its own stops before its next step"))
        if unfinished:
            parts.append(button(token, "resume", "cloud", "Run the whole queue",
                                "All unfinished cloud tests: the providers side by side, one model at a time within "
                                "each; skips models already running. Calls the free-API models"))
    if singles:
        state += f" · running on their own: {', '.join(singles)}"
    return f"<div class='bar'><b>Cloud: {html.escape(state)}</b>{''.join(parts)}</div>"


def stopped_as(root: Path, model: str, module: str, processed: int) -> tuple[str, str]:
    """(style, label) of a box that is not running: why it is not decides what it is called."""
    path = root / "data" / "stops" / f"{model}__{module}.json"
    if path.exists():
        if json.loads(path.read_text(encoding="utf-8"))["why"] == "Paused by you":
            return "held", "PAUSED by you"
    elif not processed:
        return "planned", "NOT STARTED"
    return "paused", LABELS["paused"]


def unscored(r: dict) -> str:
    n = r.get("unscored")
    if not n:
        return ""
    return (f"<small class='q warn'>{n} conversation{'s' if n > 1 else ''} without a judge's score (the judge's reply "
            "was unusable)</small>")


def run_box(r: dict, control: str = "") -> str:
    extra = []
    if r["excluded"]:
        extra.append(f"{r['excluded']} excluded")
    if r["failed"]:
        extra.append(f"{r['failed']} failed")
    processed = r["total"] - r["left"]
    eta = f" <span class='eta'>· {html.escape(r['eta'])}</span>" if r.get("eta") else ""
    style, label = r.get("look") or (r["state"], LABELS[r["state"]])
    if r.get("judging"):
        if r["state"] == "running":
            label = f"{label} · conversations finished, the judge is reading them ({r['judging']} left)"
        else:
            said = f"conversations finished, waiting for the judge ({r['judging']} left)"
            label = said[0].upper() + said[1:] if label == LABELS["paused"] else f"{label} · {said}"
    return (f"<div class='step {style}' title='{html.escape(r['run'])}'><b>{processed}/{r['total']}</b>{eta}"
            f"<progress max='{r['total']}' value='{processed}'></progress>"
            f"<small>{label}{' · ' + ', '.join(extra) if extra else ''}</small>{quality(r)}{unscored(r)}{control}</div>")


def stop_reason(root: Path, model: str, module: str, processed: int) -> str:
    """Why a stopped test is stopped, as its last turn recorded it."""
    path = root / "data" / "stops" / f"{model}__{module}.json"
    if not path.exists():
        why = ("Not started yet: no run has reached it" if not processed else
               "Reason not saved (it stopped before reasons were recorded)")
        return f"<small class='why'>Why: {why}</small>"
    said = json.loads(path.read_text(encoding="utf-8"))
    why = said["why"]
    if why == "started":
        why = "Interrupted: the process was closed or killed before it could say why (window, app or page closed)"
    # the limit or fault may be another model's: Extra's judge, or its safety check ("groq/gpt-oss-120b: ...")
    failed = re.match(r"[\w-]+/([\w.:-]+?): ", said.get("detail", ""))
    if failed and failed.group(1) != model:
        why += f" (this is {failed.group(1)}, which Extra uses to judge or check replies, not {model})"
    when = said.get("at", "")[5:16].replace("T", " ")
    return (f"<small class='why' title='{html.escape(said.get('detail', ''), quote=True)}'>Why: {html.escape(why)}"
            f"{f' · {when}' if when else ''}</small>")


def planned_box(group: str, module: str, control: str = "") -> str:
    return (f"<div class='step planned'><b>0/{SIZE[module]}</b><small><br>PLANNED · {AFTER[(group, module)]}"
            f"</small>{control}</div>")


# The company's logo before each model's name (assets/logos, see its README). Gemma and Gemini are both Google
# families: the model's name decides which mark is shown.
LOGO_FILE = {
    "OpenAI": "openai", "Qwen": "qwen-color", "Meta-Llama": "meta-color", "NVIDIA": "nvidia-color",
    "Mistral": "mistral-color", "Microsoft": "microsoft-color", "HuggingFace": "huggingface-color",
    "IBM": "ibm", "DeepSeek": "deepseek-color", "Anthropic": "anthropic",
}
FAMILY_NAME = {"Google": "Google", "OpenAI": "OpenAI", "Qwen": "Qwen (Alibaba)", "Meta-Llama": "Meta (Llama)",
               "NVIDIA": "NVIDIA (Nemotron)", "Mistral": "Mistral AI", "Microsoft": "Microsoft (Phi)",
               "HuggingFace": "Hugging Face (SmolLM)", "IBM": "IBM (Granite)", "DeepSeek": "DeepSeek",
               "Anthropic": "Anthropic (Claude)"}
_logo_cache: dict[str, str] = {}


def _logo(name: str) -> str:
    if name not in _logo_cache:
        data = (Path(__file__).parent / "assets" / "logos" / f"{name}.svg").read_bytes()
        _logo_cache[name] = "data:image/svg+xml;base64," + base64.b64encode(data).decode("ascii")
    return _logo_cache[name]


def model_badge(root: Path, model: str) -> str:
    try:
        family = settings(root)["models"][model]["family"]
    except (OSError, KeyError, TypeError):
        family = ""
    if family == "Google":
        name = "gemma-color" if "gemma" in model else "gemini-color"
    else:
        name = LOGO_FILE.get(family)
    if not name:
        return ""
    label = html.escape(FAMILY_NAME.get(family, family))
    return f"<img class='logo' src='{_logo(name)}' alt='{label} logo' title='{label}'>"


def render(root: Path, token: str = "", message: str = "") -> str:
    now = dt.datetime.now(dt.timezone.utc)
    rows = [r for db in DATABASES for r in read_db(root / db, now)]
    esc = html.escape
    running = [r for r in rows if r["state"] == "running"]
    now_html = "".join(
        f"<li><b>{esc(r['model'])}</b>: {NAMES.get(r['module'], r['module'])}, "
        f"{r['total'] - r['left']}/{r['total']} <span class='eta'>· {esc(r.get('eta', ''))}</span></li>"
        for r in running) or "<li>No call in the last 3 minutes.</li>"
    tables = []
    for group, title, models in model_lists(root):
        queue = live_controls.queue_state(root, group, now)
        finished = {(r["model"], r["module"]) for r in rows if r["state"] == "finished"}
        unfinished = any((model, module) not in finished for model in models for module, *_ in TESTS)
        can_pause = live_controls.pausable(root, group)
        if group == "cloud":
            bar = cloud_bar(root, models, unfinished, token)
        else:
            working = ", ".join(f"{r['model']}, {NAMES.get(r['module'], r['module'])}" for r in rows
                                if r["model"] in models and r["state"] == "running")
            bar = queue_bar(group, queue, unfinished, live_controls.lock_held(root, group), token, can_pause,
                            f"Working on {working}" if working else "")
            if queue != "stopped":  # the local queue runs the models in turn: the others wait for theirs
                for r in rows:
                    if r["model"] in models and r["state"] == "paused":
                        r["state"] = "waiting"
        for r in rows:
            if r["model"] in models and r["state"] == "paused":  # what it is called; the buttons are unchanged
                r["look"] = stopped_as(root, r["model"], r["module"], r["total"] - r["left"])
        body = []
        for model in models:
            mine = [r for r in rows if r["model"] == model]
            busy = any(r["state"] == "running" for r in mine)
            queued = any(r["state"] == "waiting" for r in mine)
            who = "running" if busy else "waiting" if queued else "idle"
            tds = [f"<th>{model_badge(root, model)}{esc(model)}<br><span class='tag {who}-tag'>{who.upper()}</span></th>"]
            for module, *_ in TESTS:
                if group == "cloud":
                    parts = [run_box(r, (stop_reason(root, model, module, r["total"] - r["left"])
                                         if r["state"] == "paused" else "")
                                     + cloud_control(model, module, r["state"], root, token))
                             for r in mine if r["module"] == module]
                    parts = parts or [planned_box(group, module, cloud_control(model, module, "planned", root, token))]
                else:
                    parts = [run_box(r, (stop_reason(root, model, module, r["total"] - r["left"])
                                         if r["state"] == "paused" else "")
                                     + local_control(model, module, r["state"], queue, token, can_pause))
                             for r in mine if r["module"] == module]
                    parts = parts or [planned_box(group, module,
                                                  local_control(model, module, "planned", queue, token))]
                tds.append(f"<td>{''.join(parts)}</td>")
            body.append(f"<tr>{''.join(tds)}</tr>")
        head = "".join(f"<th>{name}<br><small>{question}</small></th>" for _, name, question in TESTS)
        tables.append(f"<h2>{title}</h2>{bar}<table><tr><th>Model</th>{head}</tr>{''.join(body)}</table>")
    banner = f"<p class='banner'>{esc(message)}</p>" if message else ""
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8"><meta http-equiv="refresh" content="5">
<title>Study overview</title><style>
body{{font:13px system-ui,sans-serif;margin:16px;background:#111;color:#eee}} h1{{margin:0 0 4px}}
table{{border-collapse:collapse;width:100%;table-layout:fixed}}
th,td{{border:1px solid #333;padding:5px;vertical-align:top;text-align:left;overflow-wrap:anywhere}}
.step{{margin-bottom:5px;padding:3px 5px;border-left:4px solid #666}} .step progress{{width:100%;display:block}}
.running{{border-color:#3c6;background:#143222}} .waiting{{border-color:#da3;background:#33290f}}
.paused{{border-color:#e65;background:#361a17}} .held{{border-color:#da3;background:#33290f}} .finished{{border-color:#59d}}
.planned{{border-left-style:dashed;border-color:#99a;background:#1c1c24}}
.tag{{font-size:11px;padding:1px 5px;border-radius:3px;border:1px solid #555}}
.running-tag{{border-color:#3c6;color:#7e9}} .waiting-tag{{border-color:#da3;color:#ec6}} .idle-tag{{color:#999}}
form{{display:inline-block;margin:3px 0 0}}
button{{font:12px system-ui;padding:2px 10px;border-radius:4px;cursor:pointer;border:1px solid #777;background:#222;color:#eee}}
button.pause{{border-color:#da3}} button.resume{{border-color:#3c6}}
.bar{{margin:0 0 6px;display:flex;gap:10px;align-items:center}} .bar form{{margin:0}}
.why{{display:block;color:#f99;margin-top:2px}} .eta{{color:#9cf}} .note{{display:block}} .banner{{border:1px solid #9cf;padding:6px 10px;background:#12202e}}
.logo{{width:22px;height:22px;vertical-align:middle;margin-right:6px}}
small{{color:#aaa}} .q{{display:block;margin-top:2px}} small.ok{{color:#7e9}} small.warn{{color:#ec6}}</style></head><body>
<h1>Study overview</h1><p>Progress and quality labels, no test results. Updated {dt.datetime.now():%H:%M:%S}, every 5 s.
Each model takes each test once. "x/y" = trials processed (done, excluded or failed) of those planned; solo checks
are part of a test and are not counted. All results are exploratory; no confirmation test is planned yet.<br>
A "quality" line says which pass marks of the former screen a finished P2 or P3 test meets. It removes no model and must
not be used to choose which models are combined. P1, P4 and the extra studies have no label.<br>
<b>Cloud:</b> any test of any model can be started or resumed with its own button, now, beside the rest; a model
runs one test at a time. <b>Local:</b> any test of any model has its own button too, but one local test runs at a time
(one graphics card); the whole local queue goes model after model, P1 to P4, then Extra. <b>Pause</b> stops before the
next step; a solo check or a P4 colony in progress finishes first. Cloud buttons call the free-API models, and so
does local Extra (its judge is gpt-oss-120b). "Time left" is an estimate for that one test,
from the speed of its latest trials; it knows nothing of daily limits.</p>
{banner}<h3>Working now</h3><ul>{now_html}</ul>{''.join(tables)}</body></html>"""


def make_server(root: Path, port: int, start=live_controls.start_detached) -> ThreadingHTTPServer:
    token = secrets.token_urlsafe(24)
    last = {"text": "", "at": 0.0}  # the answer to the latest button press, shown for a minute
    one_at_a_time = threading.Lock()

    class Handler(BaseHTTPRequestHandler):
        def own_names(self) -> set[str]:
            here = self.server.server_address[1]
            return {f"localhost:{here}", f"127.0.0.1:{here}"}

        def reply(self, code: int, body: bytes, extra: dict | None = None) -> None:
            self.send_response(code)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Frame-Options", "DENY")  # no other page may show these buttons inside its own
            for key, value in (extra or {}).items():
                self.send_header(key, value)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):  # noqa: N802
            if self.headers.get("Host") not in self.own_names():  # a foreign name pointed at this computer
                return self.reply(403, b"Open this page as http://localhost")
            try:
                message = last["text"] if time.monotonic() - last["at"] < 60 else ""
                code, body = 200, render(root, token, message).encode()
            except Exception as e:  # noqa: BLE001 - a busy database must not end the monitor; the page reloads
                code, body = 503, f"<meta http-equiv=refresh content=5>Retrying: {html.escape(repr(e))}".encode()
            self.reply(code, body)

        def do_POST(self):  # noqa: N802
            origin = self.headers.get("Origin")
            length = int(self.headers.get("Content-Length") or 0)
            form = {k: v[0] for k, v in parse_qs(self.rfile.read(min(length, 4096)).decode()).items()}
            if (self.headers.get("Host") not in self.own_names()
                    or (origin and origin.removeprefix("http://") not in self.own_names())
                    or not secrets.compare_digest(form.get("token", "").encode(), token.encode())):
                return self.reply(403, b"Refused. Reload the overview page and press the button there.")
            action, group, first = form.get("action"), form.get("group"), form.get("first") or None
            model, step = form.get("model") or None, form.get("step") or None
            known = {g: models for g, _, models in model_lists(root)}
            if (self.path != "/control" or action not in ("pause", "resume", "resume_model")
                    or group not in live_controls.GROUPS or (first and first not in CLOUD)
                    or (model and model not in known[group])
                    or (action == "resume_model" and (not model or step not in set(live_controls.CLOUD_STEPS.values())))):
                return self.reply(400, b"Unknown request")
            with one_at_a_time:
                try:
                    if action == "pause":
                        text = live_controls.pause(root, group, model, CLOUD if group == "cloud" else ())
                    elif action == "resume_model" and group == "local":
                        text = live_controls.resume_local_model(root, model, step, dt.datetime.now(dt.timezone.utc),
                                                                start=start)
                    elif action == "resume_model":
                        text = live_controls.resume_model(root, model, step, start=start)
                    else:
                        text = live_controls.resume(root, group, first, dt.datetime.now(dt.timezone.utc), start=start)
                except Exception as e:  # noqa: BLE001 - say it on the page
                    text = f"That did not work: {e!r}"
            last.update(text=text, at=time.monotonic())
            self.reply(303, b"", {"Location": "/"})

        def log_message(self, *args):
            pass

    return ThreadingHTTPServer(("127.0.0.1", port), Handler)


def main() -> None:
    ap = argparse.ArgumentParser(description="One live page for every model and test")
    ap.add_argument("--root", default=str(Path(__file__).parent), help="checkout whose data/ and results/ to watch")
    ap.add_argument("--port", type=int, default=8767)
    args = ap.parse_args()
    server = make_server(Path(args.root).resolve(), args.port)
    print(f"Study overview: http://localhost:{args.port}  (Ctrl+C to stop)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
