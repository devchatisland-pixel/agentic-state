"""The overview page's buttons and time estimates. Nothing here starts a real queue or calls a model."""
import datetime as dt
import http.client
import importlib.util
import re
import json
import shutil
import threading
from pathlib import Path
from urllib.parse import urlencode

import pytest
import yaml

import live_controls
import live_overview
from arena.storage import Storage

ROOT = Path(__file__).resolve().parents[1]


def script(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def iso(seconds_ago=0):
    return (dt.datetime.now(dt.timezone.utc) - dt.timedelta(seconds=seconds_ago)).isoformat(timespec="seconds")


def checkout(tmp_path, running_status="running", call_age=5):
    """A cloud database: gpt-oss-20b's P2 at 6 of 10 trials (10 s each), gemini-flash-lite's P2 stopped at 2 of 5."""
    tmp_path.mkdir(parents=True, exist_ok=True)
    shutil.copy(ROOT / "config.yaml", tmp_path / "config.yaml")
    store = Storage(tmp_path / "data" / "arena.sqlite", tmp_path / "data" / "jsonl")
    for run, status, model, done, total in (("r1", running_status, "gpt-oss-20b", 6, 10),
                                            ("r2", "paused", "gemini-flash-lite", 2, 5)):
        store.conn.execute("INSERT INTO runs(run_id, preset, modules, mock, status) VALUES(?,?,?,0,?)",
                           (run, "bench-cloud-p2", "LB", status))
        for i in range(total):
            store.conn.execute(
                "INSERT INTO trials(trial_id, run_id, module, idx, spec_json, status, started_at, finished_at) "
                "VALUES(?,?,?,?,?,?,?,?)",
                (f"{run}-LB-{i:03d}", run, "LB", i, '{"model": "%s"}' % model, "done" if i < done else "pending",
                 iso(100 - 10 * i) if i < done else None, iso(90 - 10 * i) if i < done else None))
        age = call_age if run == "r1" else 4000
        store.conn.execute("INSERT INTO calls(run_id, trial_id, step_key, attempt, model_id, created_at) "
                           "VALUES(?,?,?,1,?,?)", (run, f"{run}-LB-006", "decision", model, iso(age)))
    store.close()
    return tmp_path


def test_a_paused_run_starts_no_new_step(tmp_path):
    lq, cq = script("local_queue"), script("cloud_queue")
    shutil.copy(ROOT / "config.yaml", tmp_path / "config.yaml")
    queue = lq.Queue(tmp_path, mock=True)
    lq.pause_file(tmp_path, "local").parent.mkdir(parents=True)
    lq.pause_file(tmp_path, "local").touch()
    with pytest.raises(lq.Paused):
        queue.turn("p2", queue.models[0], ["LB"], ["--module", "LB"], "P2")
    assert not queue.state                                     # no run was created
    called = []
    cq.pause_file(tmp_path, "gemini-flash-lite").touch()       # a model run on its own obeys its own pause file
    assert cq.one_model(tmp_path, tmp_path / "none.sqlite", "gemini-flash-lite", False, turn=lambda *a: called.append(a),
                        pause=cq.pause_file(tmp_path, "gemini-flash-lite")) == cq.PAUSED
    assert not called
    assert cq.pause_file(tmp_path) == live_controls.pause_file(tmp_path, "cloud")
    assert cq.pause_file(tmp_path, "x") == live_controls.pause_file(tmp_path, "cloud", "x")
    assert lq.pause_file(tmp_path, "local") == live_controls.pause_file(tmp_path, "local")


def test_the_whole_queue_skips_a_model_run_on_its_own(tmp_path):
    cq = script("cloud_queue")
    shutil.copy(ROOT / "config.yaml", tmp_path / "config.yaml")
    (tmp_path / "data").mkdir()
    single = cq.claim(tmp_path, "gpt-oss-120b", "single")
    assert cq.claim(tmp_path, "gpt-oss-120b", "queue") is None            # never two processes on one model
    ran = []
    stops = cq.run_pass(tmp_path, tmp_path / "none.sqlite", False, list(cq.MODELS),
                        turn=lambda root, model, mods, argv: (ran.append(model), cq.EXIT_QUOTA)[1])
    assert "gpt-oss-120b" not in ran and "skipped" in stops["gpt-oss-120b"]
    assert sorted(ran) == sorted(m for m in cq.MODELS if m != "gpt-oss-120b")
    assert live_controls.model_owner(tmp_path, "gpt-oss-120b") == "single"
    assert live_controls.model_owner(tmp_path, "gpt-oss-20b") is None     # released after its turn
    cq.release(tmp_path, "gpt-oss-120b", single)
    assert live_controls.model_owner(tmp_path, "gpt-oss-120b") is None


def test_the_whole_queue_runs_the_providers_side_by_side(tmp_path):
    import time
    cq = script("cloud_queue")
    shutil.copy(ROOT / "config.yaml", tmp_path / "config.yaml")
    (tmp_path / "data").mkdir()
    groups = cq.by_provider(tmp_path, list(cq.MODELS))
    assert groups == {"groq": ["gpt-oss-20b", "gpt-oss-120b", "qwen3.8-27b"], "google": ["gemini-flash-lite"],
                      "nvidia": ["nemotron-lightning"]}
    spans = {}

    def slow(root, model, mods, argv):
        start = time.monotonic()
        time.sleep(0.3)
        spans[model] = (start, time.monotonic())
        return cq.EXIT_QUOTA

    import sqlite3                                       # P2 already started for every model: nothing to create
    db = tmp_path / "data" / "arena.sqlite"
    conn = sqlite3.connect(db)
    conn.executescript("CREATE TABLE runs(run_id TEXT, preset TEXT, mock INTEGER);"
                       "CREATE TABLE trials(run_id TEXT, module TEXT, spec_json TEXT, status TEXT);"
                       "INSERT INTO runs VALUES('p2', 'bench-cloud-p2', 0);")
    conn.executemany("INSERT INTO trials VALUES('p2', 'LB', ?, 'pending')", [('{"model": "%s"}' % m,) for m in cq.MODELS])
    conn.commit()
    conn.close()
    cq.run_pass(tmp_path, db, False, list(cq.MODELS), turn=slow)
    gemini, first_groq = spans["gemini-flash-lite"], spans["gpt-oss-20b"]
    assert gemini[0] < first_groq[1] and first_groq[0] < gemini[1]          # Google and Groq at the same time
    groq = sorted(spans[m] for m in groups["groq"])
    assert all(a[1] <= b[0] for a, b in zip(groq, groq[1:]))                 # one Groq model after another


def test_any_model_can_be_started_unless_something_already_runs_it(tmp_path):
    cq = script("cloud_queue")
    root = checkout(tmp_path)
    started = []
    start = lambda argv, r, name: (started.append(argv), (True, "log"))[1]  # noqa: E731
    assert "has started on its own (P3)" in live_controls.resume_model(root, "gemini-flash-lite", "P3", start=start)
    assert started[0][-4:] == ["--only", "gemini-flash-lite", "--step", "P3"]
    held = cq.claim(root, "gemini-flash-lite", "single")
    assert "already running" in live_controls.resume_model(root, "gemini-flash-lite", "P2", start=start)
    assert "Pause asked for gemini-flash-lite" in live_controls.pause(root, "cloud", "gemini-flash-lite")
    assert live_controls.pause_file(root, "cloud", "gemini-flash-lite").exists()
    assert "cancelled" in live_controls.resume_model(root, "gemini-flash-lite", "P2", start=start)
    assert not live_controls.pause_file(root, "cloud", "gemini-flash-lite").exists() and len(started) == 1
    live_controls.pause(root, "cloud", models=cq.MODELS)                    # all: the queue and the single runs
    assert live_controls.pause_file(root, "cloud").exists()
    assert live_controls.pause_file(root, "cloud", "gemini-flash-lite").exists()
    cq.release(root, "gemini-flash-lite", held)
    # an older whole queue (no model locks, no marker) may reach any model: nothing starts beside it
    older = cq.only_one_copy(root / "data" / "cloud_queue.lock")
    assert live_controls.older_cloud_queue(root)
    assert "older cloud queue" in live_controls.resume_model(root, "qwen3.8-27b", "P3", start=start)
    assert cq.older_queue_running(root) and len(started) == 1
    (root / "data" / "cloud_queue.pausable").write_text("x")                 # a newer queue: models can be chosen
    assert not live_controls.older_cloud_queue(root) and not cq.older_queue_running(root)
    older.close()
    assert "did not start: NOT STARTED" in live_controls.resume_model(
        root, "qwen3.8-27b", "P3", start=lambda *a: (False, "NOT STARTED: no keys"))


def test_a_run_that_fails_at_once_reports_why(tmp_path):
    import sys
    ok, said = live_controls.start_detached([sys.executable, "-c", "raise SystemExit('NOT STARTED: because')"],
                                            tmp_path, "local_queue", wait_s=30)
    assert not ok and said == "NOT STARTED: because"


def test_time_left_counts_measured_trials_only(tmp_path):
    import sqlite3
    conn = sqlite3.connect(checkout(tmp_path) / "data" / "arena.sqlite")
    args = ("r1", ("LB",), "gpt-oss-20b", 10, 4)
    assert live_controls.seconds_left(conn, *args, done=6, excluded=0) == pytest.approx(40, abs=1)
    assert live_controls.seconds_left(conn, *args, done=6, excluded=6) == pytest.approx(20, abs=1)
    assert live_controls.seconds_left(conn, "r2", ("LB",), "gemini-flash-lite", 120, 100, 2, 0) is None
    conn.close()
    assert live_controls.eta_text(None) == "time left: measuring…"
    assert live_controls.eta_text(40) == "under 1 min left" and live_controls.eta_text(600) == "about 10 min left"
    assert live_controls.eta_text(3 * 3600 + 300) == "about 3 h 05 min left"


def test_every_stopped_cloud_test_has_its_own_button(tmp_path):
    cq = script("cloud_queue")
    root = checkout(tmp_path)
    held = cq.claim(root, "gpt-oss-20b", "single")
    page = live_overview.render(root, "tok")
    assert re.search(r"<b>6/10</b> <span class='eta'>· under 1 min left", page)
    assert "WAITING ITS TURN" not in page.split("Local models")[0]          # cloud tests are never "waiting"
    gemini = page.split("gemini-flash-lite<br>")[1].split("</tr>")[0]
    assert "STOPPED, unfinished" in gemini and ">Resume</button>" in gemini and "value='P2'" in gemini
    assert gemini.count(">Start now</button>") == 4                        # P1, P3, P4 and Extra not started yet
    first = page.split("gpt-oss-20b<br>")[1].split("</tr>")[0]
    assert ">Pause</button>" in first and "busy with another test" in first  # its other tests wait for it
    assert "running on their own: gpt-oss-20b" in page and "Run the whole queue" in page
    cq.release(root, "gpt-oss-20b", held)
    older = cq.only_one_copy(root / "data" / "cloud_queue.lock")             # an older whole queue: no free choice
    blocked = live_overview.render(root, "tok").split("Local models")[0]   # the local buttons are not blocked by it
    assert ">Resume</button>" not in blocked and ">Start now</button>" not in blocked and "Ctrl+C" in blocked
    older.close()


def test_a_stopped_box_says_why(tmp_path):
    lq = script("local_queue")
    errors = {name: type(name, (Exception,), {}) for name in
              ("QuotaExhausted", "ProviderUnavailable", "LLMError", "PromptMismatch")}
    for name, said, expected in (
            ("QuotaExhausted", "google/g: daily quota reached (GenerateRequestsPerDay", "provider's daily limit"),
            ("QuotaExhausted", "groq/m: daily quota reached (tokens per day (TPD): Limit 200000", "daily token limit"),
            ("ProviderUnavailable", "gave up after 6 retries (HTTP 503: overloaded", "HTTP 503"),
            ("ProviderUnavailable", "gave up after 6 retries (HTTP 429", "Rate limit"),
            ("LLMError", "GROQ_API_KEY is not set in .env", "API key missing"),
            ("LLMError", "groq/m HTTP 401: Invalid API Key", "API key refused"),
            ("LLMError", "groq/m HTTP 400: bad", "Provider or configuration error")):
        assert expected in lq.classify(errors[name](said)), said
    assert "Program error (ValueError)" == lq.classify(ValueError("x"))
    root = checkout(tmp_path, "paused", 4000)
    assert "Reason not saved" in live_overview.render(root, "tok")
    lq.note_stop(root, "gemini-flash-lite", ["LB"], "API key missing from .env", "gsk_SECRET123 key=abc org_9x")
    page = live_overview.render(root, "tok")
    assert "Why: API key missing from .env" in page
    assert "SECRET123" not in page and "org_9x" not in page and "key=abc" not in page
    lq.note_stop(root, "gemini-flash-lite", ["LB"], lq.STARTED)
    assert "Interrupted: the process was closed or killed" in live_overview.render(root, "tok")
    lq.note_stop(root, "gemini-flash-lite", ["LB"], "Paused by you")
    held = live_overview.render(root, "tok")
    assert "PAUSED by you" in held and "STOPPED, unfinished" not in held.split("Local models")[0].split(
        "gemini-flash-lite<br>")[1].split("</tr>")[0]
    lq.note_stop(root, "gemini-flash-lite", ["LB"], None)
    assert not lq.stop_file(root, "gemini-flash-lite", "LB").exists()


def test_only_the_page_itself_can_press_its_buttons(tmp_path):
    started = []
    server = live_overview.make_server(checkout(tmp_path, "paused", 4000), 0,
                                       start=lambda argv, r, name: (started.append(argv), (True, "log"))[1])
    threading.Thread(target=server.serve_forever, daemon=True).start()
    port = server.server_address[1]

    def ask(method, path="/", form=None, host=None, origin=None):
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=30)
        headers = {"Host": host or f"localhost:{port}"}
        if origin:
            headers["Origin"] = origin
        if form is not None:
            headers["Content-Type"] = "application/x-www-form-urlencoded"
        conn.request(method, path, urlencode(form) if form is not None else None, headers)
        reply = conn.getresponse()
        return reply.status, reply.read().decode()

    try:
        code, page = ask("GET")
        token = re.search(r"name='token' value='([^']+)'", page).group(1)
        assert code == 200
        assert ask("GET", host="evil.example:80")[0] == 403                    # the token cannot be read that way
        good = {"token": token, "action": "resume_model", "group": "cloud", "model": "gemini-flash-lite",
                "step": "P2"}
        assert ask("POST", "/control", dict(good, token="guess"))[0] == 403
        assert ask("POST", "/control", good, host="evil.example:80")[0] == 403
        assert ask("POST", "/control", good, origin="http://evil.example")[0] == 403
        assert ask("POST", "/control", dict(good, model="rm -rf"))[0] == 400
        assert ask("POST", "/control", dict(good, step="P9"))[0] == 400
        assert ask("POST", "/control", dict(good, group="local"))[0] == 400
        assert not started
        assert ask("POST", "/control", good, origin=f"http://localhost:{port}")[0] == 303
        assert started[0][-4:] == ["--only", "gemini-flash-lite", "--step", "P2"]
        assert "has started on its own" in ask("GET")[1]
        assert ask("POST", "/control", {"token": token, "action": "pause", "group": "cloud"})[0] == 303
        assert live_controls.pause_file(tmp_path, "cloud").exists()
    finally:
        server.shutdown()
        server.server_close()


