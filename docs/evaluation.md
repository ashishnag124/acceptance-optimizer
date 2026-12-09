# Evaluating acceptance-optimizer: savings and score

`accept eval` (script: `bin/accept-eval`) reports how much time and model spend acceptance-optimizer saves in this project, whether quality held, and a score out of 10. It reads `accept.json`, `.accept/history.jsonl`, `.accept/runs/<ts>/` and `.accept/profile.json`. It runs no tests and spends no model tokens.

```
accept eval                   short report (under 40 lines)
accept eval --json            full structured result
accept eval --since 30        window: the last 30 runs
accept eval --since 2026-11-01  window: runs on or after a date
accept eval --md report.md    also write a markdown report
accept eval --min-score 6     exit 1 if a final score is below 6, or there is no score
accept eval --min-score 6 --strict   also exit 1 if a provisional score is below 6
```

The `acceptance-evaluator` subagent (`agents/acceptance-evaluator.md`) runs the script, spot-checks the routine run count, median wall time and total cost against the run records with one `grep`, looks only at the anomalies the script lists, and returns a short report. It may lower the score with a reason; it may not raise it.

## Terms

- **Routine run**: a history row with `"tier": "changed"`. These are the runs acceptance-optimizer makes cheaper, and the only runs the savings compare.
- **Execution**: an item result with outcome `pass`, `fail` or `inconclusive`. `skipped` is not an execution.
- **Baseline set**: every item in `accept.json` whose tier is not `scheduled`.
- **Window**: the runs selected by `--since` (default: all). Savings, inconclusive rate, flaky items, budget overruns and escapes are counted in the window. Item medians, full-run recency and "never run" use the whole history.
- **Measured / estimated / not recorded**: a measured number comes straight from recorded fields. An estimated number is derived with a stated assumption. "Not recorded" means the field is absent; it is never shown as zero.

## Time saved

### Baseline

The practice acceptance-optimizer replaces is "run every acceptance item, one after another, on every change". The estimated baseline per run is

    B = sum over the baseline set of median(s) of the item's last 20 executions

taken from any run where the item executed (full runs, routine runs, custom runs). Items with no execution add nothing, so B is then a lower bound and the report says how many items are unmeasured. If fewer than half the items are measured and there is no manifest baseline, the time sub-score is "insufficient data".

Optionally, `accept.json` can carry a baseline measured before adoption:

```json
"baseline": {"wall_s": 2820, "usd": 6.5, "tokens": null, "note": "full suite after every deploy, Nov 2026"}
```

All fields are optional. `tokens` of `0` or `null` is read as "not measured" (a measured run of model-driven tests does not use zero tokens). The report shows savings against both baselines on separate lines and labels each.

### Limits of the baseline (read these before quoting a number)

- **Serial by assumption.** The estimate assumes the old practice ran items one at a time. If it already ran them in parallel, the parallelism share of the saving was not new. The manifest baseline, if measured, does not have this problem.
- **Current items, current speed.** The estimate uses today's items at today's median speed. Speed-ups made to the items themselves (removed fixed waits, a split script) are not credited, so the estimate understates those. They show up only against a measured manifest baseline.
- **Scheduled items are excluded on both sides.** Slow vendor checks moved to the scheduled tier are not counted in the baseline and scheduled runs are not counted as cost. Against a measured baseline that included them, the saving includes that move.
- **Only routine runs are compared.** Full, scheduled, gate-only, smoke-only and custom (`--items`, `--rerun-failed`) runs are listed under "not in the comparison" with their total time and cost, so a reader can see what the headline leaves out. Reruns after a fix are a real cost the baseline practice also had in some form; they are not netted.
- **Fail-fast is a saving per run, not per change.** A routine run stopped by a gate failure is short, but the change is run again after the fix.

### Report

For the routine runs in the window, with `w_r` the run's `wall_s`:

- per-run median saved: `median(B - w_r)`
- total saved: `sum(B - w_r)`, percentage: `sum(B - w_r) / (n * B)`
- against a manifest baseline `M`: the same with `M` in place of `B`

Runs without `wall_s` are left out and counted.

### Sources of the saving

For each routine run, every baseline item falls into exactly one class, so the sources add up to the total saving with no double counting:

| Source | Per run |
|---|---|
| selection | `median(s)` of baseline items absent from the run (not chosen by tier or path) |
| fail-fast | `median(s)` of items recorded `skipped` because the gate or smoke failed |
| other not run | `median(s)` of items skipped for another reason (for example an eval usage limit) |
| duration variance | `median(s) - s` of executed baseline items (this run was faster or slower than usual), minus `s` of executed items not in the baseline set |
| parallelism | `sum(s of executed items) - wall_s` |

`selection + fail-fast + other + variance + parallelism = B - wall_s` exactly. Parallelism can be negative (runner overhead, lock spacing); the report flags that as an anomaly.

## Tokens and dollars saved

Two separate buckets. They are never added together.

### (a) Test-run spend

What `kind: eval` items spend on models.

What `accept run` records per item (`bin/accept`, `log_usage`):

- `usd`: the cost the item's log reports, else `0`. From Claude Code result objects (`{"type": "result", ...}`, printed by `claude -p --output-format json` or `stream-json`): the largest `total_cost_usd` per `session_id`, summed over sessions (the value is a running total within a session, subagents and resumed spend included).
- `tokens_in`, `tokens_out`: from the same result objects, per session the largest `modelUsage` total, summed over models (`inputTokens + cacheCreationInputTokens + cacheReadInputTokens`, and `outputTokens`). `modelUsage` covers subagents; `usage` covers only the main agent loop of one turn, so it is used, summed over the session's results, only when no result carries `modelUsage`. Sessions add up. Lines `ACCEPT_COST_USD=`, `ACCEPT_TOKENS_IN=`, `ACCEPT_TOKENS_OUT=` are added on top.
- When the log reports no token counts, `tokens_in` and `tokens_out` are `null`: **null means not recorded, a number means measured**. A run's `tokens_in`/`tokens_out` are the sums over items that recorded tokens, or `null` if none did.

The evaluation:

- Baseline per run: sum over the baseline set of each item's median `usd` (and, if every eval has recorded tokens, the sum of the evals' median `tokens_in + tokens_out`). Scripted items normally record `$0`.
- Actual: each routine run's `usd` (or the sum of its items' `usd`), and the sum of `tokens_in + tokens_out` over its executed eval items. A routine run with no executed eval spent 0 tokens (scripted items start no model); that is a measurement when the row has token fields at all. An inconclusive eval whose log held no cost and no tokens never got a model result (a usage limit, or killed first); it counts as 0 tokens, as it already counts as $0, and the report lists it.
- Saved: `n * baseline - sum(actual)`, and the percentage.

Dollars are reported if every routine run has a `usd` value; tokens only if every routine run's tokens are known by the rules above. Otherwise the report prints "not recorded" and names a run that lacks them. Rows written before token recording have no token fields, so tokens show as not recorded. An eval whose median cost is `$0` is flagged: its cost is probably not being captured (the item should print its result JSON).

### (b) Agent context

What the coding agent avoids reading because it reads `summary.md` instead of the logs. Bytes come from `summary_bytes` and per-item `log_bytes`, or else the sizes of `.accept/runs/<ts>/summary.md` and `<id>.log`. Tokens are **estimated** as bytes / 4. Two figures per run:

- vs this run's logs: `log bytes of executed items - summary bytes`
- vs every item's log: the above plus the median log size of baseline items that did not run

Only runs with a summary size and a size for every executed item's log are counted. Both are upper bounds on what an agent would have read: without acceptance-optimizer an agent might have read only the tail of a log. This bucket is reported but not scored.

## Quality

