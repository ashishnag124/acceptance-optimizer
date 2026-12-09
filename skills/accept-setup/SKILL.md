---
name: accept-setup
description: One-command adoption of acceptance-optimizer. Use when asked to set up, optimise or speed up acceptance, end-to-end or smoke tests, when tests take too long to deploy or cost too many tokens, or when a session-start note suggests /acceptance-optimizer:accept-setup.
---

# Set up acceptance-optimizer (one question, one yes)

Goal: after this the user never thinks about their acceptance tests again. `accept` (on `PATH` with the plugin, else `scripts/accept`) does the mechanical work for free; you make only the judgement calls.

The whole setup has exactly two stops, and you end your turn at each one and wait for the user's reply:

- **Stop A (step 3): one batched question.** The judgement calls, all in one message.
- **Stop B (step 6): the wiring consent.** The `accept wire` diff, then "Wire this in?".

Skip a stop only when the user's request already answered it (for example "use your defaults" or "yes, wire it"). Never answer a stop yourself, and never ask anything between or after the two stops.

## Rules

- Never rewrite the deploy path, CI or hooks without the user's yes at stop B.
- Never read full logs, transcripts, `.accept/profile.json` or the plugin's own source. Read command output, `.accept/last/summary.md` and the failed-item log tails it contains. Open a test file only when a review note names it.
- Pre-existing failures in the full run are not yours to fix. Record them in the summary and carry on.
- Never push. One local commit at the end (step 8).
- If `accept.json` already exists, skip steps 1–3 unless it is still `"draft": true`.

## Steps

1. `accept scan`. Note the acceptance file count, evals, and how deploy runs the tests today.
2. `accept plan`. It prints `review` notes per item.
3. Resolve review notes yourself where the evidence is clear (read only the flagged file), editing `accept.json` directly:
   - paths: the source globs the test exercises (an import, a URL route, a tool name that maps to one directory);
   - evals: keep them in the `change` tier (the full run before promotion includes them; `scheduled` would mean they never run there) and narrow `paths` to agent-facing code; the command must pass `$ACCEPT_MAX_TURNS`/`$ACCEPT_MAX_USD` and print the JSON result;
   - long vendor waits: leave in `scheduled`; one large script: split into step items.
   Delete each `review` note you resolved (`accept tune --apply` keeps the draft flag while any remain).

   **Stop A.** Then estimate the measured full run (`accept run --tier full --dry-run` lists the items; time ≈ the measured or budgeted seconds, cost ≤ evals × `max_usd`) and send ONE message with numbered questions, each with 2–3 options and your proposed default marked. Always include, because they are the user's call and not the repository's:
   - smoke: which 2–4 scripted items prove the core path (nothing that starts a model); propose yours;
   - spend: `max_usd` per eval and a cap for the measured full run, with your estimate of that run's time and cost;
   - anything else you could not decide from the repo: promotion branch, an ambiguous mapping.
   Use AskUserQuestion if it is available; if it is not, or it is denied, write the questions as your reply. Then end your turn. Do not run the full run, pick the defaults or continue until the user answers. Apply the answers to `accept.json` and continue without a second round of questions.
4. Measured full run: `accept run --tier full` (with `--max-usd` if the user set a cap), then read `.accept/last/summary.md`. Exit 1 on items that also fail on the main branch, or are clearly environmental (missing secret, vendor down): record them, do not fix the product. Exit 3: say what gave no verdict.
5. `accept tune --apply`: budgets from the measured run, draft flag cleared when nothing needs review. No hand-editing of budgets.
6. **Stop B.** `accept wire` (dry run). Paste its output into your reply unchanged, in a code block: the diff and the `edit`, `install`, `review` and `note` lines. Do not paraphrase it. Then ask once: "Wire this in? (`accept wire --undo` reverts it)" and end your turn.
   - On yes: `accept wire --apply`.
   - On no: `accept wire --decline`. It records `settings.wire: "declined"` in `accept.json`, so the daily suggestion stops for everyone (`accept wire --undecline` reverses it), and adds `.accept/` to `.gitignore` if needed. Touch nothing in the deploy path.
   Mention any `review` lines as things for the user to change by hand; do not edit those yourself.
7. `accept check` must pass (fix `accept.json`, not the check).
8. One commit, staging only these files by name (never `git add -A`): `accept.json`, `AGENTS.md`/`CLAUDE.md` if you pasted `.accept/AGENTS.snippet.md` into it, on yes the files `accept wire` edited or installed (not `.accept/`, not `.git/hooks`), on no `.gitignore` if `--decline` edited it. Message on yes: `Adopt acceptance-optimizer: accept run in deploy path and CI`, then one line per wired file; on no: `Adopt acceptance-optimizer (deploy path not wired)`.
9. Report in at most five lines:
   - before: per-deploy time and cost of the old suite (the full run's wall time and `$`);
   - after: expected routine run (`accept run --dry-run` on a typical change: gate + smoke + selected; their budgets) and evals kept off routine deploys;
   - what was wired (files) and what remains for review by hand, or that wiring was declined;
   - pre-existing failures recorded, if any;
   - undo: `accept wire --undo` (uncommitted) or `git revert <commit>`.

## After setup

Routine work follows the `acceptance` skill: `accept run` after a change, `accept run --tier full` before a promotion. New tests are registered automatically; `accept learn` runs after full runs; `accept tune --apply` keeps budgets current.