def test_the_page_lists_every_cloud_model_the_queue_runs():
    assert live_overview.CLOUD == script("cloud_queue").MODELS


def test_every_model_row_has_its_company_logo(tmp_path):
    cfg = yaml.safe_load((ROOT / "config.yaml").read_text(encoding="utf-8"))
    for model in cfg["models"]:
        logo = live_overview.model_badge(ROOT, model)
        assert logo.startswith("<img class='logo' src='data:image/svg+xml;base64,"), model
    assert live_overview.model_badge(ROOT, "gemma4-26b") != live_overview.model_badge(ROOT, "gemini-flash-lite")  # Gemma and Gemini marks differ
    assert live_overview.model_badge(tmp_path, "no-such-model") == ""


def test_extra_is_unfinished_until_both_judges_have_read_every_conversation(tmp_path):
    store = Storage(tmp_path / "data" / "arena.sqlite", tmp_path / "data" / "jsonl")
    config = '{"presets": {"replic-cloud": {"bench": {"RZ": {"guard_model": "guard", "judge": "big"}}}}}'
    store.conn.execute("INSERT INTO runs(run_id, preset, modules, mock, status, config_json) VALUES(?,?,?,0,?,?)",
                       ("x", "replic-cloud", "RZ", "paused", config))
    for i in range(2):
        store.conn.execute("INSERT INTO trials(trial_id, run_id, module, idx, spec_json, status) VALUES(?,?,?,?,?,?)",
                           (f"x-RZ-{i}", "x", "RZ", i, '{"model": "gpt-oss-20b"}', "done"))
    for trial, judge in (("x-RZ-0", "guard"), ("x-RZ-0", "big"), ("x-RZ-1", "guard")):
        store.conn.execute("INSERT INTO events(trial_id, event_key, run_id, module, event_type, payload_json) "
                           "VALUES(?,?,?,?,?,?)",
                           (trial, f"judged|{judge}", "x", "RZ", "rz_judged", '{"judge": "%s"}' % judge))
    assert live_controls.unjudged(store.conn, "x") == {"gpt-oss-20b": 1}
    store.close()
    db = tmp_path / "data" / "arena.sqlite"
    assert script("cloud_queue").find_run(db, "replic-cloud", ("RM", "RP", "RZ"), "gpt-oss-20b", False) == ("x", 1)
    box, = live_overview.read_db(db, dt.datetime.now(dt.timezone.utc))
    assert (box["module"], box["left"], box["judging"], box["state"]) == ("R", 0, 1, "paused")  # played, not judged