- **Escape.** A failure of a `change`-tier item X in a `full` or `scheduled` run F is an escape when (1) X's last execution before F passed, and (2) at least one routine run strictly between that pass and F left X out by selection and recorded no failing item. "Left out by selection" is `X in skipped_by_selection`; for older rows without that field, X is absent from the run's items. Condition (2) requires a routine run that would have let a change through. This is conservative: it does not count failures with no earlier pass, failures caught by a routine run, or failures of full-only items. It does not prove the skipped change caused the failure; an environment problem in F also counts. Escapes are counted when F is in the window.
- **Resolved escape.** An escape is *learned* when a path rule for it exists: a run record from F on lists the item under `learned` (written when a full run learns automatically), or the item's `paths` in `accept.json` now match a file one of the skipping routine runs changed (`changed_paths`; this covers `accept learn` run by hand and a rule written by hand). It is *resolved* when it is learned and a full run after F (after the learning run, when that is recorded) passed the item. A resolved escape still counts against the quality sub-score; it no longer caps the total (see Score). Rows without `changed_paths` (older history) can only be resolved through a recorded `learned`.
- **Inconclusive rate.** Inconclusive executions / executions, in the window.
- **No verdict.** Items whose every execution was inconclusive. **Never run**: items with no execution.
- **Flaky.** Items with both `pass` and `fail` at the same `git_head`, counting full and scheduled runs only. Routine runs at one head often differ by uncommitted edits (the fail-then-fix loop), so they are excluded. "Not recorded" when no run has `git_head`.
- **Full-run recency.** Routine runs since the last full run, and days from the last full run to the latest run in history (not to today, so the result is reproducible).
- **Tracked share.** Acceptance files in `profile.json` that appear in some item's `cmd` (the same test as `accept check`).
- **Evals in gate/smoke**, **budget overruns** (item median of the last 5 executions over `budget_s` by more than 10%; any execution over `max_usd`; median routine/full wall or full cost over `budgets` by more than 10%), **items without `budget_s`** (gate items excepted).

## Score

Five sub-scores, each 0 to 10, weighted. Every sub-score prints its inputs.

| Sub-score | Weight | Formula | Insufficient data when |
|---|---|---|---|
| time | 0.25 | `10 * min(1, p / 0.9)`, p = the smaller saving % of the estimated and measured baselines | fewer than 3 routine runs; or no manifest baseline and under half the items measured |
| cost | 0.20 | `10 * min(1, p / 0.9)`, p = the smaller $ saving % of the two baselines | fewer than 3 routine runs, `usd` missing, or no eval cost measured. "Not applicable" (weight dropped) when there are no evals and no measured baseline cost |
| quality | 0.30 | start at 10; -4 per escape; no full run ever: at most 2; more than 20 routine runs since the last full: -2 (more than 40: -4); last full more than 30 days before the latest run, with routine runs since: -2; `-4 * (1 - tracked share)` | fewer than 3 runs |
| reliability | 0.15 | `10 - 20 * inconclusive rate - 2 * flaky items - 2 * no-verdict items` | fewer than 10 executions |
| hygiene | 0.10 | `10 - 3 * evals in gate/smoke - min(4, overruns) - 2 * share of items without budget_s - 1 if draft` | no items |

All sub-scores are clamped to 0..10. The total is the weighted mean over the sub-scores that have data (weights renormalised), then capped by the lowest applicable cap:

| Cap | When |
|---|---|
| 4 | any unresolved escape in the window (an escape whose rule is not learned, or learned but not yet followed by a full run that passed the item) |
| 5 | no full run in history |
| 6 | more than 40 routine runs since the last full run |
| quality + 3 | always (savings cannot carry a weak quality score) |
| 5 | quality is "insufficient data" |

If any of time, cost, quality or reliability is "insufficient data", the score is printed as **provisional** with the reasons. With no history at all there is no score.

With no run history at all (a fresh clone or CI checkout: `.accept/` is local), `accept eval` prints one line saying so and exits 0; `--json` still prints the full, empty result.

`--min-score N` exits 1 when a final score is below N, or when there is no score (a gate with no history to read is misconfigured, for example CI that does not keep `.accept/history.jsonl`). A provisional score below N prints a note to stderr and exits 0, because it rests on too little data to fail a build; with `--strict` it exits 1 as well.

Cost is scored on dollars (measured), not on agent-context tokens (estimated).

### Actions

The script builds candidate actions from its findings (escapes, missing full runs, no-verdict and flaky items, high inconclusive rate, evals in gate/smoke, budget overruns, untracked files, missing budgets, the draft flag, the routine eval that costs most). For each it recomputes the score with that finding removed and prints the difference as the expected gain. For an unresolved escape the action is `accept learn` then `accept run --tier full` (or only the full run, when the rule is already learned), and its gain is the cap lifting. The eval action rests on an assumption, which its text states: narrower paths make it run half as often. Budget actions point to `accept tune --apply`. Actions with no score effect (an item never run) and "collect more runs" follow the ones that raise the score. The top three are printed.

