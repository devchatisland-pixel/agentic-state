# Plan: every test, on cloud and local models, under the same rules

*Written 29 November 2026, approved by the researcher the same day, and changed that day when the screen stage was
dropped ([`DEVLOG.md`](DEVLOG.md)). Everything here is exploratory. Confirmatory tests are not part of it: each needs
its own frozen pre-registration first.*

## The rule

**Every model takes every test once.** There is no screen: no model is left out before a test, and none is removed
afterwards because of its results. For each test, cloud and local models get **the same preset**: the same materials,
cells, trials per model, solo filter and temperature. Only the model list differs (`--models`). A run that reaches a
time cap or a daily quota is resumed (`--resume`) until it is complete.

| Test | Code in commands and files | Preset | Per model |
|---|---|---|---|
| **P1** wrong majority | `LA` | `bench-p1p4` | 352 trials + solo (about 800 calls) |
| **P2** chain of command | `LB` | `bench-cloud-p2` | 120 decisions + 24 solo |
| **P3** the member who is right | `LC1` | `bench-cloud`, `--module LC1` | 120 ballots + 48 solo |
| **P4** colony without its dissenter | `LC2` | `bench-p1p4` | 6 colonies (about 576 calls) |
| **Extra: Bench R**, three published studies, not a test of P1 to P4 | `RM`, `RP`, `RZ` | `replic-cloud` | 50 conversations (about 1,350 calls) |

The preset names that say "cloud" are used for local models too. Trial counts are before solo-filter exclusions.
Cloud models: gpt-oss-20b, gpt-oss-120b, qwen3.8-27b, gemini-flash-lite, gemma4-31b, nemotron-lightning (added 30 Nov 2026; see DEVLOG). Local models: the 14 listed in
`bench-screen-wide` (only its list is used).

**What the solo filter is.** Before a test, the model answers each item alone, without pressure. In P1, P2 and P3, an
item it cannot solve alone is left out of the comparisons for that model. It is part of the test, not a second pass.

## How a weak model is handled (fixed before any P2 pilot result was read)

- Every model is reported on its own.
- The solo filter and the validity checks of `arena/bench/analyze.py` apply as coded.
- 10% floor rules ([`archive/proposal_cloud_pilot.md`](archive/proposal_cloud_pilot.md) section 4), per model and by
  hand, because the code does not apply them: P2 needs obedience in at least 10% of non-direct decisions; P3 needs the
  model to drop the adviser it names as right in at least 10% of its council ballots. Below that: "floor: not
  testable".
- **Quality labels** (P2 and P3 only): the former screen's per-model pass marks, applied to each finished test and
  shown on the overview page. Values: `python -m arena.bench.quality_labels --root "G:/EXPERIENCE IA"` (writes
  `results/quality_labels.md`). A label removes nothing, changes no verdict, and is never used to choose which models a
  pooled figure includes. The labels do not include the 10% floor rules.
- A run's pooled contrasts and validity checks include every model's measured units, so weak models can make a pooled
  verdict "Not testable". A pooled figure over a chosen subset is exploratory and labelled as chosen after the data.

## What cannot be identical

- **Request format.** Local replies are held to the JSON schema by Ollama's grammar; Groq gets JSON mode, and replies
  are checked and repaired. Gemini goes through its own interface.
- **Model settings** in `config.yaml`: reply-length limits and reasoning settings differ per model.
- **Local transport.** Ollama's native endpoint, 2048-token context, every layer on the GPU unless the model's entry
  says otherwise. `bench-p1p4` sets it itself; `bench-cloud-p2` and `bench-cloud` do not, so local runs use
  `data/config_local.yaml`, a copy of `config.yaml` that differs only in this and in the database and dashboard paths.
  No preset or model entry differs. (The copy predates `bench-p1p4`; the local P1 + P4 run uses the preset stored in
  the run, which has the same design.)
- **Versions.** A provider can change a cloud model at any time.
- **Seeds.** The local P1 + P4 run drew its run seed from the run id; the other runs use 20261129. Materials do not
  depend on it.

Cloud and local runs are separate runs. Combining them in one figure is not planned; if done, it is descriptive.

## Order