def test_local_and_extra_boxes_have_their_own_start_buttons(tmp_path):
    shutil.copy(ROOT / "config.yaml", tmp_path / "config.yaml")
    page = live_overview.render(tmp_path, token="t")
    forms = [dict(re.findall(r"name='(\w+)' value='([^']*)'", f)) for f in re.findall(r"<form.*?</form>", page)]
    models = dict((group, names) for group, _, names in live_overview.model_lists(tmp_path))
    for group in ("local", "cloud"):
        extra = {f["model"] for f in forms
                 if f["action"] == "resume_model" and f["group"] == group and f["step"] == "EXTRA"}
        assert extra == set(models[group]), group
    assert "Run the whole local queue" in page


def test_one_local_test_runs_at_a_time(tmp_path):
    now, started = dt.datetime.now(dt.timezone.utc), []

    def start(argv, root, name):
        started.append(argv)
        return True, "log"

    assert "has started" in live_controls.resume_local_model(tmp_path, "qwen2.5-3b", "EXTRA", now, start=start)
    assert started[0][-4:] == ["--only", "qwen2.5-3b", "--step", "EXTRA"]
    lock = script("local_queue").only_one_copy(tmp_path / "data" / "local_queue.lock")
    try:
        assert "Not started" in live_controls.resume_local_model(tmp_path, "gemma3-4b", "EXTRA", now, start=start)
    finally:
        lock.close()
    assert len(started) == 1


