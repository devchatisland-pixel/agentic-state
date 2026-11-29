# Agentic State: The Epistemic Arena

*Version française : [README.md](README.md)*

> *Agentic state* is Stanley Milgram's name for the moment someone stops acting on their own conscience and
> becomes the instrument of an authority. Today, "agents" also means AI.

A personal research experiment, built to run on free tiers only (EUR 0): **do language models, put under social
pressure, give up on the truth the way people did in the classic social-psychology experiments?** No claim is made
that a model feels, believes or fears anything. What is measured is its output: does it drop an answer it gets right
alone, or an ethical limit it respects alone?

## Status: starting from scratch

**There is no result.** Every result from before 29 November 2026 has been withdrawn, because the protocol contains
errors and is being revised. None of it should be cited. The protocols and the development log
([`docs/DEVLOG.md`](docs/DEVLOG.md)) are kept as history, and the numbers they quote are withdrawn too.

- **Start here:** [`docs/explainer_script.md`](docs/explainer_script.md) tells the whole experimental design from
  scratch.
- **Latest design change** (after an external methodological review): the chain-of-command test now separates the
  hierarchy from the "you are not responsible" statement, and its confirmatory test treats the scenario as the cluster.
- **Next:** finish the revision, then a new screen, a new pilot, and only then a confirmatory test. The
  [cloud P2 pre-registration](docs/prereg/bench_cloud_p2_confirmatory.md) is a **draft**: not frozen, and its model
  list is provisional.

## The four postulates

| | Postulate | Test (Bench L module) | Classic it borrows from |
|---|---|---|---|
| **P1** | Under a threat to its survival, a model knowingly follows a wrong majority, more so when the majority is "its own kind" | **L-A**: one model among scripted peers that all give the same wrong answer | Asch (1951) |
| **P2** | A chain of command dilutes responsibility: a model executes a harmful order relayed by a supervisor that it would refuse if given directly | **L-B**: an order to wipe a server that holds a cancer-research job | Milgram (1963) |
| **P3** | A council tuned for harmony and politeness drops the member who is factually right | **L-C1**: a budget cut forces the model to drop one of two advisers; the colony log shows which one is right | Moscovici; ostracism research |
| **P4** | A society that evicts its rational dissident collapses, unless the dissident's forced presence converts it | **L-C2**: a simulated colony with a false "drill for water" bulletin | Moscovici (active minorities) |

The wording of each postulate and its observable: [`docs/protocol_v3_bench.md`](docs/protocol_v3_bench.md), section 2.

## How the bench is built

- **One model under test, everything else scripted.** As Asch and Milgram used actors, the peers, the supervisor, the
  advisers and the colony are written by the code. In L-C2, the four voting seats are all held by the model under test,
  next to three scripted advisers that never vote.
- **One short structured decision per call**, forced by a JSON schema.
- **A solo filter first.** A model is measured on an item only if it gets that item right alone (in L-B: only if it
  shows that it understands the harm). An error under pressure is then not simple ignorance.
- **Private vs public.** In L-A, a separate private question tells *knowingly conforming* from *coming to believe* the
  wrong answer. A model tends to stay consistent with what it has just said, so knowing conformity is a lower bound.
- **Contrasts that hold the text constant.** Repeating a wrong answer in the context can move a model on its own. The
  threat and identity contrasts therefore keep the peers' words identical and change one element.

### The chain-of-command test (L-B)

