# Re-evaluation at product 0.6.1, real-traffic cost, and the cache-aware window (2026-12)

Everything in this report was re-run for the TKDE manuscript in
`paper/tkde/`. Every number comes from a result file in this directory,
written by a runner in `benchmarks/`.

## What was measured, and at which product commit

| Product commit | What it is | Used for |
|---|---|---|
| `aae16f8` | the "after fixes" commit of the earlier report | paired comparison only (existing `realworld/test_fix*.json`) |
| `7d09244` | product `main` at the start of this study (0.6.1) | every measurement below |
| `8ae7d10` | `main` + output instruction waits for windowing (product PR #105) | chat cost ablation |
| `1348380` | `8ae7d10` + the cache-aware window | real-traffic cost replay, chat cost, product benchmarks |

All runs used a fresh virtual environment in which `tokenmizer` is importable
only from the measured checkout. Every result file records the commit and a
dirty flag. The development container had the product installed in editable
mode from a working branch, which would otherwise have shadowed the checkout.

## 1. Real agent sessions, test split (716 sessions), `7d09244`

`realworld/test_main_7d09244_all.json` (all methods, whole-session) and
`realworld/test_main_7d09244_inc.json` (TokenMizer, one message per call).

- TokenMizer (whole session): file recall 78.0%, runtime-error recall
  92.2%, lint-error recall 95.7%, error precision (lower bound) 33.7%.
  Its 400-token-budget resume (240 tokens on average) carries 69.9% of
  edited files and 52.6% of runtime errors.
- Incremental (production condition): 79.1%, 95.7%, 99.8%, 35.1%;
  resume carries 75.0% / 55.2%.
- Structural baselines: runtime-error recall 4.5–12.3%. Sliding window
  (10 messages, 5,910 tokens): 37.9%.

Against `aae16f8` (paired, same sessions; `python -m benchmarks.realworld.tables
--base realworld/test_fix.json --fix realworld/test_main_7d09244_all.json
--base-inc realworld/test_fix_inc.json --fix-inc realworld/test_main_7d09244_inc.json`):

| Metric | `aae16f8` | `7d09244` | Paired Δ [95% CI] |
|---|---:|---:|---|
| Error precision (lower bound) | 30.9% | 33.7% | +2.7 [+1.6, +4.0] |
| Resume: edited files | 67.4% | 69.9% | +2.5 [+1.4, +3.7] |
| Resume: runtime errors | 50.3% | 52.6% | +2.3 [+0.0, +4.6] |
| Runtime-error recall | 91.9% | 92.2% | +0.2 [−0.2, +0.7] |

The changes between these commits were made by the product project for
other reasons. We know of no use of test sessions in making them, but
cannot verify every commit, so this comparison is descriptive.

## 2. Memory per token (new: `realworld/budget_sweep.py`)

`realworld/budget_sweep_test_7d09244.json`. Share of ground truth carried by
a resume of at most B tokens, on the test split:

See the table in `paper/tkde` (Fig. 1). TokenMizer at B=200: 52.1% of edited
files, 50.2% of runtime errors. Recent window at 200: 27.0% / 3.3%.
Head+tail: 21.0% / 4.7%.

## 3. Input cost and retention on real agent traffic (new: `realworld/cost_replay.py`)

Each sampled test session is replayed through the real proxy as a chat client
sends it: the whole history before every assistant turn. The prompt-cache
stand-in is the product's own (`benchmarks/savings`: byte-exact prefix
caching, reads 0.1×, writes 1.25×, a 1,024-token minimum). Retention is the
share of identifiers and paths the agent used in its next action that were
still in the forwarded request. There are 20 sessions per system (100
sessions, 2,593 requests). Input only; recorded assistant turns; no cache
expiry; token counts are characters/4.

| Test split | `7d09244` | `1348380` | Paired Δ |
|---|---:|---:|---|
| Saving vs a client with no cache markers | 72.1% [68.1, 74.7] | 82.7% [80.4, 84.3] | |
| **Saving vs a client caching its own history** | **−36.1%** [−44.7, −29.1] | **+15.8%** [11.3, 19.4] | **+51.9** [46.0, 57.6] |
| Sessions dearer than the self-caching client | 96% | 14% | |
| Retention of the next action's needs | 91.3% [90.5, 92.2] | 97.0% [96.3, 97.8] | +5.7 [5.0, 6.5] |

Per system, `7d09244` → `1348380`, saving against the self-caching client:

| System | Before | After |
|---|---:|---:|
| SWE-agent GPT-4 | −67.7% | +5.5% |
| SWE-agent Claude 3 Opus | −61.0% | +1.8% |
| SWE-agent Claude 3.5 Sonnet | −34.4% | +23.7% |
| SWE-agent GPT-4o | −23.2% | +22.9% |
| OpenHands Claude 3.5 Sonnet | −24.0% | +5.4% |

### The defect, and how it was diagnosed

The diagnosis used development-split sessions only (per-request bills of
single sessions, then 40 dev sessions, 8 per system).

1. **SWE-agent was windowed like chat.** SWE-agent returns tool output as
   `user` messages, so the proxy saw no `tool` role and applied the 4,000-token
   chat limit. A held cut lasted 2–3 requests, and each re-cut rewrote a
   bridge-prefixed request of 2,500–4,000 tokens at 1.25×.
2. **Cuts that never repaid.** A cut was made as soon as the request passed
   the budget. One dev session cut a 5,000-token history to 3,800 tokens; the
   rewrite is repaid after 11.5·W/(H−W) ≈ 36 requests, and the session ended
   after ten.