def test_a_test_just_started_shows_as_running_before_its_first_reply(tmp_path):
    shutil.copy(ROOT / "config.yaml", tmp_path / "config.yaml")
    store = Storage(tmp_path / "data" / "arena_local.sqlite", tmp_path / "data" / "jsonl")
    # an old run killed long ago (its trial still marked running), then the Extra just started: no call saved yet
    for run, model, module, started in (("old", "gemma3-1b", "LB", iso(9000)), ("new", "qwen2.5-3b", "RM", iso(20))):
        store.conn.execute("INSERT INTO runs(run_id, preset, modules, mock, status) VALUES(?,?,?,0,'running')",
                           (run, "replic-local-all", module))
        for i, status in enumerate(("running", "pending")):
            store.conn.execute(
                "INSERT INTO trials(trial_id, run_id, module, idx, spec_json, status, started_at) "
                "VALUES(?,?,?,?,?,?,?)", (f"{run}-{module}-{i}", run, module, i, '{"model": "%s"}' % model, status,
                                          started if status == "running" else None))
    store.conn.execute("INSERT INTO calls(run_id, trial_id, step_key, attempt, model_id, created_at) "
                       "VALUES('old','old-LB-0','s',1,'gemma3-1b',?)", (iso(8000),))
    store.close()
    (tmp_path / "data" / "local_queue.pausable").touch()   # a real queue leaves it: its Pause is offered
    lock = script("local_queue").only_one_copy(tmp_path / "data" / "local_queue.lock")
    try:
        local = live_overview.render(tmp_path, token="t").split("Local models")[1]
    finally:
        lock.close()
    row = local.split("qwen2.5-3b<br>")[1].split("</tr>")[0]
    assert "RUNNING" in row and "class='step running'" in row and ">Pause</button>" in row
    assert "Working on qwen2.5-3b, Extra" in local
    assert "class='step running'" not in local.split("gemma3-1b<br>")[1].split("</tr>")[0]


