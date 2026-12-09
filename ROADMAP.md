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
  - [x] The evaluator's result is surfaced only when it matters (v0.3.1): after each `accept run` the headline goes
    to `.accept/eval-last.json`, and one `accept eval:` line appears (run, `accept status`, SessionStart) only for an
    unresolved escape, a final-score drop of 1.0 or more, or a top action worth +1.0. Verified by tests and by script
    on the demo; adds ~20–30 ms there, ~65 ms at 300 runs. Not yet seen in a live session (no notice condition arose
    in the live runs).
- [x] **Bypass detection.** `accept gate` for deploy scripts: refuses without a passing run record for the checked-out
  tree.
- [x] **Distribution.** Published on GitHub (`ashishnag124/acceptance-optimizer`) and at
  https://acceptance-optimizer.launchpa.dev. Verified from the published copies into a throwaway home: GitHub
  marketplace install, hosted marketplace install, and the one-line installer. Not verified on macOS.

## v0.3.1 — fewer false alarms, a real ask

Verified on fresh copies of the simulated demo with `claude -p` (Sonnet for setup, Haiku for strict mode),
`--plugin-dir`, a throwaway `CLAUDE_CONFIG_DIR`; the ask-then-answer path driven with `claude -p --resume <session_id>`.

- [x] **Saying no to wiring.** `accept wire --decline` records `settings.wire: "declined"` in `accept.json` (and ignores
  `.accept/`); `accept status --json` reports `wire_declined`, and the SessionStart hook stops suggesting `accept
  wire`. `--undecline` reverses it. Verified live: setup answered "no" ran it, committed `accept.json` and `.gitignore`
  only, and left `deploy.sh` and CI untouched.
- [x] **Fresh clones.** An adopted project (non-draft plan, wired or declined) with no local history is `ok` and silent;
  staleness starts once the clone has history. `accept gate` and `accept eval` say "no run history in this checkout" in
  one line. Verified by cloning both demo end states.
- [x] **Setup asks one batched question and waits.** Live: the first run of the old skill asked nothing (it chose the
  smoke items and eval caps itself) and paraphrased the wiring diff; the skill now has two explicit stops. After the
  fix, two fresh runs each asked one numbered batch (smoke, eval spend and full-run cap with an estimate, promotion
  branch), ended the turn, and at the wiring stop pasted the `accept wire` output verbatim. Yes path: 7 + 3 + 3 turns,
  $0.41; non-draft plan, full run recorded, `wire.json`, one local commit, nothing pushed. No path: 5 + 3 + 3 turns,
  $0.37.
- [x] **Strict mode, live.** With `ACCEPT_OPTIMIZER_STRICT=1` (Haiku) the Write of a new `e2e/*.sh` was denied, the model
  added the item to `accept.json` and repeated the Write once; no loop, `accept check` clean (9 turns, under $0.01).
  The deny reason now says the file was not created and gives the item to add.

## Later

- Run on a real project (Launchpad) and publish measured numbers
- Escape cap that decays over time instead of only via `--since`
- Verify the installer on macOS
- See an evaluator notice reach the model in a live session (built and tested by script only)
- The setup's batched question through the AskUserQuestion tool in an interactive session (headless runs ask in the
  reply text instead)

## Rules that do not change

- Scripts select, run and score; the model is used at setup, for judgement calls, and to read a short failure summary.
- Nothing rewrites a project's deploy path without the user saying yes once.
- Unmapped changes fail safe: they run every scripted item.
