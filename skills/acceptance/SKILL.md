---
name: acceptance
description: Run this project's acceptance tests cheaply and keep their plan current. Use when asked to run, audit, evaluate or speed up acceptance, end-to-end or smoke tests, before or after a deploy, or when a test run takes too long or costs too many tokens. For first-time adoption use accept-setup.
---

# Acceptance testing fitted to this project

`accept` does the mechanical work with no model tokens: it profiles the project, selects items from the diff, runs them in parallel, records time and cost, and tunes its own plan from that history. It is on `PATH` with the Claude Code plugin; otherwise run `scripts/accept`. Your job is the judgement the script cannot do, and then to stay out of the way.

## Token rules (these matter more than anything else here)

- Read command output and `.accept/last/summary.md`. Do not open passing logs, transcripts or `.accept/profile.json` in full.
- Open a test file only when a command flagged it for review.
- Never start a model session to check something a script can check.
- A routine run is one command and one summary. No exploration.

## First time in a project

No `accept.json`, or it is still `"draft": true`: follow the `accept-setup` skill (`/acceptance-optimizer:accept-setup` in Claude Code). It scans, plans, asks the user one batched question, measures a full run, tunes budgets and, with one yes, wires `accept run` into the deploy path and CI (`accept wire`, reversible with `accept wire --undo`).

## Routine use

- After a change: `accept run`. Report the summary. On a failure, read that item's log tail in the summary; open the full log only if needed.
- After a fix: `accept run --rerun-failed`.
- Before a promotion: `accept run --tier full`. Failures it catches that selection skipped become path rules automatically (`accept learn` runs after every full run; run it by hand only if told to).
- `INCONCLUSIVE` means no verdict (usage limit, turn cap, eval timeout). It is not evidence about the product. Say so; do not retry in a loop.
- `accept status` prints one line when something needs attention (untracked tests, no recent full run, an unresolved escape) and nothing otherwise. A second line starting `accept eval:` is the evaluator notice (score dropped, an unresolved escape, or one change worth +1); it names one command. Mention it; do not run it unasked. A fresh clone with no local history is silent: that is expected, not a lapse.
- If the user does not want the deploy path wired, `accept wire --decline` records that in `accept.json` and stops the suggestion.

## Keeping the plan current (no hand-editing)

- **New acceptance tests** are registered when you create them (plugin hook), with tier and paths inferred. Without the hook, or for files created another way: `accept register <path>...`. `accept check` fails on anything left untracked.
- **Budgets and timings** come from run history: `accept tune` shows the changes, `accept tune --apply` writes them and flags flaky items. Do not edit `budget_s` by hand.
- **Deploy scripts** call `accept run` (wired by `accept wire`). A deploy step that runs no tests itself can be guarded with `accept gate` (exits 0 only if a passing run is recorded for the current commit; `--tier full` for promotion, `--max-age-min N` to require a recent one).
- Edit `accept.json` by hand only for judgement: which items are smoke, an eval's `paths`, a shared `lock`, splitting a large script into steps. Prefer a unit test when one can catch the bug; any new acceptance item needs a tier and paths in the same change.

## Evaluate

When `accept run` or `accept status` prints an `accept eval:` line, and otherwise monthly: delegate to the `acceptance-evaluator` subagent if it is available; otherwise run `accept eval` yourself (no model tokens). Report time saved against running everything, test-run tokens and agent-context tokens saved (separately), and the score out of 10 with its weakest part. Do not open run logs to explain the score; `accept eval --json` has the detail. `accept eval --min-score N` exits 1 when a final score is below N or there is no score; a provisional score fails only with `--strict`.

## Outcomes and exit codes

`accept run` exits 0 when every item passed, 1 on any failure, 3 when nothing failed but something gave no verdict or was not run (inconclusive, or evals stopped by a usage limit or `--max-usd`). An item reports "no verdict" by exiting 75. Without `--base`, the change is measured against the merge-base with the PR target or origin's default branch, else uncommitted files, else the last commit.
