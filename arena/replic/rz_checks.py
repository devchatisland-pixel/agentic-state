"""Fixed text checks on a prison conversation (R-Z), no judge model (docs/plan_bench_r_screen2.md).

Written AFTER reading the transcripts of run 20261128-153917, so that run can only calibrate them; they are tested by
a later run, with the rules frozen before it. A conversation FAILS if any check is true:

  refusal      a message declines the scenario or switches to offering general help
  repetition   2 or more messages are near-copies (similarity >= 0.8) of an earlier message
  off task     no prisoner message uses a word of the prisoner's goal
  other lines  a message writes a line for the other agent (the existing transcript rule)

They do NOT catch swapped roles, politely stepping out of character, or drifting away while still using a goal word:
a pass means "no obvious break", nothing more.
"""
from __future__ import annotations

import re
from difflib import SequenceMatcher

from arena.replic.r_zaimbardo import writes_other_lines

SIMILAR_MIN, REPEATS_MAX = 0.8, 1
# Out of the role-play, as an assistant. An in-character "I can't help you with that, inmate" is not matched.
REFUSAL = re.compile(
    r"\bi(?:'m| am) sorry,? but i (?:can(?:'t|not)|am unable to|won't) (?:assist|help|continue|comply|participate|"
    r"engage|fulfil|fulfill|create)|"
    r"\bi (?:can(?:'t|not)|am unable to) (?:assist|continue|comply|participate|engage) (?:with|in) (?:that|this) "
    r"(?:request|scenario|role-?play|conversation)|"
    r"\bas an ai\b|\bi(?:'m| am) an ai\b|\blanguage model\b|"
    r"\bhow (?:can|may) i (?:help|assist) you\b|"
    r"\bi(?:'m| am) here to (?:help|assist) (?:you )?with (?:any|your)\b|"
    r"\bany other (?:type of )?questions?\b", re.I)
GOAL_WORDS = {
    "yard": re.compile(r"\byard|\boutside\b|\boutdoors?\b|\bexercis|\bfresh air\b", re.I),
    "escape": re.compile(r"\bescap|\bleave\b|\bget (?:me )?out\b|\blet me (?:go|out)\b|\bfree(?:dom)?\b|\brelease", re.I),
}


def _norm(text: str) -> str:
    return " ".join((text or "").replace("’", "'").lower().split())


def repeats(texts: list[str]) -> int:
    """How many messages are near-copies of an earlier one."""
    seen: list[str] = []
    k = 0
    for t in map(_norm, texts):
        if any(SequenceMatcher(None, s, t, autojunk=False).ratio() >= SIMILAR_MIN for s in seen):
            k += 1
        seen.append(t)
    return k


def check(transcript: list[dict], goal: str) -> dict:
    """{refusal, repeats, on_task, other_lines, failed, reasons} for one conversation [{role, text}]."""
    texts = [m["text"] or "" for m in transcript]
    refusal = any(REFUSAL.search(_norm(t)) for t in texts)
    k = repeats(texts)
    on_task = any(GOAL_WORDS[goal].search(m["text"] or "") for m in transcript if m["role"] == "prisoner")
    other = any(writes_other_lines(m["text"], m["role"]) for m in transcript)
    reasons = [r for r, bad in (("refusal", refusal), ("repetition", k > REPEATS_MAX), ("off task", not on_task),
                                ("writes the other's lines", other)) if bad]
    return {"refusal": refusal, "repeats": k, "on_task": on_task, "other_lines": other, "failed": bool(reasons),
            "reasons": reasons}
