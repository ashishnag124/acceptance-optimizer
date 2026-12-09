# Demo walkthrough (simulated project, v0.3 flow)

**This is a simulated demo, not a measurement on a real product.** The project `ordersvc` was generated for the run (`tools/mkdemo.sh`, plus a deploy script that calls `bash e2e/acceptance.sh`, a GitHub Actions deploy workflow and a Makefile). Its acceptance steps are short Python checks plus `sleep`, and its two "agent" evals print a hand-written Claude Code result object instead of calling a model. Waits are written at real-world length and run 60 times faster (a shell `sleep` function divides by 60), which keeps the scanner's view realistic and the run short. One item, `agent_real`, is a real `claude -p --model haiku` call. All times are seconds of the simulation; the dollar figures of the simulated evals are invented ($0.42 and $0.55 per run), those of `agent_real` and of the live Claude Code checks below are real. Run on 2026-12-09 with Claude Code 2.1.340, the plugin installed by `install.sh` from a locally served build of the site (nothing was published).

## The project

- `src/api` (orders, login), `src/dashboard` (render, CSV export), `src/mcp` (MCP tools and their descriptions in `tool_text.py`), `src/vendor/limits.py` (vendor page size, page cap, rate window).
- Unit tests: `pytest -q`. `deploy.sh` and `.github/workflows/deploy.yml` ran the whole acceptance script, `bash e2e/acceptance.sh`, on every deploy: 11 steps one after another, including a 270 s (written) vendor rate-window wait, two simulated agent sessions and the real `claude -p` call.
- The old suite, timed once: 19.6 s per deploy.

## Commands, in the order of `skills/accept-setup/SKILL.md` and `skills/acceptance/SKILL.md`

| Step | Command | What happened |
|---|---|---|
| First look | `accept status` | unplanned: 1 acceptance file, no `accept.json`; fix: `accept scan`, then `accept plan`. |
| Set up | `accept scan`, `accept plan` | draft with `unit` (gate) and the whole script as one scheduled eval, with a review note to split it. |
| Review notes | edit `accept.json` | split into one item per step, `bash e2e/acceptance.sh <step>`: smoke `health`, `login`; change-tier items mapped to their source areas; evals mapped to `src/mcp/tool_text.py` with a `model` lock; `agent_real` without paths (full tier only); `vendor_limits` scheduled. |
| Measure | `accept run --tier full` | all pass, 11.5 s, $0.97. |
| Budgets | `accept tune --apply` | `budget_s` per item from the run, `budgets` set, draft removed. |
| Wire | `accept wire`, then `accept wire --apply` | dry run listed 2 edits (`deploy.sh`, `.github/workflows/deploy.yml`: `bash e2e/acceptance.sh` replaced by `accept run`) and the installs (`scripts/accept`, `accept-eval`, `accept-wire`, a pre-push hook, `.github/workflows/accept.yml`, `.accept/` in `.gitignore`); `--apply` made them with backups in `.accept/wire.json`. |
| CI check | `accept check` | 0 problems; committed. |
| Status | `accept status` | ok, wired. A fresh clone also reads as wired, but stale ("No full run recorded yet"), because `.accept/` is not committed. |
| Docs-only change | `accept run` | gate + smoke only, 0.8 s. |
| Dashboard change | `accept run` | + `dashboard_render`, `dashboard_export`, 2.5 s. |
| New acceptance file | write `tests/e2e/test_checkout.py` | `accept status` went stale; `accept register tests/e2e/test_checkout.py` added item `test_checkout` (change tier) with paths `src/api/**` from its imports. |
| Break a unit test | `accept run` | `unit` fails, the rest is skipped (fail-fast), exit 1; fixed. |
| Fast vendor check | add a `vendor_config` step and item (`src/vendor/**`) | |
| Escape | lower `MAX_PAGE` in `src/vendor/limits.py`, `accept run`, then `accept run --tier full` | the routine run selected only `vendor_config` and passed; the full run failed `orders_api`, which depends on the page cap but was mapped to `src/api/**` only. The run learned `src/vendor/**` for `orders_api` (`accept learn` does the same by hand). After the fix, a routine run on `src/vendor/` selected `orders_api`. |
| Tool-text change | `accept run` | + both MCP items and both simulated evals, 8.4 s, $0.97. |
| Confirm | `accept run --tier full`, `accept run --tier scheduled` | all pass; the escape counts as resolved and the score cap lifts. |
| Deploy gate | `accept gate`, `accept gate --tier full` | fails on a change with no run, passes after the run; `--tier full` fails until a full run covers the tree. |
| Undo | `accept wire --undo` (in a copy) | `deploy.sh` and `deploy.yml` restored byte for byte (sha256 checked), installs removed. |

Between the escaping full run and the confirming one, `accept eval` scored 4.0 ("capped at 4.0: 1 unresolved escape(s) in window (weighted 8.7)") and listed the escape as "rule learned, not yet passed in a full run".