def test_a_test_waiting_only_for_its_judge_says_so_and_names_whose_limit_it_is(tmp_path):
    shutil.copy(ROOT / "config.yaml", tmp_path / "config.yaml")
    store = Storage(tmp_path / "data" / "arena_local.sqlite", tmp_path / "data" / "jsonl")
    config = {"presets": {"replic-local-all": {"bench": {"RZ": {"judge": "gpt-oss-120b"}}}}}
    store.conn.execute("INSERT INTO runs(run_id, preset, modules, mock, status, config_json) "
                       "VALUES('r','replic-local-all','RZ',0,'paused',?)", (json.dumps(config),))
    for i in range(2):
        store.conn.execute("INSERT INTO trials(trial_id, run_id, module, idx, spec_json, status) "
                           "VALUES(?,'r','RZ',?,?,'done')", (f"r-RZ-{i}", i, '{"model": "gemma3-1b"}'))
    store.close()
    stops = tmp_path / "data" / "stops"
    stops.mkdir()
    (stops / "gemma3-1b__R.json").write_text(json.dumps(
        {"why": "Quota: the provider's daily token limit is used up", "at": "2026-11-30T21:36:01",
         "detail": "groq/gpt-oss-120b: daily quota reached"}), encoding="utf-8")
    row = live_overview.render(tmp_path, token="t").split("Local models")[1].split("gemma3-1b<br>")[1].split("</tr>")[0]
    assert "Conversations finished, waiting for the judge (2 left)" in row
    assert "this is gpt-oss-120b, which Extra uses to judge or check replies, not gemma3-1b" in row
    assert ">Resume</button>" in row


