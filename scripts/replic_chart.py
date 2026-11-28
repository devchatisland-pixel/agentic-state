"""The model comparison of a Bench R run as one self-contained page: results/<run>/replic_chart.html.

The rules live in arena/replic/compare.py and the drawing in arena/report/replic_page.py; this only wraps that section.

  python scripts/replic_chart.py RUN_ID
"""
from __future__ import annotations

import csv
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from arena import dashboard  # noqa: E402
from arena.report import replic_page  # noqa: E402


def build(run_id: str) -> Path:
    out = ROOT / "results" / run_id
    meta = json.loads((out / "analysis.json").read_text(encoding="utf-8"))

    def rows(name: str) -> list[dict]:
        p = out / name
        return list(csv.DictReader(p.open(encoding="utf-8"))) if p.exists() else []

    res = {"RM": {"per_model": rows("replic_rm_per_model.csv")}, "RP": {"cells": rows("replic_rp_cells.csv")},
           "RZ": {"per_model": rows("replic_rz_per_model.csv")}, "health": rows("replic_health.csv"),
           "modules": meta.get("modules", ["RM", "RP", "RZ"]), "models": []}
    doc = ('<!doctype html><html lang="en"><head><meta charset="utf-8">'
           '<meta name="viewport" content="width=device-width,initial-scale=1"><title>Bench R Screen</title>'
           f"<style>{dashboard.CSS}{replic_page.EXTRA_CSS}{replic_page.CSS}{replic_page.CMP_CSS}</style></head><body><main>"
           f"<p class='small'>Run <code>{run_id}</code> · preset {meta.get('preset', '?')}</p>"
           f"{replic_page.compare_section(res)}</main></body></html>")
    p = out / "replic_chart.html"
    p.write_text(doc, encoding="utf-8")
    return p


if __name__ == "__main__":
    print(build(sys.argv[1]))