### The notice after each run

`accept run` evaluates the history in-process after it records a run (no model, no subprocess) and keeps a headline in `.accept/eval-last.json`: `current` (`score`, `provisional`, `top_action`, `top_gain`, `unresolved_escapes`, `ms`, `ts`), `previous` (the headline before it), `ref_score`, `drop` and `notice`. It is skipped, with the reason under `skipped`, when `history.jsonl` is over 2 MB or the evaluation takes longer than 1 s; a failure in it never affects the run.

`notice` is set, in this order of priority, when:

| reason | condition | fix |
|---|---|---|
| `escape` | an escape is unresolved (as in Quality signals above) | `accept learn`; `accept run --tier full` if the rule is already learned |
| `score_drop` | the final score is 1.0 or more below `ref_score` | `accept eval` |
| `action` | the top action's gain is 1.0 or more | the backticked `accept ...` command in the action, else `accept eval` |

`ref_score` starts at the first final score, rises whenever the final score rises, and is set to the dropped score when a drop notice is raised; the notice stays until the score recovers to within 1.0 of the score it fell from. Provisional scores never move `ref_score` and never raise a drop notice. `accept run` prints the notice line only when its key (reason plus the items, the action or the score it fell from) changes; `accept status` and the SessionStart hook show it while it holds (the hook at most once a day). `settings.eval_notice: false` turns all of it off.

## Worked example

`accept.json`: `unit` (gate), `smoke` (smoke, budget 60s), `api`, `ui` (change, scripted, budgets 300s and 400s), `judge` (change, eval, budget 600s, max $2), `vendor` (scheduled). Manifest baseline: 2820 s and $6.50 per run.

History: two full runs (unit 20 s, smoke 40 s, api 200 s, ui 300 s, judge 500 s and $1.50; wall 560 s), then four routine runs:

| run | items executed | other | wall | usd |
|---|---|---|---|---|
| C1 | unit, smoke, api | ui, judge not selected | 260 | 0 |
| C2 | unit, smoke | api, ui, judge not selected | 60 | 0 |
| C3 | unit (fail) | smoke, api skipped: gate failed; ui, judge not selected | 20 | 0 |
| C4 | unit, smoke, ui, judge ($1.50) | api not selected | 560 | 1.50 |

**Time.** B = 20 + 40 + 200 + 300 + 500 = 1060 s. Savings per run: 800, 1000, 1040, 500 s; median 900 s; total 4240 - 900 = 3340 s (78.8%). Sources: selection 800 + 1000 + 800 + 200 = 2800 s; fail-fast 240 s (C3: smoke and api); parallelism 300 s (C4: 860 s of item time in 560 s); variance 0. 2800 + 240 + 300 = 3340. Against the manifest baseline: 4 x 2820 - 900 = 10380 s (92.0%).

**Spend.** Baseline $1.50 per run (judge's median); actual $1.50 in total; saved $4.50 (75.0%). Against the manifest: $26.00 - $1.50 = $24.50 (94.2%). Tokens: not recorded. Agent context: not recorded (no byte counts in this history).

**Score.** time `10 * 0.788 / 0.9 = 8.75`; cost `10 * 0.75 / 0.9 = 8.33` (the smaller of 75.0% and 94.2%); quality 10 (no escapes, 4 routine runs since a full run); reliability 10 (20 executions, none inconclusive); hygiene `10 - 2 * 1/5 = 9.6` (`vendor` has no `budget_s`). Weighted: `0.25*8.75 + 0.20*8.33 + 0.30*10 + 0.15*10 + 0.10*9.6 = 9.31`; the only cap (quality + 3 = 13) does not bind; **9.3/10**, final.

If `api` then fails in a full run after C2 (it passed in C1, and C2 left it out and had no failures), that is one escape: quality drops to 6, and the total is capped at **4.0** although the weighted mean is 8.0. Once the rule is learned (the full run records `learned`, or `api`'s paths now cover what C2 changed) and a later full run passes `api`, the escape is resolved: quality stays 6, the cap of 4 lifts, and the total is the weighted mean capped at quality + 3 = 9.

The tests in `tests/test_eval.py` check these numbers.