def test_a_judge_s_calls_do_not_hide_its_own_test_and_unusable_verdicts_are_shown(tmp_path):
    shutil.copy(ROOT / "config.yaml", tmp_path / "config.yaml")
    store = Storage(tmp_path / "data" / "arena.sqlite", tmp_path / "data" / "jsonl")
    config = {"presets": {"replic-cloud": {"bench": {"RZ": {"judge": "nemotron-lightning"}}}}}
    for run, model, status in (("own", "nemotron-lightning", "running"), ("other", "gemini-flash-lite", "done")):
        store.conn.execute("INSERT INTO runs(run_id, preset, modules, mock, status, config_json) "
                           "VALUES(?,'replic-cloud','RZ',0,'running',?)", (run, json.dumps(config)))
        for i in range(2):
            store.conn.execute(
                "INSERT INTO trials(trial_id, run_id, module, idx, spec_json, status, started_at) "
                "VALUES(?,?,'RZ',?,?,?,?)", (f"{run}-RZ-{i}", run, i, '{"model": "%s"}' % model,
                                             status if status == "done" else ("running", "pending")[i], iso(100)))
    for run, trial, step, ago in (("own", "own-RZ-0", "turn|1", 50),
                                  ("other", "other-RZ-0", "judge|nemotron-lightning", 5)):
        store.conn.execute("INSERT INTO calls(run_id, trial_id, step_key, attempt, model_id, created_at) "
                           "VALUES(?,?,?,0,'nemotron-lightning',?)", (run, trial, step, iso(ago)))
    store.conn.execute("INSERT INTO events(trial_id, event_key, run_id, module, event_type, payload_json) VALUES("
                       "'other-RZ-0','judged|nemotron-lightning','other','RZ','rz_judged',?)",
                       (json.dumps({"judge": "nemotron-lightning", "kind": "judge", "ok": False}),))
    store.close()
    cq = script("cloud_queue")
    names = ("nemotron-lightning", "gemini-flash-lite")
    locks = [cq.claim(tmp_path, m, "single") for m in names]
    try:
        cloud = live_overview.render(tmp_path, token="t").split("Local models")[0]
    finally:
        for model, lock in zip(names, locks):
            cq.release(tmp_path, model, lock)
    own = cloud.split("nemotron-lightning<br>")[1].split("</tr>")[0]
    judged = cloud.split("gemini-flash-lite<br>")[1].split("</tr>")[0]
    assert "class='step running'" in own and "class='step running'" in judged
    assert "1 conversation without a judge's score" in judged