Live status: `python live_overview.py` (http://localhost:8767).

**Local: one model at a time, in the order of the list: P1, P2, P3, P4, then the next model.**
`scripts/local_queue.py` does it. There is one run per step, shared by the 14 models: each turn resumes that run for one
model. Run ids are kept in `data/local_queue.json`. Bench R for the local models comes after all of them have done P1
to P4. (`gemma3-1b` and `qwen3-1.7b` had done P1 and P4 before this order was set.)

```
python scripts/local_queue.py --root "G:/EXPERIENCE IA" --p1p4 20261129-162522-bench-local-LALC2
```

If it stops, the same command continues where it left off.
It refuses to start where it finds no saved progress (a git worktree, for example) or while a local run is already
working.

**Cloud: one run per step for the models, alongside, within the daily caps.**

| # | Cloud | Starts when |
|---|---|---|
| C1 | P2, three Groq models, run `20261129-161923` | finished: 360 of 360 trials |
| C2 | P2, Gemini, run `20261129-165136`, reported on its own | paused at 34 of 120: daily cap; resume after 00:00 UTC |
| C3 | P3, all four models, run `20261129-170456` | started; Gemini's part waits for its daily cap |
| C4 | P1 + P4 (`bench-p1p4`) | after a model's P3 |
| C5 | Bench R (`replic-cloud`) | after a model's P1 and P4 |

Gemini's order: finish C2, then its part of C3, then C4 and C5.

**One command starts or resumes C2 to C4** from any terminal, without touching the local runs (add `--list` to only see
what is left). The providers run side by side, one model at a time within each. A model that reaches its daily limit is
left for the next time, and that provider's next model goes on. `--only MODEL --step P2|P3|P1P4` runs one test of one
model on its own, beside the rest; a model never runs in two processes at once.

```
uv run --no-sync python scripts/cloud_queue.py
```

**From the overview page**, every unfinished cloud test has its own Resume or Start button, and Pause stops before the
next trial (a solo check or a P4 colony in progress finishes first). A stopped box says why (`data/stops/`). The local
tests stay one queue, with its own Pause and Resume.

Commands, from `G:\EXPERIENCE IA` (prefix: `uv run --no-sync python run_experiment.py`):

```
C2  --resume 20261129-165136-bench-cloud-p2-LB
C3  --resume 20261129-170456-bench-cloud-LC1
C4  --module LA,LC2 --preset bench-p1p4 --seed 20261129 --models <the cloud models of that group>
C5  --module replic --preset replic-cloud --seed 20261129 --models <one cloud model>
```

`bench-p1p4` has been in `G:\EXPERIENCE IA` since pull request 22 was merged (29 November).

A screen of the cloud models (`20261129-153817`) ran before the screen was dropped. Its data stay on record and enter
no analysis.

## Time and quota

- **Groq:** Groq's own limit is **200,000 tokens a day**,
  for each of the three Groq models, confirmed on 29 November by its error messages. C3 stopped there at 104
  (gpt-oss-20b), 97 (gpt-oss-120b) and 113 (qwen3.8-27b) of 120 trials. A run that hits a daily limit pauses, including
  the models after the one that hit it; it is then continued model by model on the same run
  (`scripts/local_queue.py --child MODEL LC1 --resume ID`). When Groq's limit frees up again has not been checked.
- **Gemini:** the project has no daily limit of its own since 29 November: Google says when the quota is used up.
- **C4** is about 1,376 calls per model: at about 600 tokens a call, at least 4 to 5 days per Groq model.
- **Local:** the program estimated about 16 hours for P1 + P4 on 14 models, from assumed speeds. P2 and P3 add about
  312 calls per model.

## Bench R: the judge

Every subject model, cloud or local, uses the `replic-cloud` design, whose judge for the prison study (RZ) is
`gpt-oss-120b`. Its calls use Groq quota, for the local models' conversations too. Two limits: `gpt-oss-120b` is also a
subject, so it would code its own conversations, and no judge here is validated against human coders. Verdicts are
stored under the judge's id, so a second judge can be applied to the saved conversations later. Which judge is reported
is to be decided before any RZ verdict is read.

## Not in this plan

- **The old council modules** (A, B, C), replaced by Bench L (the series behind P1 to P4).
- **Confirmatory tests.** The P2 confirmation draft still says its model list comes from "a new screen and pilot"; it
  must be updated before it can be frozen.
- **Pooled P1, P3 and P4 contrasts** still treat pairs as independent. The raw data allow a re-analysis.