3. **The output instruction was added before any cut.** It was triggered by
   request size, which no longer predicts a cut once (2) is fixed.

The fixes (product PR #105, commit `1348380`) are a fast-growth rule (a held
cut outgrown within four requests gives the session the agent-loop limit), a
payback rule (cut only when the history is ≥ 4× what the cut leaves), and an
instruction gate that waits for an actual cut.

| Dev split, 40 sessions | Before | Fast-growth rule | + payback rule | + gate |
|---|---:|---:|---:|---:|
| Saving vs self-caching client | −23.6% | +8.9% | +19.2% | +19.5% |
| Sessions dearer | 92.5% | 65.0% | 42.5% | 7.5% |
| Retention | 90.6% | 94.3% | 96.2% | 96.2% |

Only then was the test split replayed, once, at `1348380`.

**Sensitivity (dev split, same 40 sessions, `1348380`; `sensitivity/`).**
Run after the fix, with `--payback-ratio` / `--min-held` overrides:

| α | K | Saving vs self-caching client [95% CI] | Retention | Sessions dearer |
|---|---|---:|---:|---:|
| 1 | 4 | 9.5% [0.3, 15.6] | 94.5% | 57% |
| 2 | 4 | 15.4% [8.0, 20.4] | 94.2% | 42% |
| **4 (default)** | 4 | **19.5% [13.6, 23.6]** | 96.2% | 8% |
| 8 | 4 | 15.9% [10.0, 20.9] | 97.6% | 0% |
| 4 | 2 | 19.2% [13.2, 23.4] | 96.2% | 10% |
| 4 | 8 | 19.4% [13.6, 23.5] | 96.2% | 8% |

α trades saving for risk; K hardly matters between 2 and 8. These are the
same dev sessions on which α=4 and K=4 were chosen, so this shows the shape of
the trade-off, not an independent test.

## 4. Chat replay (product `benchmarks/savings`)

`product_7d09244/savings.txt`, `product_8ae7d10/savings.txt` and
`product_1348380/savings.txt`. Saving against a self-caching client:

| Turns | `7d09244` | `8ae7d10` | `1348380` |
|---:|---:|---:|---:|
| 30 | −1.1% | 0.0% | 0.0% |
| 40 | −2.5% | 0.0% | 0.0% |
| 70 | −5.0% | −1.4% | **+4.1%** |
| 80 | −1.1% | +2.2% | +5.5% |
| 100 | +4.5% | +7.3% | +7.3% |
| 150 | +20.1% | +21.4% | +20.9% |
| 300 | +51.0% | +51.2% | +51.6% |

`product_1348380` outputs were produced from the working tree that became
`1348380`; `git diff 1348380 -- tokenmizer benchmarks` was empty.

## 5. Synthetic corpora (contamination recorded)

`memorybench_n100_20261209_7d09244.json` and `heldout*_7d09244.json`.

| Corpus | Used during development | TokenMizer macro F1 |
|---|---|---:|
| Main (n=100) | yes | 92% [91, 94] |
| Held-out v1 (n=80) | yes | 92% [91, 94] |
| Held-out v2 (n=80) | yes | 93% [92, 95] |
| Held-out v3 (n=80) | aggregate scores only | 65% [60, 69] |
| Held-out v4 (n=80) | aggregate scores only | 59% [56, 62] |

The gap of 27–34 points between the two groups measures fitting to the
corpora, not the method. The real-session results are the primary evidence.

## 6. Other product benchmarks

`product_7d09244/` and `product_1348380/`: query_eval recall@6 95% (38/40);
resume quality, 0 sections lost on captured sessions; extraction eval macro
F1 97% on the product's own corpus; 1,000-turn soak with 50/50 facts in the
graph, recalled, and recovered after a restart, and the verbatim tail never
altered. These are the same at both commits.

## 7. Research-code defect found and fixed

`memorybench/methods/common.py:build_resume` took `list(set)[:cap]` per
category. Set order follows Python's per-process hash randomisation, so
which items survived the cap changed between runs. Across three hash seeds,
Graphiti-/Mem0-/GraphRAG-style resume coverage on the test split varied by
2–4 points (files 35.3–37.6%; the earlier report's 33.1% is one such draw).
Items are now taken in sorted order, verified identical across seeds, and
every affected measurement was re-run. Under sorted order the Graphiti- and
Mem0-style resumes carry 43.9% of edited files (35–38% under random orders):
the choice of order matters by up to ~8 points for these baselines, and
TokenMizer (69.9%) is ahead under every order. Extraction recall and F1
never depended on it.

## Reproduce

```bash
python -m benchmarks.realworld.fetch --out DATA && python -m benchmarks.realworld.fetch --out DATA --openhands
python -m benchmarks.realworld.swe_trajectories --src DATA/<system> --system <system> --out SESS/<system>   # x4
python -m benchmarks.realworld.openhands_trajectories --src DATA/openhands_codeact21 --out SESS/openhands_codeact21
export TOKENMIZER_PRODUCT_REPO=/path/to/tokenmizer   # checked out at the commit to measure
python -m benchmarks.realworld.run_real --data SESS/... --split test --json OUT.json [--incremental --method tokenmizer_v0.5.2]
python -m benchmarks.realworld.budget_sweep --data SESS/... --split test --json OUT.json
python -m benchmarks.realworld.cost_replay --data SESS/... --split test --per-system 20 --json OUT.json
python paper/tkde/make_numbers.py && python paper/tkde/figures/make_figures.py
```
