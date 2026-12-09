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

1. **Notice on its own (zero tokens).** A SessionStart hook runs a script check and
   injects one line only when there is something to say: acceptance tests but no
   plan; a stale plan (untracked tests, no recent full run, an unresolved escape);
   otherwise silent.
2. **One-command adoption: `/accept-setup`.** Scan, draft the plan, resolve clear
   review notes itself and ask only real judgement calls, measured full run,
   rewire the deploy script and CI to call `accept run`, install the pre-push hook,
   show before/after, one revertible commit. One consent moment, at the rewiring.
3. **Rewiring (`accept wire`).** Find where the old suite is invoked (deploy
   scripts, package.json scripts, Makefile, CI workflows), show the exact diff,
   apply it only on confirmation, and be reversible (`accept wire --undo`).
4. **Self-tuning, no hand-editing of the plan.**
   - New acceptance tests are registered automatically (tier and paths inferred) instead of blocked.
   - When a full run catches what selection skipped, the path rule is added automatically.
   - Timings and budgets are re-derived from run history (`accept tune`), replacing manual audit edits.
   - The evaluator's result is surfaced only when the score drops or a saving is available.
5. **Bypass detection.** `accept gate` for deploy scripts: refuse to proceed without
   a recent passing run record for the current commit.
6. **Distribution.** A public page with a one-line install that works without
   GitHub, a downloadable archive, and a quick start.

## Later

- Run on a real project (Launchpad) and publish measured numbers
- Escape cap that decays over time instead of only via `--since`
- Publish to GitHub and a Claude Code plugin marketplace
- Live-session verification of every hook

## Rules that do not change

- Scripts select, run and score; the model is used at setup, for judgement calls, and to read a short failure summary.
- Nothing rewrites a project's deploy path without the user saying yes once.
- Unmapped changes fail safe: they run every scripted item.
