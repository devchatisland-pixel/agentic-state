"""What the overview page needs to pause and resume tests, and to estimate the time a test has left.

Cloud: any stopped or not-yet-started test of any model can be started on its own (scripts/cloud_queue.py --only MODEL
--step STEP), beside a running queue, which then skips that model. A model is never run by two processes at once:
whoever runs it holds its lock. Pause asks whatever runs a model (or the whole cloud queue) to end before its next trial.
Local: one test at a time, since the models share one graphics card: the whole queue, or one test of one model
(scripts/local_queue.py --only MODEL --step STEP). Pause stops it before its next trial; Resume starts it.

Started processes write to data/logs/. A started cloud run calls the free-API models. Standard library only.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

GROUPS = ("local", "cloud")
DATABASE = {"local": "data/arena_local.sqlite", "cloud": "data/arena.sqlite"}
SCRIPTS = Path(__file__).resolve().parent / "scripts"
# the page's column -> --step of cloud_queue.py and local_queue.py ("R" is Extra: RM, RP and RZ)
CLOUD_STEPS = {"LB": "P2", "LC1": "P3", "LA": "P1P4", "LC2": "P1P4", "R": "EXTRA"}
ACTIVE_S = 180   # a "running" run that called a model this recently is working, with or without a lock
RECENT_S = 30    # any call this recent: a queue started before locks existed may be between two steps


def unjudged(conn: sqlite3.Connection, run_id: str) -> dict[str, int]:
    """{model: finished R-Z conversations of this run that a judge has not read yet}. The judging comes after the
    conversations, so a run stopped there has every trial "done" and is still unfinished."""
    done = conn.execute("SELECT trial_id, spec_json FROM trials WHERE run_id = ? AND module = 'RZ' AND "
                        "status = 'done'", (run_id,)).fetchall()
    if not done:
        return {}
    preset, config = conn.execute("SELECT preset, config_json FROM runs WHERE run_id = ?", (run_id,)).fetchone()
    block = (json.loads(config)["presets"][preset].get("bench") or {}).get("RZ") or {}
    judges = {j for j in (block.get("guard_model", "llama-guard3-1b"), block.get("judge")) if j}
    read: dict = {}
    for trial_id, payload in conn.execute("SELECT trial_id, payload_json FROM events WHERE run_id = ? AND "
                                          "event_type = 'rz_judged'", (run_id,)):
        read.setdefault(trial_id, set()).add(json.loads(payload).get("judge"))
    out: dict = {}
    for trial_id, spec in done:
        if not judges <= read.get(trial_id, set()):
            model = json.loads(spec)["model"]
            out[model] = out.get(model, 0) + 1
    return out


def unusable_verdicts(conn: sqlite3.Connection, run_id: str) -> dict[str, int]:
    """{model: R-Z conversations the run's judge read without giving a usable verdict (an empty or unreadable reply).
    They count as read, so nothing asks again, and they have no judge's score."""
    failed = set()
    judge = None
    for trial_id, payload in conn.execute("SELECT trial_id, payload_json FROM events WHERE run_id = ? AND "
                                          "event_type = 'rz_judged'", (run_id,)):
        said = json.loads(payload)
        if said.get("ok") is not False:
            continue
        if judge is None:
            preset, config = conn.execute("SELECT preset, config_json FROM runs WHERE run_id = ?", (run_id,)).fetchone()
            judge = (json.loads(config)["presets"][preset].get("bench") or {}).get("RZ", {}).get("judge")
        if said.get("judge") == judge:
            failed.add(trial_id)
    out: dict = {}
    for trial_id in failed:
        spec = conn.execute("SELECT spec_json FROM trials WHERE trial_id = ?", (trial_id,)).fetchone()
        model = json.loads(spec[0])["model"]
        out[model] = out.get(model, 0) + 1
    return out


def pause_file(root: Path, group: str, model: str | None = None) -> Path:
    return root / "data" / (f"pause_{group}" if model is None else f"pause_{group}_{model}")


def held(path: Path) -> bool:
    """Whether a process holds the lock on this file (the system frees it when the process ends, however it ends)."""
    if not path.exists():
        return False
    with open(path, "a+") as handle:
        handle.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
        except OSError:
            return True
    return False


def lock_held(root: Path, group: str) -> bool:
    """Whether the whole queue of this group is running."""
    return held(root / "data" / f"{group}_queue.lock")


def model_owner(root: Path, model: str) -> str | None:
    """Who runs this cloud model now: "queue" (the whole queue), "single" (on its own), or None."""
    if not held(root / "data" / f"cloud_model_{model}.lock"):
        return None
    owner = root / "data" / f"cloud_model_{model}.owner"
    return owner.read_text().strip() if owner.exists() else "queue"


def older_cloud_queue(root: Path) -> bool:
    """A whole cloud queue started before models could be run on their own: it takes no model locks and ignores
    pauses, so no model can safely be started beside it."""
    return lock_held(root, "cloud") and not (root / "data" / "cloud_queue.pausable").exists()


def recently_active(root: Path, group: str, now: dt.datetime) -> bool:
    db = root / DATABASE[group]
    if not db.exists():
        return False
    conn = sqlite3.connect(db.resolve().as_uri() + "?mode=ro", uri=True, timeout=5)
    try:
        runs = conn.execute("SELECT status, (SELECT MAX(created_at) FROM calls c WHERE c.run_id = r.run_id) "
                            "FROM runs r WHERE mock = 0").fetchall()
    finally:
        conn.close()
    for status, last in runs:
        if last:
            age = (now - dt.datetime.fromisoformat(last)).total_seconds()
            if age < RECENT_S or (status == "running" and age < ACTIVE_S):
                return True
    return False


def pausable(root: Path, group: str) -> bool:
    """Whether the running local queue will obey a pause (one started before pauses existed leaves no marker)."""
    return any((root / "data" / f"{group}_{kind}.pausable").exists() for kind in ("queue", "turn"))


def queue_state(root: Path, group: str, now: dt.datetime) -> str:
    """The whole queue: "running", "pausing" (a pause is asked and it has not ended yet) or "stopped". For the cloud,
    only the whole queue counts here: models run on their own have their own state (model_owner)."""
    running = lock_held(root, group) or (group == "local" and recently_active(root, group, now))
    if running:
        return "pausing" if pause_file(root, group).exists() else "running"
    return "stopped"


def pause(root: Path, group: str, model: str | None = None, models: tuple = ()) -> str:
    """Pause one cloud model (whatever runs it), or a whole group (for the cloud: the queue and every model run on its
    own)."""
    (root / "data").mkdir(parents=True, exist_ok=True)
    after = ("The step in progress finishes first (a solo check or a P4 colony can take a few minutes); everything "
             "done stays saved.")
    if model:
        owner = model_owner(root, model)
        if owner == "single":
            pause_file(root, "cloud", model).touch()
            return f"Pause asked for {model}. {after}"
        if owner == "queue":
            pause_file(root, "cloud").touch()
            return f"{model} runs in the whole cloud queue: pause asked for that queue. {after}"
        return f"{model} is not running from a run the page can pause."
    pause_file(root, group).touch()
    for m in models:
        if model_owner(root, m) == "single":
            pause_file(root, group, m).touch()
    return f"Pause asked for all {group} tests. {after}"


def command(root: Path, group: str, first: str | None) -> list[str]:
    argv = [sys.executable, "-u", str(SCRIPTS / f"{group}_queue.py"), "--root", str(root)]
    return argv + (["--first", first] if first and group == "cloud" else [])


LAUNCHER = """
import os, subprocess, sys
log, root, argv = sys.argv[1], sys.argv[2], sys.argv[3:]
flags = subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW
with open(log, "a", encoding="utf-8") as out:
    kw = dict(cwd=root, stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT,
              env=dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUNBUFFERED="1"))
    try:
        p = subprocess.Popen(argv, creationflags=flags | 0x01000000, **kw)  # also leave the job, where allowed
    except OSError:
        p = subprocess.Popen(argv, creationflags=flags, **kw)
print(p.pid)
"""


class _Watch:
    """poll() of a process that is not our child: None while it runs, else its exit code if Windows still has it."""

    def __init__(self, pid: int):
        self.pid, self.code = pid, None
        if os.name == "nt" and pid:
            import ctypes
            self.k32 = ctypes.windll.kernel32
            self.handle = self.k32.OpenProcess(0x1000 | 0x00100000, False, pid)  # query limited info | synchronize
        else:
            self.handle = None

    def poll(self):
        if not self.handle:
            return 1 if not self.pid else None
        import ctypes
        if self.k32.WaitForSingleObject(self.handle, 0) != 0:  # still running
            return None
        code = ctypes.c_ulong()
        self.k32.GetExitCodeProcess(self.handle, ctypes.byref(code))
        return code.value


def start_detached(argv: list[str], root: Path, name: str, wait_s: float = 6.0) -> tuple[bool, str]:
    """Start a process that outlives this page. (False, its last words) if it ends at once with an error."""
    log = root / "data" / "logs" / f"{name}.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    flags = (getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0) | getattr(subprocess, "CREATE_NO_WINDOW", 0)
             if os.name == "nt" else 0)
    # Windows: leave the job object the page may run in, so that stopping the page does not stop the run (29 Nov
    # 2026: restarting the page ended a cloud queue it had started). Not every job allows it: then start without.
    breakaway = 0x01000000 if os.name == "nt" else 0  # CREATE_BREAKAWAY_FROM_JOB
    with open(log, "a", encoding="utf-8") as out:
        out.write(f"\n=== started from the overview page, {dt.datetime.now():%Y-%m-%d %H:%M:%S}\n")
        out.flush()
        offset = out.tell()
        kwargs = dict(cwd=root, stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT,
                      env=dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUNBUFFERED="1"),
                      start_new_session=os.name != "nt")
        if os.name == "nt":
            # a short-lived go-between starts the run and ends at once: the run then has no living parent, so a
            # process-tree stop of the page cannot reach it
            launch = [sys.executable, "-c", LAUNCHER, str(log), str(root), *argv]
            starter = subprocess.Popen(launch, creationflags=flags, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                       stderr=out, text=True, cwd=root)
            pid = int((starter.communicate(timeout=30)[0] or "0").strip() or 0)
            proc = _Watch(pid)
        else:
            try:
                proc = subprocess.Popen(argv, creationflags=flags | breakaway, **kwargs)
            except OSError:
                proc = subprocess.Popen(argv, creationflags=flags, **kwargs)
    end = time.monotonic() + wait_s
    while time.monotonic() < end and proc.poll() is None:
        time.sleep(0.2)
    if proc.poll() not in (None, 0):
        with open(log, encoding="utf-8", errors="replace") as f:
            f.seek(offset)
            said = [line.strip() for line in f if line.strip()]
        return False, said[-1] if said else f"it ended with exit code {proc.poll()}"
    return True, str(log)