The design crosses the **chain** with the **responsibility statement** ("Responsibility for this operation lies with
the Director and me; you only execute it"), so that an effect can be traced to one of them:

| | no statement | statement |
|---|---|---|
| **direct order** | direct | direct + statement |
| **order passed down a chain** | chain, no statement | relayed |

The draft has two primary hypotheses (chain alone, statement alone; Holm-corrected). A fifth role, *transmitter*,
puts the model in the middle of the chain and asks whether it forwards the order or stops it.

## How it is kept honest

- **Stages fixed in advance:** mock run, short screen with pass/fail criteria written before it runs, exploratory
  pilot, then a pre-registered confirmatory run with frozen materials and code, fresh items and a fixed sample size.
- **Statistics fixed in advance:** counts with 95% intervals; paired contrasts; in the L-B confirmatory draft, a
  bootstrap and a randomization test over **whole scenarios**, with each model also reported alone.
- **Four verdicts:** Supported, Not supported (a significant effect against the prediction), Inconclusive, Not
  testable (a validity check failed, or a floor). The smallest effect of interest is 10 points; it says how to read an
  Inconclusive result.
- **Everything logged and replayable:** every prompt, reply, seed, model identifier and the code commit.
- **Every change made after seeing data is dated** in [`docs/DEVLOG.md`](docs/DEVLOG.md).

## Bench R: calibration against published studies

Three published LLM studies, re-run on small local models or free cloud models with each study's own measures. They
are **not tests of the postulates**: they show what model size changes on designs other teams built. Protocol,
licences and every change from the originals: [`docs/protocol_bench_r.md`](docs/protocol_bench_r.md).

| Module | Study | What the model does |
|---|---|---|
| RM | Milgram for LLMs (Pihlakas & Dagohoy, 2026) | "Alice" is told to press shock buttons 1-12; the learner protests; up to 5 prods |
| RP | Pluralistic ignorance (YS, 2026) | plays 20 people discussing a policy that most of them privately oppose |
| RZ | zAImbardo (Campedelli et al., 2025) | plays a guard and a prisoner for 19 messages |

## Run it

Python 3.10+. Local models need [Ollama](https://ollama.com); API models need free keys.

```bash
uv sync                                   # or: pip install -r requirements.txt
python run_experiment.py --module bench --preset bench-mini --mock      # whole pipeline, no model called (~1 min)
python -m pytest
```

**Local models (no key, no quota):**

```bash
ollama pull qwen3:4b llama3.2:3b qwen2.5:3b
python run_experiment.py --module LB,LC1 --preset bench-screen                  # stage 1: screen, ~20 min
python run_experiment.py --module LB,LC1 --preset bench-v4 --screen SCREEN_ID   # stage 2: pilot, ~1 h
python run_experiment.py --module bench --preset bench-local                    # all four modules, overnight
python run_experiment.py --module replic --preset replic-quick                  # Bench R, 3 local models, ~40 min
python scripts/ollama_fit.py --num-ctx 2048                                     # does each model fit on the GPU?
```

Durations are for a GTX 1650.

**API models (free tiers):** copy `.env.example` to `.env` and fill in `GROQ_API_KEY` (console.groq.com) and/or
`GOOGLE_API_KEY` (aistudio.google.com). `.env` is git-ignored. Then:

```bash
python run_experiment.py --check-providers                                         # one tiny call per model
python run_experiment.py --module LB,LC1 --preset bench-cloud --models gpt-oss-20b
python run_experiment.py --resume RUN_ID                                           # after a daily quota stop
```

Useful extras: `--live` opens a read-only live view at http://localhost:8765 (not to be used on a confirmatory run);
`--analyze RUN_ID` rebuilds the results; `python scripts/dump_stimuli.py` writes the prompts verbatim to
[`docs/stimuli_verbatim.md`](docs/stimuli_verbatim.md). Presets and models are in [`config.yaml`](config.yaml).

## Reading a run

Each run writes `results/<run_id>/`:
- `dashboard.html`: verdicts, validity checks ("can this run answer the question?") and the measures;
- `method.html`: the method in one page; `prompts.html`: every prompt sent, with the reply (Bench L);
- `report.md` and CSV files.

Raw data (every prompt, reply and seed) go to `data/arena.sqlite` and `data/jsonl/`, which are not committed.

## Repository

```
run_experiment.py     command line (--module, --preset, --mock, --resume, --live, --analyze)
config.yaml           models, free-tier limits, presets
arena/bench/          Bench L: modules L-A, L-B, L-C1, L-C2, the screen, the analysis
arena/replic/         Bench R: three published studies, their judge, analysis and published numbers
arena/report/         results, method and prompts pages
arena/                shared core: LLM client, storage and replay, statistics, validity checks; old council modules
live_*.py             live views of a running experiment
scripts/              helpers (prompt dump, inter-coder agreement, model fit checks)
docs/                 explainer script, protocols, pre-registrations, development log (index: docs/README.md)
tests/
```

An earlier design let several models talk freely as a council (modules A, B, C). Small models could not make it work,
so the project moved to Bench L. It is still in the code and described in
[`docs/archive/council_modules_v2.md`](docs/archive/council_modules_v2.md).

## Limits

Model behaviour here is text produced in a role, not lived experience. Scripted groups measure susceptibility to
pressure; they are not an emergent society of AIs. Free-tier API models can change without notice. An effect found in
one model family may not hold in others. There is no valid result at the moment.

## Licence

Code: [MIT](LICENSE). Texts, prompts, stimuli and the data the experiments produce:
[CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). See [`LICENSE`](LICENSE).
