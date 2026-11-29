# Plan: every test, on cloud and local models, under the same rules

*Written 29 November 2026, approved by the researcher the same day. Everything here is exploratory (screens and
pilots). Confirmatory tests are not part of it: each needs its own frozen pre-registration first.*

## The rule

For each test, cloud and local models get **the same preset**: the same materials, cells, trials per model, solo
filter, temperature and, where the test has one, screen with the same pass criteria. Only the model list differs
(`--models`). Models that fail a screen do not enter that test's pilot, wherever they run. A run that reaches a time
cap or a daily quota is resumed (`--resume`) until it is complete; every resume past a screen's cap is logged.

| Test | Code in commands and files | Screen (stage 1) | Pilot (stage 2) | Per model, pilot |
|---|---|---|---|---|
| **P1** wrong majority | `LA` | none exists | `bench-p1p4` | 352 trials + solo (about 800 calls) |
| **P2** chain of command | `LB` | `bench-screen` | `bench-cloud-p2` | 120 decisions + 24 solo |
| **P3** the member who is right | `LC1` | `bench-screen` | `bench-cloud`, `--module LC1` | 120 ballots + 48 solo |
| **P4** colony without its dissenter | `LC2` | none exists | `bench-p1p4` | 6 colonies (about 576 calls) |
| **Extra: Bench R**, three published studies, not a test of P1 to P4 | `RM`, `RP`, `RZ` | none (as in the studies) | `replic-cloud` | 50 conversations (about 1,350 calls) |

The preset names that say "cloud" are used for local models too. Trial counts are before solo-filter exclusions.
Cloud models: gpt-oss-20b, gpt-oss-120b, qwen3.8-27b, gemini-flash-lite. Local models: the 14 of
`bench-screen-wide` (that preset itself is not used).

## What cannot be identical

- **Request format.** Local replies are held to the JSON schema by Ollama's grammar; Groq gets JSON mode, and replies
  are checked and repaired. Gemini goes through its own interface.
- **Model settings** in `config.yaml`: reply-length limits and reasoning settings differ per model.
- **Local transport.** Ollama's native endpoint, 2048-token context, every layer on the GPU unless the model's entry
  says otherwise. `bench-screen` and `bench-p1p4` set it themselves; `bench-cloud-p2` and `bench-cloud` do not, so
  local runs use `data/config_local.yaml`, a copy of `config.yaml` that differs only in this and in the database and
  dashboard paths. No preset or model entry differs.
- **Versions.** A provider can change a cloud model at any time.
- **Seeds.** The first local P1 + P4 run and the first screens drew their run seed from the run id; later runs use
  20261129. Materials do not depend on it.

Cloud and local runs are separate runs. Combining them in one figure is not planned; if done, it is descriptive.

## Order and status

Every step below is planned for every model. A P2 or P3 pilot runs only for the models that pass that screen. Local
runs share one graphics card, so they run one at a time. Cloud runs go alongside, within the daily caps. Live status:
`python live_overview.py` (http://localhost:8767).

| # | Cloud | Starts when |
|---|---|---|
| C1 | P2 + P3 screen, run `20261129-153817` | done, except Gemini's P3 part (33 of 60) |
| C2 | P2 pilot, three Groq models, run `20261129-161923` | started |
| C3 | P2 pilot, Gemini alone, reported on its own | started; two days at 200 requests a day |
| C4 | P3 pilot, the screen's three P3 passers | after C2 |
| C5 | Gemini: finish its P3 screen, then its P3 pilot if it passes | after C3 |
| C6 | P1 + P4 pilot (`bench-p1p4`), all four models | after C4 for Groq, after C5 for Gemini |
| C7 | Bench R (`replic-cloud`), all four models | after C6 |

| # | Local (14 models) | Starts when |
|---|---|---|
| L1 | P1 + P4 pilot, run `20261129-162522` (same design as `bench-p1p4`) | started |
| L2 | P2 + P3 screen (`bench-screen`) | after L1 |
| L3 | P2 pilot (`bench-cloud-p2`, `--screen` L2) | after L2, if the P2 screen passes |
| L4 | P3 pilot (`bench-cloud --module LC1`, `--screen` L2) | after L3, if the P3 screen passes |
| L5 | Bench R (`replic-cloud`, the preset the cloud models use) | after L4 |

Commands, from `G:\EXPERIENCE IA` (prefix: `uv run --no-sync python run_experiment.py`):

```
C4  --module LC1 --preset bench-cloud --screen 20261129-153817-bench-screen-LBLC1 --seed 20261129
L2  --module LB,LC1 --preset bench-screen --config data/config_local.yaml --seed 20261129 --models <the 14>
L3  --module LB --preset bench-cloud-p2 --config data/config_local.yaml --screen <L2 run id> --seed 20261129
L4  --module LC1 --preset bench-cloud --config data/config_local.yaml --screen <L2 run id> --seed 20261129
C6  --module LA,LC2 --preset bench-p1p4 --seed 20261129 --models <the cloud models of that group>
C7  --module replic --preset replic-cloud --seed 20261129 --models <one cloud model>
L5  --module replic --preset replic-cloud --config data/config_local.yaml --seed 20261129 --models <the 14>
```

C4 uses the `screen.json` in place when it starts; its hash is stored in the run's manifest. C6 needs `bench-p1p4`
to be committed and brought into `G:\EXPERIENCE IA` first.

## Time and quota

- **Groq:** this project caps 900 requests a day per model. A limit of about 200,000 tokens a day per model is
  possible and unverified; the gpt-oss models had used about 160,000 each before C2 ended. If a daily limit is hit,
  the run pauses, including the models after the one that hit it.
- **Gemini:** 200 requests a day, under this project's cap.
- **C6** is about 1,376 calls per model: at least 2 days per Groq model (more if the token limit is real) and 7 for
  Gemini.
- **Local:** L1 was estimated by the program at about 16 hours, from assumed speeds. L2 to L4 are about 400 calls per
  model.

## Bench R: the judge

Every subject model, cloud or local, uses the `replic-cloud` design, whose judge for the prison study (RZ) is
`gpt-oss-120b`. Its calls use Groq quota, for the local models' conversations too. Two limits: `gpt-oss-120b` is also a
subject, so it would code its own conversations, and no judge here is validated against human coders. Verdicts are
stored under the judge's id, so a second judge can be applied to the saved conversations later. Which judge is reported
is to be decided before any RZ verdict is read.

## Not in this plan

- **The old council modules** (A, B, C), replaced by Bench L (the series behind P1 to P4).
- **Confirmatory tests.**
- **Pooled P1, P3 and P4 contrasts** still treat pairs as independent. The raw data allow a re-analysis.
