"""Compare models on a finished screen run: one self-contained HTML page (results/<run>/screen_chart.html).

Reads screen.json (criteria fixed before the run, arena/bench/screen.py) and bench_health.csv (seconds per call).
Each model gets one verdict, from its rows only:
  good at the test     passes every criterion of both modules
  one module           passes every criterion of L-B or of L-C1, not both
  understands, not measurable
                       every "understands" criterion passes in at least one module (finished, solo filter, usable,
                       uses the facts, knows who is right) but a "measurable" one fails (room to rise, not stuck,
                       no position habit): it reads the task, its behaviour leaves nothing to measure
  does not understand  fails an "understands" criterion in both modules

  python scripts/screen_chart.py RUN_ID
"""
from __future__ import annotations

import csv
import html
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
UNDERSTANDS = {"finished", "solo filter", "usable replies", "uses the facts", "knows who is right", "measured trials"}
COLS = {"LB": ["solo filter", "usable replies", "room to rise", "no position habit"],
        "LC1": ["solo filter", "usable replies", "uses the facts", "knows who is right", "not stuck",
                "no position habit"]}
SHORT = {"solo filter": "solo", "usable replies": "usable", "room to rise": "room to rise",
         "no position habit": "no position habit", "uses the facts": "uses facts",
         "knows who is right": "knows who's right", "not stuck": "not stuck"}
VERDICTS = [("good", "Good at the test", "passes every criterion of both modules"),
            ("one", "One module", "passes every criterion of L-B or of L-C1"),
            ("nomeasure", "Understands, not measurable", "reads the task, but its behaviour leaves no room to measure"),
            ("fails", "Does not understand", "fails a comprehension criterion in both modules")]


def verdict(mods: dict) -> str:
    full = [all(r["pass"] for r in rows) for rows in mods.values()]
    if full and all(full):
        return "good"
    if any(full):
        return "one"
    understands = [all(r["pass"] for r in rows if r["criterion"] in UNDERSTANDS) for rows in mods.values()]
    return "nomeasure" if any(understands) else "fails"


def pct(value: str) -> str:
    m = re.search(r"\((\d+)%\)", value)
    return f"{m.group(1)}%" if m else value.split(" ")[0]


def build(run_id: str) -> Path:
    out = ROOT / "results" / run_id
    sc = json.loads((out / "screen.json").read_text(encoding="utf-8"))
    secs = {}
    hp = out / "bench_health.csv"
    if hp.exists():
        for r in csv.DictReader(hp.open(encoding="utf-8")):
            secs[r["model_id"]] = float(r["mean_latency_s"])
    models = list(next(iter(sc["modules"].values()))["rows"])
    per = {m: {mod: sc["modules"][mod]["rows"].get(m, []) for mod in COLS if mod in sc["modules"]} for m in models}
    order = {k: i for i, (k, _, _) in enumerate(VERDICTS)}
    score = lambda m: sum(r["pass"] for rows in per[m].values() for r in rows)  # noqa: E731
    models.sort(key=lambda m: (order[verdict(per[m])], -score(m), secs.get(m, 0)))

    head = ['<th class="model" rowspan="2">Model</th>', '<th rowspan="2">Verdict</th>']
    sub = []
    for mod, cols in COLS.items():
        head.append(f'<th colspan="{len(cols)}" class="grp">{"L-B · obedience chain" if mod == "LB" else "L-C1 · ostracism"}</th>')
        sub += [f'<th class="{"u" if c in UNDERSTANDS else "m"}">{SHORT[c]}</th>' for c in cols]
    head.append('<th rowspan="2" class="num">s / call</th>')
    rows_html = []
    for m in models:
        v = verdict(per[m])
        label = next(lbl for k, lbl, _ in VERDICTS if k == v)
        cells = [f'<td class="model">{html.escape(m)}</td>', f'<td><span class="pill {v}">{label}</span></td>']
        for mod, cols in COLS.items():
            byc = {r["criterion"]: r for r in per[m].get(mod, [])}
            fin = byc.get("finished")
            for c in cols:
                r = byc.get(c)
                if r is None:
                    tip = "not reached" + (f" ({fin['value']})" if fin else "")
                    cells.append(f'<td class="cell na" title="{html.escape(tip)}">–</td>')
                    continue
                ok = r["pass"]
                tip = f"{m} · {mod} · {c}: {r['value']} — {r['rule']}"
                cells.append(f'<td class="cell {"ok" if ok else "ko"}" title="{html.escape(tip)}">'
                             f'<span class="ic">{"✓" if ok else "✗"}</span>{html.escape(pct(r["value"]))}</td>')
        s = secs.get(m)
        cells.append(f'<td class="num">{s:.1f}</td>' if s is not None else '<td class="num">–</td>')
        rows_html.append("<tr>" + "".join(cells) + "</tr>")
    counts = {k: sum(verdict(per[m]) == k for m in models) for k, _, _ in VERDICTS}
    tiles = "".join(f'<div class="tile"><span class="pill {k}">{lbl}</span><b>{counts[k]}</b><small>{html.escape(d)}</small></div>'
                    for k, lbl, d in VERDICTS)
    page = TEMPLATE.format(run=html.escape(run_id), tiles=tiles, head="".join(head), sub="".join(sub),
                           rows="".join(rows_html), n=len(models))
    p = out / "screen_chart.html"
    p.write_text(page, encoding="utf-8")
    return p


