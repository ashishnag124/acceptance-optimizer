---
name: accept-setup
description: One-command adoption of acceptance-optimizer. Use when asked to set up, optimise or speed up acceptance, end-to-end or smoke tests, when tests take too long to deploy or cost too many tokens, or when a session-start note suggests /acceptance-optimizer:accept-setup.
---

# Set up acceptance-optimizer (one pass, one yes)

Goal: after this the user never thinks about their acceptance tests again. `accept` (on `PATH` with the plugin, else `scripts/accept`) does the mechanical work for free; you make only the judgement calls.

## Rules

- Never rewrite the deploy path, CI or hooks without the user's yes. There is exactly one consent moment: step 6.
- Never read full logs, transcripts or `.accept/profile.json`. Read command output, `.accept/last/summary.md` and the failed-item log tails it contains. Open a test file only when a review note names it.
- Pre-existing failures in the full run are not yours to fix. Record them in the summary and carry on.
- Never push. One commit at the end, only if the user agreed to the wiring.
- If `accept.json` already exists, skip steps 1–3 unless it is still `"draft": true`.

## Steps

1. `accept scan`. Note the acceptance file count, evals, and how deploy runs the tests today.
2. `accept plan`. It prints `review` notes per item.
3. Resolve review notes yourself where the evidence is clear (read only the flagged file):
   - paths: the source globs the test exercises (an import, a URL route, a tool name that maps to one directory);
   - smoke: 2–4 scripted items on the core path; nothing that starts a model;
   - evals: narrow `paths` to agent-facing code; the command must pass `$ACCEPT_MAX_TURNS`/`$ACCEPT_MAX_USD` and print the JSON result;
   - long vendor waits: leave in `scheduled`; one large script: split into step items.
   Edit `accept.json` directly and delete each `review` note you resolved (`accept tune --apply` keeps the draft flag while any remain).
   Collect what is a true judgement call (promotion branch, spend limits, which surface is "core", an ambiguous mapping) into ONE question with options and a default for each. Use AskUserQuestion if available. Ask nothing you can decide from the repo.
4. Measured full run. First estimate it: `accept run --tier full --dry-run` lists items; time ≈ the profile's measured or budgeted seconds, cost ≤ evals × `max_usd`. If evals are listed, tell the user the estimate in one line before starting. Then `accept run --tier full` and read `.accept/last/summary.md`. Exit 1 on items that also fail on the main branch, or are clearly environmental (missing secret, vendor down): record them, do not fix the product. Exit 3: say what gave no verdict.
5. `accept tune --apply` — budgets from the measured run, draft flag cleared when nothing needs review. No hand-editing of budgets.
6. `accept wire` (dry run). Show the user the diff and the summary lines (`edit`, `install`, `review`) as they are. Ask once: "Wire this in? (`accept wire --undo` reverts it)". On yes: `accept wire --apply`. On no: skip to 8 and make no commit. Mention any `review` lines as things for them to change by hand; do not edit those yourself.
7. `accept check` must pass (fix `accept.json`, not the check).
8. If the user said yes: one commit with `accept.json`, `AGENTS.md`/`CLAUDE.md` if you pasted `.accept/AGENTS.snippet.md` into it, and the files `accept wire` edited or installed (not `.accept/`, not `.git/hooks`). Message: `Adopt acceptance-optimizer: accept run in deploy path and CI`, then one line per wired file.
9. Report in at most five lines:
   - before: per-deploy time and cost of the old suite (the full run's wall time and `$`);
   - after: expected routine run (`accept run --dry-run` on a typical change: gate + smoke + selected; their budgets) and evals kept off routine deploys;
   - what was wired (files) and what remains for review by hand;
   - pre-existing failures recorded, if any;
   - undo: `accept wire --undo` (uncommitted) or `git revert <commit>`.

## After setup

Routine work follows the `acceptance` skill: `accept run` after a change, `accept run --tier full` before a promotion. New tests are registered automatically; `accept learn` runs after full runs; `accept tune --apply` keeps budgets current.
