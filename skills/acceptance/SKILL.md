---
name: acceptance
description: Fit acceptance testing to this project and run it cheaply. Use when asked to set up, speed up, audit, evaluate or run acceptance, end-to-end or smoke tests, before or after a deploy, or when a test run takes too long or costs too many tokens.
---

# Acceptance testing fitted to this project

`accept` does the mechanical work with no model tokens: it profiles the project, selects items from the diff, runs them in parallel and records time and cost. It is on `PATH` with the Claude Code plugin; otherwise run `scripts/accept`. Your job is the judgment the script cannot do, once, and then to stay out of the way.

## Token rules (these matter more than anything else here)

- Read command output and `.accept/last/summary.md`. Do not open passing logs, transcripts or `.accept/profile.json` in full.
- Open a test file only when `scan` or `plan` flagged it for review.
- Never start a model session to check something a script can check.
- After setup, a routine run is one command and one summary. No exploration.

## Set up (once per project)

1. `accept scan`: lists acceptance files, which start a model, fixed waits, the source paths each appears to cover, untested product surfaces, and whether deploy runs the unit tests.
2. `accept plan`: drafts `accept.json` and prints review notes.
3. Resolve each review note, reading only the flagged file:
   - **Smoke tier.** Two to four scripted items that prove the core path end to end. Nothing that starts a model.
   - **Paths.** Where the draft has none, list the source globs the test exercises. An unmapped scripted item runs on every change; an unmapped eval runs only in the full tier.
   - **Evals.** For each `kind: eval` item, narrow `paths` to code the model reads (tool text, prompts, templates). The command must honour `$ACCEPT_MAX_TURNS` and `$ACCEPT_MAX_USD` (for `claude -p`: `--max-turns "$ACCEPT_MAX_TURNS" --max-budget-usd "$ACCEPT_MAX_USD"`) and print the model's JSON result (`--output-format json`) so cost and tokens are recorded.
   - **Fixed waits.** For a long wait on a vendor, add a fast item that asserts the configuration and leave the real wait in the `scheduled` tier.
   - **Rate limits.** Items that share a vendor limit get a shared `lock`; set `settings.locks.<name>.spacing_s`.
   - **One large script.** Split it into one item per step (`cmd` with a step argument) so steps can be selected and run in parallel.
4. Ask the user only what the project cannot tell you: the promotion branch and spend limits.
5. `accept run --tier full` once, to measure real durations and cost.
6. `accept audit`: apply the suggested `budget_s` values, act on its advice, remove `"draft": true`.
7. Wire it in: deploy script `accept run --tier gate` before upload and `accept run --no-gate` after; promotion `accept run --tier full`; scheduler `accept run --tier scheduled`; CI and pre-push `accept check`; paste `.accept/AGENTS.snippet.md` into `AGENTS.md` or `CLAUDE.md`.
8. Evaluate (below) and give the user the three numbers.

## Adding coverage

Propose items only for uncovered surfaces on the core path, scripted unless the thing under test is how a model uses the product. Every new item goes into `accept.json` with a tier, paths and a budget in the same change. Prefer a unit test when one can catch the bug.

## Routine use

- After a change: `accept run`. Report the summary. On a failure, read that item's log tail in the summary; open the full log only if needed.
- After a fix: `accept run --rerun-failed`.
- `INCONCLUSIVE` means no verdict (usage limit, turn cap, eval timeout). It is not evidence about the product. Say so; do not retry in a loop.
- Monthly, or when runs feel slow: `accept audit`.

## Evaluate

After setup, then monthly: delegate to the `acceptance-evaluator` subagent if it is available; otherwise run `accept eval` yourself (no model tokens). Report time saved against running everything, test-run tokens and agent-context tokens saved (separately), and the score out of 10 with its weakest part. Do not open run logs to explain the score; `accept eval --json` has the detail. `accept eval --min-score N` exits 1 when a final score is below N or there is no score; a provisional score fails only with `--strict`.

## Outcomes and exit codes

`accept run` exits 0 when every item passed, 1 on any failure, 3 when nothing failed but something gave no verdict or was not run (inconclusive, or evals stopped by a usage limit or `--max-usd`). An item reports "no verdict" by exiting 75. Without `--base`, the change is measured against the merge-base with the PR target or origin's default branch, else uncommitted files, else the last commit.