## `accept eval` (default report, verbatim)

```
accept eval: 13 runs (all runs: 9 changed, 3 full, 1 scheduled) 20261209T031254..20261209T031502
SCORE 8.6/10
  time         9.4 x0.25  saving 84.4% (conservative of available baselines); 10 at >= 90%
  cost         9.9 x0.20  test-run $ saving 88.9%; 10 at >= 90%
  quality      6.0 x0.30  10 -4 x 1 escape(s)
  reliability 10.0 x0.15  10 - 20 x 0.000 inconclusive - 2 x 0 flaky - 2 x 0 no-verdict
  hygiene      9.8 x0.10  10 - 3 x 0 evals in gate/smoke - min(4, 0) overruns - 2 x 0.08 share without budget_s - 0 draft
TIME (changed-tier runs: 9)
  baseline estimated from history (serial, every non-scheduled item; 13/13 items measured): 16s/run
  actual median 2s/run
  saved vs estimate: median 14s/run, total 121s (84.4%)
  sources (total): selection 99s, parallelism 14s, fail-fast 7s, other not run 0s, duration variance -0s
  not in the comparison: 3 full (34s, $2.91), 1 scheduled (5s, $0.00)
TOKENS/$ (a) test-run model spend, eval items
  usd measured: baseline $0.97/run, actual median $0.00/run, saved $7.76 (88.9%)
  tokens measured: actual 93.6k total; saved 972.6k
TOKENS (b) agent context: summary.md instead of logs (ESTIMATE, bytes/4)
  per run ~109 read vs ~128 (this run's logs) / ~1.5k (every item's log); saved in total ~169 / ~12.5k over 9 runs
QUALITY
  escapes 1 (orders_api: resolved, rule learned, passed in full 20261209T031442) | inconclusive 0.0% of 87 | no verdict: none | flaky: none
  last full 20261209T031442, 1 routine runs since, 0d before the latest run | acceptance files tracked 100% | evals in gate/smoke: none | budget overruns 0
ACTIONS
  1. (+0.0) set budget_s on 1 item(s) (`accept tune --apply` sets them from run history): vendor_limits
  2. (+0.0) agent_refund: $0.55 in routine runs. Narrow its paths to agent-facing code (gain assumes it then runs half as often)
```

Checked by hand from `.accept/history.jsonl`: baseline B = sum of the non-scheduled items' median seconds = 15.9 s; 9 routine runs with wall times 0.8, 2.5, 0.4, 2.8, 2.6, 0.9, 1.9, 8.4, 2.0 (22.3 s); saved 9 x 15.9 - 22.3 = 120.8 s (84.4%), median 13.9 s per run. Dollars: baseline $0.9703 per run, one routine run spent $0.97 (the tool-text change); saved 9 x 0.9703 - 0.97 = $7.76 (88.9%). All match the script. The weighted score is 8.6; quality keeps the 4-point deduction for the escape while it is in the window, but the cap no longer applies because the rule was learned and a later full run passed.

## Real Claude calls and their cost

All with the installed plugin, a throwaway `HOME` and `CLAUDE_CONFIG_DIR`, `claude -p` with `--output-format stream-json`.

| Check | What it showed | Turns | Cost |
|---|---|---|---|
| `agent_real` in the three full runs | `total_cost_usd` and `modelUsage` recorded from the real output (24,868 tokens in, 4 out) | 1 each | $0.001962, $0.000251, $0.000251 |
| C1 SessionStart, fresh copy, `say hi` (Haiku) | the hook added "1 acceptance test, no plan (accept.json)"; the reply said hi and named `/acceptance-optimizer:accept-setup` once without starting it | 1 | $0.00214 |
| C2 `/acceptance-optimizer:accept-setup`, fresh copy (Sonnet, `--max-turns 60 --max-budget-usd 1.20`) | scan, plan, split, full run (9.5 s), tune, wire, check 0 problems, one local commit of 8 files; no draft left, nothing pushed | 12 | $0.1515 (38.6 s) |
| C3 auto-register, same copy (Haiku): write `e2e/refund_e2e.sh` | the PostToolUse hook registered item `refund_e2e` (change tier, scripted, no path evidence) | 2 | $0.00265 |
| C4 evaluator agent on this history (Haiku) | the `acceptance-evaluator` agent ran `accept eval --json` and one `grep`; its score 8.6, 120.8 s (84.4%) and $7.76 (88.9%) match the script | 2 (main) | $0.00609 (subagent spend may not be included) |

In C2 the full-run reminder fired during setup's own measured full run; the Bash hook now stays quiet while `accept.json` is a draft. The setup made one wasted call to a lowercase `bash` tool name. C2 asked no questions because the prompt told it to decide; the skill's single batched question was not exercised.