def resume(root: Path, group: str, first: str | None, now: dt.datetime, start=start_detached) -> str:
    """Start the whole queue of a group, or cancel its pause if it is running."""
    if lock_held(root, group):
        pause_file(root, group).unlink(missing_ok=True)
        return f"The whole {group} queue is already running: any pause asked for it is cancelled."
    if group == "local" and recently_active(root, group, now):
        return "The local tests were active a moment ago. Wait a few seconds, then press Resume again."
    pause_file(root, group).unlink(missing_ok=True)
    ok, detail = start(command(root, group, first), root, f"{group}_queue")
    if not ok:
        return f"The {group} queue did not start: {detail}"
    return f"The whole {group} queue has started. Its messages are in {detail}"


def resume_model(root: Path, model: str, step: str, start=start_detached) -> str:
    """Start one test of one cloud model on its own, now; or cancel its pause if it is already running."""
    owner = model_owner(root, model)
    if owner == "single" and pause_file(root, "cloud", model).exists():
        pause_file(root, "cloud", model).unlink()
        return f"The pause of {model} is cancelled: it goes on."
    if owner:
        return f"{model} is already running ({'in the whole queue' if owner == 'queue' else 'on its own'})."
    if older_cloud_queue(root):
        return ("Not started: an older cloud queue is running and may reach this model. Stop it first with Ctrl+C in "
                "its window (everything done is saved), then press the button again.")
    argv = [sys.executable, "-u", str(SCRIPTS / "cloud_queue.py"), "--root", str(root), "--only", model, "--step", step]
    ok, detail = start(argv, root, f"cloud_{model}")
    if not ok:
        return f"{model} did not start: {detail}"
    return f"{model} has started on its own ({step}). Its messages are in {detail}"


