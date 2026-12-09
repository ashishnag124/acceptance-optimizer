---
name: acceptance
description: Fit acceptance testing to this project and run it cheaply. Use when asked to set up, speed up, audit or run acceptance, end-to-end or smoke tests, before or after a deploy, or when a test run is taking too long or costing too many tokens.
---

# Acceptance testing fitted to this project

The `accept` CLI (in this skill's plugin `bin/`, or `scripts/accept` in the repo) does the mechanical work without model tokens: it profiles the project, selects items from the diff, runs them in parallel and records time and cost. Your job is the judgment the script cannot do, once, and then to stay out of the way.

## Token rules (these matter more than anything else here)

- Read command output and `.accept/last/summary.md`. Do not open passing logs, transcripts or `.accept/profile.json` in full.
- Open a test file only when `scan` or `plan` flagged it for review.
- Never start a model session to check something a script can check.
- After setup, a routine run is one command and one summary. No exploration.

## Set up (once per project)

1. Run `accept scan`. It lists the acceptance files it found, which ones start a model, how many seconds of fixed waits each has, which source paths each appears to cover (from git history), product surfaces no test mentions, and whether the deploy script runs the unit tests.
2. Run `accept plan`. It drafts `accept.json` and prints review notes.
3. Resolve each review note, reading only the flagged file:
   - **Smoke tier.** Pick the two to four scripted items that prove the core path works end to end. Nothing that starts a model.
   - **Paths.** Where the draft has no paths, read the test and list the source globs it exercises. An unmapped scripted item runs on every change; an unmapped eval runs only in the full tier.
   - **Evals.** For each `kind: eval` item, narrow `paths` to code the model reads: tool names and descriptions, prompts, templates, guides. Make the command honour `$ACCEPT_MAX_TURNS` and `$ACCEPT_MAX_USD`, and print the model's JSON result so cost is recorded.
   - **Fixed waits.** For a long wait on a vendor's behaviour, write a fast item that asserts the configuration, and leave the real wait in the `scheduled` tier.
   - **Vendor rate limits.** Give items that hit the same limit a shared `lock`, and set `settings.locks.<name>.spacing_s`.
   - **One large script.** If the project has a single acceptance script with internal steps, split it into one item per step (`cmd` with a step argument) so steps can be selected and run in parallel.
4. Ask the user only what the project cannot tell you: the promotion branch, and anything about spend limits.
5. Run `accept run --tier full` once. This measures real durations and cost.
6. Run `accept audit`, apply the suggested `budget_s` values, act on its advice, and remove `"draft": true`.
7. Wire it in:
   - deploy script: `accept run --tier gate` before upload, `accept run --no-gate` after;
   - promotion: `accept run --tier full`;
   - scheduler: `accept run --tier scheduled`;
   - CI and pre-push: `accept check`;
   - paste `.accept/AGENTS.snippet.md` into `AGENTS.md` or `CLAUDE.md`.

## Adding coverage

`scan` lists product surfaces that no acceptance file mentions. Propose items only for those on the core path, scripted unless the thing under test is how a model uses the product. Every new item goes into `accept.json` with a tier, paths and a budget in the same change.

## Routine use

- After a change: `accept run`. Report the summary. On a failure, read that item's log tail from the summary, then the full log only if needed.
- After a fix: `accept run --rerun-failed`.
- `INCONCLUSIVE` means no verdict (usage limit, turn cap, timeout on an eval). It is not evidence about the product. Say so; do not retry in a loop.
- Monthly, or when runs feel slow: `accept audit`.

## Outcomes and exit codes

`accept run` exits 0 when every item passed, 1 on any failure, 3 when the only non-passes are inconclusive. An item reports "no verdict" by exiting 75.