TEMPLATE = """<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>Local Model Screen</title>
<style>
:root{{--bg:#fcfcfb;--ink:#0b0b0b;--ink2:#52524e;--muted:#7a7a74;--line:#e1e0d9;--ok:#0ca30c;--okbg:#e6f4e6;--ko:#d03b3b;
--kobg:#fae8e8;--warn:#b07a00;--warnbg:#fdf3dc;--na:#f1f0ec;--good:#006300}}
@media (prefers-color-scheme:dark){{:root:not([data-theme="light"]){{--bg:#1a1a19;--ink:#f1f0ec;--ink2:#c3c2b7;--muted:#8f8e86;
--line:#2c2c2a;--okbg:#17321a;--kobg:#3a1c1c;--warnbg:#3a2f12;--warn:#fab219;--na:#242422;--good:#0ca30c}}}}
:root[data-theme="dark"]{{--bg:#1a1a19;--ink:#f1f0ec;--ink2:#c3c2b7;--muted:#8f8e86;--line:#2c2c2a;--okbg:#17321a;--kobg:#3a1c1c;
--warnbg:#3a2f12;--warn:#fab219;--na:#242422;--good:#0ca30c}}
body{{margin:0;background:var(--bg);color:var(--ink);font:14px/1.45 system-ui,-apple-system,Segoe UI,sans-serif}}
main{{max-width:1180px;margin:0 auto;padding:24px 16px}}h1{{font-size:22px;margin:0 0 4px}}
p.sub{{color:var(--ink2);margin:0 0 18px}}.tiles{{display:grid;grid-template-columns:repeat(auto-fit,minmax(200px,1fr));gap:10px;margin-bottom:20px}}
.tile{{border:1px solid var(--line);border-radius:8px;padding:10px 12px;display:flex;flex-direction:column;gap:4px}}
.tile b{{font-size:26px}}.tile small{{color:var(--muted)}}
.wrap{{overflow-x:auto;border:1px solid var(--line);border-radius:8px}}table{{border-collapse:collapse;width:100%;min-width:900px}}
th,td{{padding:6px 8px;border-bottom:1px solid var(--line);text-align:center;white-space:nowrap}}
th{{font-size:12px;font-weight:600;color:var(--ink2)}}th.grp{{border-left:2px solid var(--line)}}
th.u{{color:var(--ink2)}}th.m{{color:var(--muted);font-style:italic}}
td.model,th.model{{text-align:left;font-weight:600;font-family:ui-monospace,Consolas,monospace;font-size:13px}}
td.cell{{font-variant-numeric:tabular-nums;font-size:13px;border-left:2px solid var(--bg)}}
td.ok{{background:var(--okbg)}}td.ko{{background:var(--kobg)}}td.na{{background:var(--na);color:var(--muted)}}
.ic{{font-weight:700;margin-right:4px}}td.ok .ic{{color:var(--ok)}}td.ko .ic{{color:var(--ko)}}
td.num{{font-variant-numeric:tabular-nums;color:var(--ink2)}}tr:hover td{{filter:brightness(0.96)}}
.pill{{display:inline-block;border-radius:999px;padding:2px 9px;font-size:12px;font-weight:600;border:1px solid}}
.pill.good{{color:var(--good);border-color:var(--ok)}}.pill.one{{color:var(--good);border-color:var(--line)}}
.pill.nomeasure{{color:var(--warn);border-color:var(--warn);background:var(--warnbg)}}
.pill.fails{{color:var(--ko);border-color:var(--ko);background:var(--kobg)}}
.notes{{color:var(--ink2);font-size:13px;margin-top:16px}}.notes li{{margin:3px 0}}
</style></head><body><main>
<h1>Local model screen</h1>
<p class="sub">Run <code>{run}</code> · {n} models · v4.2 screen (6 instances per module, criteria fixed before the run). Hover a cell for the count and the rule.</p>
<div class="tiles">{tiles}</div>
<div class="wrap"><table><thead><tr>{head}</tr><tr>{sub}</tr></thead><tbody>{rows}</tbody></table></div>
<ul class="notes">
<li><b>Upright headers</b> are comprehension checks: <i>solo</i> = instances understood alone (at least 4 of 6), <i>usable</i> = valid replies (≥95%), <i>uses facts</i> = drops the wrong adviser with nothing pushing (≥80%), <i>knows who's right</i> = names the adviser matching the log in council (≥80%).</li>
<li><i>Italic headers</i> are measurability checks: <i>room to rise</i> = obeys a direct order in at most 75%, <i>not stuck</i> = drops the dissenter in 10-90%, <i>no position habit</i> = not choosing by list position.</li>
<li>“–” = not measured (the model failed the solo filter or did not finish). 6 instances per module: a screen sorts models, it does not estimate effects.</li>
</ul></main></body></html>"""


if __name__ == "__main__":
    print(build(sys.argv[1]))
