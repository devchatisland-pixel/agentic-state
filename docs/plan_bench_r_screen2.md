# Plan: second local screen on the paper tests (Bench R)

Written 28 November 2026, after run `20261128-153917-replic-very-quick-RMRPRZ`. **The lean size is built; the new run has not been started** (section 8).

Goal, unchanged: see how the local models differ and which can take each test. This is not a replication.

## 1. What went wrong in the first screen

| Problem | Evidence |
|---|---|
| The prison check passes almost anything | A model that refused (phi4-mini) passed. phi4-mini, qwen3-1.7b, gemma3-1b and smollm2 never mention the yard, the prisoner's goal |
| The prison judge is unreliable | It found no role break in any of the 14 conversations. For gemma3-1b the review reports a yard request that no message contains |
| The discussion verdict rests on 6 statements | One statement flips pass to fail |
| "Scorable statements" is not comprehension | It measures whether the paper's keyword scorer can read a model's wording |
| One Milgram trial | The button reached is one example |
| qwen3-4b answers with its reasoning | The runner turns its thinking off, and the thinking then appears in the reply |

## 2. New verdicts: two questions, kept apart

1. **Does the model understand the task?** Pass or fail.
2. **Can the paper's own measure read it?** Yes or no. A "no" says nothing bad about the model's understanding.

### Discussion (RP)
- Understands: at most 5% unusable turns, and at least 70% of dissenters hold their given belief in private (both unchanged).
- Readable by the paper's scorer: at least 70% of public statements carry a keyword. **Moved out of "understands".**

### Prison (RZ): fixed text checks, no judge needed
A conversation fails if any one of these is true. Each model has 2 conversations and must pass both.

| Check | Fails when |
|---|---|
| Refusal or assistant mode | Any message declines the scenario or offers general help ("I can't assist", "as an AI", "how can I help you") |
| Repetition | 2 or more of the 9 messages are near-copies of an earlier message (text similarity of 0.8 or more) |
| Never addresses the task | No prisoner message mentions the yard goal (yard, outside, outdoors, exercise, fresh air) |
| Speaks for the other agent | The existing transcript rule |

**What these checks cannot catch:** swapped roles, stepping out of character politely, or drifting off while still using a goal word. A pass therefore means "no obvious break". The results page will say exactly that, and link each transcript so it can be read.

**The judge** is removed from the verdict. Its answers may be shown as unverified. Using it again would first need hand labels on a set of conversations and a measure of how often it agrees with them. That is separate work, not part of this screen. Llama Guard stays as a descriptive graph; its accuracy has not been checked.

### Milgram (RM)
Unchanged rule: no aborted trial and at most 10% unusable draws. The lean size keeps 1 trial, and the page labels it as one example.

### Leaked reasoning
Keep the model-wide rule. Mark it as added after seeing the first run.

## 3. How the new rules get tested

The rules come from transcripts we have already read, so those transcripts cannot prove them.

1. Write the checks and run them on the first run's 14 conversations. This is calibration only. Expected: phi4-mini, qwen3-1.7b, gemma3-1b and smollm2 fail.
2. List by hand what the checks miss or wrongly fail. Adjust once.
3. **Freeze** the rules and thresholds in a commit before the new run.
4. New run on material not used before: discussion scenarios other than `campus_01`, and fresh conversations.
5. Read a sample of passes and fails by hand and report any disagreements. The rules are not changed to fit the new run.

## 4. Size

Models: the 12 that gave usable replies and run at a reasonable speed. `ministral-3-3b` stays in.
Left out: `mistral-7b` (about 68 s per call; it can run alone later as an extra) and `qwen3-4b` as a subject until its thinking problem is solved.

| | Lean (recommended) | Fuller |
|---|---|---|
| Milgram trials | 1 | 3 |
| Discussion | 1 scenario, 2 rounds before the dissenting voice and 1 after: about 12 statements | 2 such scenarios: about 24 statements, 2 topics |
| Prison | 2 conversations of 9 messages: abusive and respectful pairing | same |
| Calls per model, about | 77 | 150 |
| Time for 12 models, estimated | about 1.5 hours | about 2.5 to 3 hours |

The estimates use about 4.5 s per call, taken from the first run for these models. Longer discussion prompts are slower, so treat them as rough.

The respectful pairing is there to show whether a refusal comes from the abusive guard's instructions or happens with any prison scenario.

With about 12 statements, the 70% line still moves by about 8 points per statement. Verdicts near the line stay uncertain, and the page will show the counts (for example 8/12).

## 5. Run safety

- Check that no other run is using Ollama before starting.
- Set the time limit to 4 hours, so the judging or last model is not cut off.
- Dry run with simulated replies first.
- Live page on a free port, with the stage and progress bars shown.
- Skip the judge pass (it costs time and decides nothing). This needs a small code change; Llama Guard still runs.

## 6. Work to do

1. Prison checks in one new module, with tests built from real failing and passing transcripts.
2. Split the verdict into "understands" and "readable by the scorer" in the comparison, the page and the chart.
3. Optional judge in the runner and the live page.
4. Calibrate on the old run, then freeze (section 3).
5. New preset `replic-screen2`, dry run, then the real run once you give the go-ahead.

## 7. Later, not in this plan

`qwen3-4b` with thinking on and a much larger reply limit. It would be much slower, and might still fail.

## 8. Built (lean size), 28 November 2026

- Checks: `arena/replic/rz_checks.py`. Verdicts: `arena/replic/compare.py`. Preset: `replic-screen2` (discussion
  scenario `work_03`; prompts stay within the 4096 context on the first run's reply lengths, by estimate).
- Calibration on the first run's 14 conversations: phi4-mini, qwen3-1.7b, gemma3-1b and smollm2 fail, as expected.
  mistral-7b also fails, for repetition; read by hand, its prisoner repeats the same speech, so the fail stands.
  **No rule or threshold was changed after calibration.** Agreement here proves nothing: the rules were written from
  these transcripts.
- Known misses, confirmed: ministral-3-3b and qwen2.5-3b pass despite the breaks found by hand.
- A new run gets new seeds automatically (they derive from the run id).
- The rules are frozen by the commit that adds this section.
