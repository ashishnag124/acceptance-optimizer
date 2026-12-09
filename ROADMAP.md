# acceptance-optimizer roadmap

Goal: someone installs the plugin and stops thinking about how their acceptance
tests are organised. The process is ours; the tokens are theirs; scripts do the
mechanical work so the model is used only for judgement calls.

## Done (v0.2)

- [x] `accept scan / plan / select / run / audit / check` — project-fitted tiers and diff-based selection
- [x] `accept eval` and the `acceptance-evaluator` agent — time saved, tokens and dollars saved, score out of 10
- [x] Plugin packaging: skill, agent, two PreToolUse hooks, installer, pre-push hook, CI workflow, AGENTS.md fragment
- [x] Integration pass and end-to-end run on a simulated demo project (`docs/demo-walkthrough.md`)
- [x] Renamed from acceptkit to acceptance-optimizer

## v0.3 — installed means in use

Ticked items were run end to end on the simulated demo project (`docs/demo-walkthrough.md`), by script and, where
marked, in a live Claude Code session. None has been run on a real project yet.

- [x] **Notice on its own (zero tokens).** A SessionStart hook runs `accept status` and injects one line only when
  there is something to say (no plan; draft; untracked tests, no recent full run or an unresolved escape; plan in use
  but nothing in the deploy path calls `accept run`); otherwise silent. Verified live: the note reached the model,
  which mentioned it once and did not start setup.
- [x] **One-command adoption: `/accept-setup`.** Scan, plan, resolve review notes, measured full run, `accept tune
  --apply`, `accept wire` with one consent moment, one commit, never a push. Verified live once (Sonnet, non-interactive,
  approval given in the prompt): 12 turns, $0.15. The single batched question was not exercised (the prompt told it to
  decide).
- [x] **Rewiring (`accept wire`).** Deploy scripts, package.json scripts, Makefile targets, CI workflows; dry-run diff,
  `--apply`, `--undo` byte for byte; adds `.accept/` to `.gitignore`.
- **Self-tuning, no hand-editing of the plan.**
  - [x] New acceptance tests are registered automatically (PostToolUse hook, `accept register`). Verified live.
  - [x] When a full run catches what selection skipped, the path rule is added automatically (`accept learn`), and
    `accept eval` treats the escape as resolved once a later full run passes.
  - [x] Timings and budgets are re-derived from run history (`accept tune`).
  - [ ] The evaluator's result is surfaced only when the score drops or a saving is available. Not built: `accept
    eval` and the evaluator agent run only when asked.
- [x] **Bypass detection.** `accept gate` for deploy scripts: refuses without a passing run record for the checked-out
  tree.
- [ ] **Distribution.** Built and tested locally (site, one-line installer into a throwaway home, plugin registration,
  archives with checksums); not yet published to the site or GitHub, so the public install paths are unverified.

## Later

- Run on a real project (Launchpad) and publish measured numbers
- Escape cap that decays over time instead of only via `--since`
- Publish to GitHub (`claude plugin marketplace add ashishnag124/acceptance-optimizer`) and the site; verify both install paths from the published copies
- Live-session verification of strict mode (`ACCEPT_OPTIMIZER_STRICT=1`); SessionStart, PostToolUse register and the Bash reminder were verified live in v0.3
- A way to say "not wiring this project" that silences the daily `accept wire` suggestion

## Rules that do not change

- Scripts select, run and score; the model is used at setup, for judgement calls, and to read a short failure summary.
- Nothing rewrites a project's deploy path without the user saying yes once.
- Unmapped changes fail safe: they run every scripted item.
