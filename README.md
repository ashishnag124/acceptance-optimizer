# acceptkit

Acceptance testing fitted to your project, not a template you fill in.

`accept` reads the project, works out what its acceptance tests cover and cost, and from then on runs only what a change needs. The script does the mechanical work and spends no model tokens. A coding agent is used once, at setup, for the judgment calls the script flags.

## What it takes from your project

| Input | Where it comes from | Used for |
|---|---|---|
| Acceptance files | Test and script names, plus content (browser, deployed URL, `curl`) | The item list |
| Which items start a model | `claude -p`, Anthropic/OpenAI SDK imports and similar | Marking evals, keeping them off routine deploys |
| Fixed waits | `sleep`, `time.sleep`, `waitForTimeout` and similar, summed per file | Moving vendor waits to a scheduled tier |
| What each item covers | Git history: source directories that changed in the same commits, plus name matches | The path map used for selection |
| Product surfaces | MCP tool names and HTTP routes in source, checked against the acceptance files | Coverage gaps worth a new item |
| Deploy and CI scripts | Whether they run the unit tests | Putting the free tier in front of the upload |
| Real durations and cost | Every `accept run`, recorded per item | Budgets, audit, CI check |

## Commands

```
accept scan      profile the project (writes .accept/profile.json)
accept plan      draft accept.json from the profile, with review notes
accept select    show which items the current change needs, and why
accept run       gate, then smoke, then the selected items in parallel
accept audit     time and cost per item, and what to demote, fix or delete
accept check     for CI: fails on untracked acceptance tests and blown budgets
```

`accept run` options: `--tier gate|smoke|changed|full|scheduled` (default `changed`), `--base <ref>`, `--items a,b`, `--rerun-failed`, `--no-gate`, `--dry-run`.

## How a run stays fast and cheap

- **Selection.** A change runs the gate, the smoke tier and the items whose paths match. A change to a file no item claims runs every scripted item, so the map fails safe. Evals run only on an explicit match or in the full tier.
- **Fail fast.** Gate items run first, cheapest tier before any deployed test. Nothing that starts a model runs if the gate or smoke fails.
- **Parallel lanes.** Scripted items and evals run in separate pools (`lanes`, `eval_lanes`). Items that share a vendor rate limit take a named `lock` with spacing.
- **Three outcomes.** Pass, fail and inconclusive. A usage limit, a turn cap or an eval timeout is no verdict, and the first usage-limit hit stops the remaining evals.
- **Small output.** The summary is one line per item plus the last 20 log lines of anything that failed. The agent reads that and nothing else.
- **Caps.** Eval items get `ACCEPT_MAX_TURNS` and `ACCEPT_MAX_USD` in their environment; cost is read from `total_cost_usd` in their output.

## How quality is kept

- The full tier runs everything before a promotion; the scheduled tier keeps slow vendor checks alive.
- `accept check` fails a change that adds an acceptance test without a tier and paths, puts an eval in the gate or smoke tier, or pushes an item or a tier over budget.
- `accept audit` flags items that have never passed, never failed, overlap, or sit over budget.

## Install

Requires Python 3.9+ and git. No other dependencies.

- Any tool: copy `bin/accept` into the repo (for example `scripts/accept`) and run it.
- Claude Code: add this repo as a plugin marketplace entry and install the plugin; the `acceptance` skill drives setup.
- Other agents: copy `skills/acceptance/` to where your tool reads skills, and paste `.accept/AGENTS.snippet.md` into `AGENTS.md` after `accept plan`.

## Status

Version 0.1. Exercised on a small demo repository only. Detection is by pattern matching, so `scan` will miss unusual layouts; the review step exists for that. The path map has no measured miss rate: the full tier before promotion is the backstop, and any failure it catches that selection skipped should become a new path rule.