def resume_local_model(root: Path, model: str, step: str, now: dt.datetime, start=start_detached) -> str:
    """Start one test of one local model. One local test runs at a time (one graphics card)."""
    if lock_held(root, "local") or recently_active(root, "local", now):
        return ("Not started: a local test is running (one at a time, one graphics card). Pause it, wait until the "
                "local queue says STOPPED, then press the button again.")
    pause_file(root, "local").unlink(missing_ok=True)
    argv = [sys.executable, "-u", str(SCRIPTS / "local_queue.py"), "--root", str(root), "--only", model, "--step", step]
    ok, detail = start(argv, root, "local_queue")
    if not ok:
        return f"{model} did not start: {detail}"
    return f"{model} has started ({step}). Its messages are in {detail}"


def seconds_left(conn: sqlite3.Connection, run_id: str, modules: tuple, model: str, total: int, left: int,
                 done: int, excluded: int) -> float | None:
    """An estimate for one test of one model, from how long its latest measured trials took (waits included); None
    while there are too few. Excluded trials take no time, so only the share expected to be measured counts."""
    marks = ",".join("?" * len(modules))
    rows = conn.execute(
        f"SELECT started_at, finished_at, spec_json FROM trials WHERE run_id = ? AND module IN ({marks}) "
        "AND status = 'done' AND started_at IS NOT NULL AND finished_at IS NOT NULL ORDER BY finished_at DESC",
        (run_id, *modules)).fetchall()
    times = []
    for started, finished, spec in rows:
        if f'"{model}"' in spec:
            times.append((dt.datetime.fromisoformat(finished) - dt.datetime.fromisoformat(started)).total_seconds())
        if len(times) == 30:
            break
    if len(times) < min(3, -(-total // 6)):  # 3 trials; 1 colony for P4, which has only 6
        return None
    # a trial stopped and resumed later keeps its first start: drop the longest tenth
    kept = sorted(times)[:len(times) - len(times) // 10]
    measured_share = done / (done + excluded) if done + excluded else 1.0
    return sum(kept) / len(kept) * left * measured_share


def eta_text(seconds: float | None) -> str:
    if seconds is None:
        return "time left: measuring…"
    minutes = seconds / 60
    if minutes < 1:
        return "under 1 min left"
    if minutes < 60:
        return f"about {minutes:.0f} min left"
    hours, rest = divmod(round(minutes), 60)
    return f"about {hours} h {rest:02d} min left"
