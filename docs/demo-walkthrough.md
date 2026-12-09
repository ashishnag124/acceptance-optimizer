# Demo walkthrough (simulated project)

**This is a simulated demo, not a measurement on a real product.** The project `ordersvc` was generated for the run: its acceptance steps are short Python checks plus `sleep`, and its two "agent" evals print a hand-written Claude Code result object instead of calling a model. Waits are written at real-world length and run 60 times faster (a shell `sleep` function divides by 60, so `sleep 270` takes 4.5 s), which keeps the scanner's view realistic and the run short. One item, `agent_real`, is a real `claude -p` call. All times below are seconds of the simulation; the dollar figures of the simulated evals are invented, those of `agent_real` and of the evaluator agent are real. Run on 2026-12-09 with Claude Code 2.1.340.

## The project

- `src/api` (orders, login), `src/dashboard` (render, CSV export), `src/mcp` (`tools.py` with three MCP tools, `tool_text.py` with their descriptions), `src/vendor/limits.py` (vendor page size, page cap, rate window).
- Unit tests: `pytest -q` (2 tests). `deploy.sh` only byte-compiles (`compileall`) before uploading.
- Acceptance: one script, `e2e/acceptance.sh`, running 11 steps one after another: 7 scripted checks, a 270 s (written) vendor rate-window wait, two simulated agent sessions ($0.42 and $0.55, with a subagent on a second model in `modelUsage`), and one real `claude -p --model haiku --max-turns "$ACCEPT_MAX_TURNS" --max-budget-usd "$ACCEPT_MAX_USD"` call.
- 12 commits of history in which the suite changes together with the source areas.

## Commands, in the order of `skills/acceptance/SKILL.md`

| Step | Command | What happened |
|---|---|---|
| Set up | `accept scan` | 1 acceptance file, starts a model, 636 s of fixed waits; findings: deploy runs no unit tests, MCP tool `order_limits` and 4 routes not mentioned by any acceptance file. No path evidence: one file touching five areas never passes the co-change threshold. |
| | `accept plan` | Draft with `unit` (gate) and the whole suite as one scheduled eval, with a review note to split the script into one item per step. |
| Review notes | edit `accept.json` | Split into 12 items, `bash e2e/acceptance.sh <step>`: smoke `health`, `login`; change-tier items mapped by hand; `vendor_limits` scheduled with a new fast `vendor_config` step in the change tier; evals mapped to `src/mcp/tool_text.py`; `agent_real` without paths (full tier only); locks `model` (spacing 1 s) and `vendor`. `deploy.sh` now runs `accept run --tier gate` before upload and `accept run --no-gate` after. |
| Measure | `accept run --tier full` | 12 passes, 8.5 s, $0.97. |
| | `accept audit`, then budgets | `budget_s` 5 on every item (8 on `vendor_limits`), draft removed, `budgets` 10/15 s and $1.50, and a manifest baseline measured by running the old script once: 19.5 s, $0.97. |
| Docs-only change | `accept run` | gate + smoke only, 0.8 s. |
| Dashboard change | `accept run` | + `dashboard_render`, `dashboard_export`, 2.5 s. |
| Tool-text change | `accept run` | + both MCP items and both simulated evals, 8.4 s, $0.97. |
| Unmapped file (`src/notify/`) | `accept run` | every scripted change item, no evals, 2.6 s. |
| Break a unit test | `accept run` | `unit` fails, the rest is skipped (fail-fast), exit 1; fixed, `accept run --rerun-failed` passes. |
| Break a scripted item | `accept run` | `dashboard_export` fails with its log tail in the summary, exit 1; reverted, `--rerun-failed` passes. |
| Usage limit | `DEMO_USAGE_LIMIT=1 accept run` | `agent_search` INCONCLUSIVE, `agent_refund` skipped ("an earlier eval hit a usage limit"), exit 3; `--rerun-failed` later passes. |
| Promotion | `accept run --tier full`, `accept run --tier scheduled` | all pass. |
| Escape | change `MAX_PAGE` in `src/vendor/limits.py`, `accept run`, then `accept run --tier full` | the routine run selected only `vendor_config` and passed; the full run failed `orders_api`, which depends on the vendor cap but was mapped to `src/api/**` only. Fixed by adding `src/vendor/**` to its paths and updating the step. |
| CI check | `accept check` | 0 problems, 0 warnings. |

The run after the escape edited `e2e/acceptance.sh`, which every item names, and selected all three evals (8.4 s, $0.97). That was a selection bug, fixed afterwards (a file shared by several items is no longer an explicit match for evals); the run stays in the history as recorded.

## `accept eval` (default report, verbatim)