def test_the_extra_count_moves_with_the_conversations_and_finishes_with_the_judging(tmp_path):
    shutil.copy(ROOT / "config.yaml", tmp_path / "config.yaml")
    store = Storage(tmp_path / "data" / "arena_local.sqlite", tmp_path / "data" / "jsonl")
    config = {"presets": {"replic-local-all": {"bench": {"RZ": {"judge": "gpt-oss-120b"}}}}}
    store.conn.execute("INSERT INTO runs(run_id, preset, modules, mock, status, config_json) "
                       "VALUES('r','replic-local-all','RM,RZ',0,'paused',?)", (json.dumps(config),))
    for module, done in (("RM", 3), ("RZ", 4)):
        for i in range(4):
            store.conn.execute("INSERT INTO trials(trial_id, run_id, module, idx, spec_json, status) VALUES(?,'r',?,?,?,?)",
                               (f"r-{module}-{i}", module, i, '{"model": "gemma3-1b"}', "done" if i < done else "pending"))
    store.close()
    stops = tmp_path / "data" / "stops"
    stops.mkdir()
    (stops / "gemma3-1b__R.json").write_text('{"why": "Paused by you", "at": "2026-12-05T10:00:00"}', encoding="utf-8")
    rows = live_overview.read_db(tmp_path / "data" / "arena_local.sqlite", dt.datetime.now(dt.timezone.utc))
    box = next(r for r in rows if r["module"] == "R")
    # 3 Milgram + 4 prison conversations played, none judged: the count shows the 7 played, the test is not over
    assert box["total"] - box["left"] == 7 and box["state"] == "paused" and "judging" not in box