```
accept eval: 18 runs (all runs: 11 changed, 3 custom, 3 full, 1 scheduled) 20261209T014936..20261209T015238
SCORE 4.0/10
  capped at 4.0: 1 escape(s) in window (weighted 8.4)
  time         9.1 x0.25  saving 81.8% (conservative of available baselines); 10 at >= 90%
  cost         9.1 x0.20  test-run $ saving 81.8%; 10 at >= 90%
  quality      6.0 x0.30  10 -4 x 1 escape(s)
  reliability  9.8 x0.15  10 - 20 x 0.010 inconclusive - 2 x 0 flaky - 2 x 0 no-verdict
  hygiene     10.0 x0.10  10 - 3 x 0 evals in gate/smoke - min(4, 0) overruns - 2 x 0.00 share without budget_s - 0 draft
TIME (changed-tier runs: 11)
  baseline estimated from history (serial, every non-scheduled item; 12/12 items measured): 16s/run
  actual median 2s/run
  saved vs estimate: median 14s/run, total 139s (81.8%)
  sources (total): selection 111s, parallelism 20s, fail-fast 2s, other not run 4s, duration variance 3s
  saved vs manifest baseline (measured, 20s/run): median 18s/run, total 184s (85.6%)
  not in the comparison: 3 custom (11s, $0.97), 3 full (25s, $2.91), 1 scheduled (5s, $0.00)
TOKENS/$ (a) test-run model spend, eval items
  usd measured: baseline $0.97/run, actual median $0.00/run, saved $8.73 (81.8%)
  vs manifest baseline (measured, $0.97/run): saved $8.73 (81.8%)
  tokens measured: actual 212.1k total; saved 1.1M
  (counted as 0 tokens, no model result in log: agent_search@20261209T015139)
TOKENS (b) agent context: summary.md instead of logs (ESTIMATE, bytes/4)
  per run ~104 read vs ~232 (this run's logs) / ~1.5k (every item's log); saved in total ~1.4k / ~14.9k over 11 runs
QUALITY
  escapes 1 (orders_api) | inconclusive 1.0% of 103 | no verdict: none | flaky: none
  last full 20261209T015222, 1 routine runs since, 0d before the latest run | acceptance files tracked 100% | evals in gate/smoke: none | budget overruns 0
CHECK: escape orders_api -> .accept/runs/20261209T015222/orders_api.log
ACTIONS
  1. (+5.6) orders_api: escaped (failed in full 20261209T015222, skipped in 1 routine run(s)). Add a path rule for the files those runs changed. Gain applies once that run is outside the --since window.
  2. (+0.0) agent_refund: $1.10 in routine runs. Narrow its paths to agent-facing code (gain assumes it then runs half as often)
```

`accept eval --json` and `--md FILE` gave the same numbers. `accept eval --min-score 6` exited 1 (final score 4.0); `--min-score 3` exited 0; `--since 3 --min-score 9` (provisional: too few routine runs in the window) printed a note and exited 0.

Checked by hand from `.accept/history.jsonl`: B = sum of the 12 non-scheduled items' median seconds = 15.5 s; 11 routine runs with 30.9 s of wall time; saved 11 x 15.5 - 30.9 = 139.1 s (81.8%). Against the manifest baseline: 11 x 19.5 - 30.9 = 183.6 s (85.6%). Dollars: baseline $0.9703 per run (0.42 + 0.55 + 0.0003), actual $1.9403, saved 11 x 0.9703 - 1.9403 = $8.733 (81.8%). Reliability: 1 inconclusive in 103 executions, 10 - 20 x 0.0097 = 9.81. Tokens saved: (46,800 + 46,800 + 24,877) x 11 - 212,077 = 1,091,170. All match the script.

The score is 4.0 because of the escape, and stays there until the escaping run is outside the window (`--since`); the weighted score without the cap is 8.4.

## Real Claude calls and their cost

| Call | Tokens in / out | Cost |
|---|---|---|
| Probe of the result shape (`claude -p --output-format json --model haiku`), outside the demo | 24,860 / 4 | $0.0023 |
| `agent_real` in the first full run | 24,873 / 4 | $0.0019 |
| `agent_real` in the old script, run once for the manifest baseline | | $0.0003 |
| `agent_real` in the promotion full run, the escape full run and the run with the selection bug (three calls) | 24,873 / 4 each | $0.0003 each |
| Evaluator agent, first run (`claude --plugin-dir ... -p`, main loop on Sonnet, agent on Haiku) | 84,076 / 2,779 | $0.0604 |
| Evaluator agent, second run after the prompt fix | 77,739 / 2,938 | $0.0200 |
| Total (8 calls) | | about $0.086 |

`bin/accept` recorded the `agent_real` figures from the real output: `total_cost_usd` and `modelUsage` (`inputTokens + cacheCreationInputTokens + cacheReadInputTokens`, `outputTokens`) agreed with the log by hand. The history keeps $0.0003 for the cached calls because costs were then rounded to four decimals; they are now kept to six ($0.000251). On the evaluator's stream-json output, `usage` gave 52,863 input tokens (main loop only) and `modelUsage` 77,739 (with the Haiku subagent), which is why `modelUsage` is preferred.

The evaluator agent ran `accept eval --json`, one `grep` of the routine runs and `tail -n 40` of the escaping item's log, and returned a 15-line report whose score, time, dollar and token figures match the script. In the first run it chained a fallback with `||`, which needed approval and was denied, and its spot-check could not verify the median from `tail -5`; the prompt now asks for single commands and one `grep` that covers every routine run. In the second run it misread the agent-context total as per run; the report template and the script's wording now say "in total".
