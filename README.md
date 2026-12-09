# acceptance-optimizer

Acceptance testing fitted to your project, not a template you fill in.

Projects built with LLM coding agents tend to grow slow, expensive acceptance suites: browser tests, scripts against a deployed URL, and evals that start a model session. Agents then run all of it after every change, or read every log, and the time and token bill grows with the suite.

`accept` reads the project, works out what its acceptance tests cover and cost, and from then on runs only what a change needs. The script does the mechanical work and spends no model tokens. A coding agent is used once, at setup, for the judgement calls the script flags. After that the plan keeps itself current: new acceptance tests are registered, failures that selection let through become path rules, and budgets follow the run history. `accept eval` reports what that saved and whether quality held.

Website: <https://acceptance-optimizer.launchpa.dev>

## Status

Version 0.3.1. The method was first built by hand on a production project whose full acceptance run took about 47 minutes and about $6.50 of Claude usage after every deploy; with tiers and change-based selection, a routine deploy took about 3 minutes and no Claude tokens, and the full regression run moved to before promotion. This tool packages that process. Detection is by pattern matching, so setup's review step covers unusual layouts. Selection fails safe: a changed file no item claims runs everything, the full tier before promotion is the backstop, and a failure it catches that selection skipped is turned into a new path rule automatically.

## Install

Requires Python 3.9+ and git. No other dependencies.

### Claude Code (from GitHub)

```
claude plugin marketplace add ashishnag124/acceptance-optimizer
claude plugin install acceptance-optimizer@acceptance-optimizer
```

Inside a session the same commands are `/plugin marketplace add ashishnag124/acceptance-optimizer` and `/plugin install acceptance-optimizer@acceptance-optimizer`. The repository is <https://github.com/ashishnag124/acceptance-optimizer>; the plugin sits at its root (`.claude-plugin/marketplace.json` lists it with `"source": "./"`). To try it from a clone without installing: `claude --plugin-dir /path/to/acceptance-optimizer`.

Without GitHub, the same plugin is served from the project site as a checksum-pinned archive: `claude plugin marketplace add https://acceptance-optimizer.launchpa.dev/marketplace.json`, then the same install command.

Then open Claude Code in a project and run `/acceptance-optimizer:accept-setup`, or just start a session: if the project has acceptance tests and no plan, the plugin says so once.

### One-line installer (CLI and plugin, no git needed)

```
curl -fsSL https://acceptance-optimizer.launchpa.dev/install.sh | bash
```

This machine-wide installer (`scripts/bootstrap.sh` in this repository, served as the site's `install.sh`) downloads `acceptance-optimizer.tgz`, checks its SHA-256, unpacks it to `~/.acceptance-optimizer/<version>` with a `current` link, links `accept`, `accept-eval` and `accept-wire` into `~/.local/bin`, and, if `claude` is on `PATH`, registers the plugin from that folder as a local marketplace. Options after `bash -s --`: `--no-claude`, `--dir DIR`, `--bin-dir DIR`, `--uninstall`, `--version`. Running it again upgrades in place.

### Into one repository (any tool, no plugin)

The per-project installer is `install.sh` at the root of this repository (and `~/.acceptance-optimizer/current/install.sh` after the one-line installer):

```
sh install.sh /path/to/your/repo                 # copies accept, accept-eval and accept-wire to scripts/
sh install.sh --all --skill .agents/skills /path/to/your/repo
cd /path/to/your/repo && scripts/accept scan && scripts/accept plan
```

Options: `--bin-dir DIR` (default `scripts`), `--hook` (git pre-push hook), `--workflow` (`.github/workflows/accept.yml`), `--skill DIR` (copies the `acceptance` and `accept-setup` skills to `DIR/`), `--agents-md` (appends the generic rules to `AGENTS.md` once), `--all` (hook, workflow and AGENTS.md), `--force`. It never overwrites a file that differs without `--force`, running it twice changes nothing, and it prints one line per file. It exits 1 if it skipped something because a different file was already there.

### What the plugin provides

- `accept`, `accept-eval` and `accept-wire` on the Bash tool's `PATH` (from `bin/`).
- The `accept-setup` skill (`/acceptance-optimizer:accept-setup`): one-pass adoption with one consent moment.
- The `acceptance` skill (`/acceptance-optimizer:acceptance`): routine runs after setup.
- The `acceptance-evaluator` subagent, which runs the evaluation and returns a short report so the main conversation does not spend context on it.
- Hooks, described under [Hooks](#hooks).

claude.ai and Cowork do not install plugins that have a top-level `bin/` directory, so the plugin is for Claude Code only. `claude plugin validate .` passes with warnings (the `bin/` folder, no icon); `--strict` fails on them.

## Setup: what `/acceptance-optimizer:accept-setup` does

1. `accept scan` and `accept plan`: profile the project and draft `accept.json` with review notes.
2. Resolves the review notes it can decide from the repository; asks you one batched question about the rest (which surface is core, spend limits, ambiguous mappings).
3. `accept run --tier full`: one measured run of everything. Pre-existing failures are recorded, not fixed.
4. `accept tune --apply`: budgets from the measured run; clears the draft flag when nothing needs review.
5. `accept wire`: shows the diff that makes the deploy script and CI call `accept run` instead of the whole suite, plus what it would install (the CLI copy under `scripts/`, the pre-push hook, a CI workflow, `.accept/` in `.gitignore`). It asks once; only on yes does it run `accept wire --apply`. On no it runs `accept wire --decline`, which records the choice in `accept.json` and leaves the deploy path alone.
6. `accept check`, then one local commit (never a push). Undo: `accept wire --undo` before committing, `git revert` after.

Setup stops twice and waits for you: once for the batched question in step 2 (it always asks which items are smoke and what evals may spend, with its proposed defaults and an estimate of the measured run), and once at the wiring diff in step 5. If your request already answers either ("use your defaults", "yes, wire it"), it does not stop there.

## What it reads, and what it writes

| Input | Where it comes from | Used for |
|---|---|---|
| Acceptance files | Test and script names, plus content in code (browser, deployed URL, `curl` run as a process). Any shell script under an `e2e/`, `acceptance/` or `smoke/` directory counts, except helpers (`lib.sh`, `common.sh`, `_*.sh` and similar). In Python and JS/TS test files only markers in code count, not in strings or comments, so unit tests that write such snippets into fixtures are not taken for acceptance tests | The item list |
| Which items start a model | `claude -p`, Anthropic/OpenAI SDK imports and similar | Marking evals, keeping them off routine deploys |
| Fixed waits | `sleep`, `time.sleep`, `waitForTimeout` and similar, summed per file | Moving vendor waits to a scheduled tier |
| What each item covers | Git history: source directories that changed in the same commits; for registered files, their imports | The path map used for selection |
| Product surfaces | MCP tool names and HTTP routes in source, checked against the acceptance files | Coverage gaps worth a new item |
| Deploy and CI scripts | Whether they run the unit tests or the old suite | Setup findings, `accept wire` |
| Measured durations before the first run | JUnit XML and Playwright, Vitest or Jest JSON reports already in the repo (up to three directories deep) | Draft `budget_s` (1.5x the measured time) |
| Real durations and cost | Every `accept run`, recorded per item | Budgets, audit, CI check, evaluation |

**Commit** `accept.json` (the plan) and whatever `accept wire` edited or installed. **Do not commit** `.accept/`: profile, run logs, `history.jsonl`, `last/`, `wire.json` and its backups, `eval-last.json` and the hooks' once-a-day stamps are local state. `accept wire --apply` and `accept wire --decline` add `.accept/` to `.gitignore` when git does not already ignore it (and `--undo` takes it out again).

**What a fresh clone shares.** Through git, every clone and CI checkout gets the plan (`accept.json`, including `settings.wire` and `settings.eval_notice`), the wired deploy scripts and CI files, and the `scripts/` copy of the CLI. It does not get run history, so it has no budgets measured locally, no escapes, no evaluator headline and nothing for `accept gate` to vouch for until it runs something. `accept status` treats that as normal for an adopted project (non-draft `accept.json` that is wired or has wiring declined): state `ok`, silent, `local_history: false`. The "no full run" and "too long since a full run" checks start once the clone has local history, and apply straight away to a project that is neither wired nor declined. `accept gate` and `accept eval` say in one line that there is no local history and which command to run. Keep `history.jsonl` between CI runs only if you want budget checks, `accept gate` or `accept eval` there.

## Commands

```
accept scan      profile the project (writes .accept/profile.json)
accept plan      draft accept.json from the profile, with review notes
accept select    show which items the current change needs, and why
accept run       gate, then smoke, then the selected items in parallel
accept status    one line when something needs attention, nothing otherwise (never runs tests)
accept register  add items for new acceptance test files (cmd, tier, kind and paths inferred)
accept learn     add path rules from failures a full run caught after selection skipped them
accept tune      re-derive budgets from run history (--apply writes them); flag flaky items
accept gate      for deploy scripts: exit 0 only if this tree has a recent passing run
accept wire      make the deploy path and CI call accept run (dry run first; --apply, --undo)
accept audit     time and cost per item, and what to demote, fix or delete
accept check     for CI: fails on untracked acceptance tests and blown budgets
accept eval      what acceptance-optimizer saved, and whether quality held, with a score out of 10
```

`accept run` options: `--tier gate|smoke|changed|full|scheduled` (default `changed`), `--base <ref>`, `--items a,b`, `--rerun-failed` (items that did not pass last time), `--no-gate`, `--dry-run`, `--max-usd X` (launch no further evals once this run has recorded $X), `--tail N` (log lines shown per failed item, default 20). `accept select` takes `--base` and `--json`; `accept plan` takes `--force`.

`accept status` takes `--json` (fields `state`: none, unplanned, draft, stale or ok; `summary`, what is wrong; `fix`, the command; `message`, the two joined; `untracked`, `open_escapes`, `runs_since_full`, `days_since_full`, `wired`, `wire_declined`, `local_history`, `eval_notice`). It always exits 0. `wired` is true when `.accept/wire.json` exists or a deploy script, CI file, `package.json` or `Makefile` calls `accept run` or `accept gate`, so a fresh clone that ignores `.accept/` still reads as wired. `wire_declined` is true when `accept.json` has `settings.wire: "declined"` (`accept wire --decline`); the SessionStart hook then never suggests `accept wire`. `local_history` is false when this checkout has no run history. `eval_notice` is `null` or `{reason, summary, fix, ...}` (see [The evaluator notice](#the-evaluator-notice)); plain `accept status` prints it as a second line.

`accept register PATH...` takes `--json`. It skips files that are not acceptance tests or already have an item, and leaves a `review` note on each new item.

`accept learn` takes `--dry-run`. After every full run `accept run` does the same on its own (set `settings.auto_learn` to `false` in `accept.json` to turn that off): for each escape, the changed files of the routine runs that skipped the item become globs on its `paths`, and the run record lists them under `learned`.

`accept tune` takes `--apply`. Item budgets become 1.5x the median of the last 10 passing runs; `budgets.routine_s`, `full_s` and `full_usd` 1.5x the median of recent runs. It also lists flaky items, items that never pass and items with review notes, and clears `"draft": true` on apply when nothing needs review.

`accept gate` takes `--tier gate|smoke|changed|full` (default `changed`; a run of that tier or a broader one counts) and `--max-age-min N`. It compares the tree hash of what is checked out now (HEAD plus uncommitted and untracked changes, ignoring `.accept/`) with the `git_tree` recorded by passing runs, so it must run in the checkout that was tested; a CI job on a fresh checkout has no such run. A `--no-gate` run counts only alongside a passing gate run of the same tree.

`accept wire` options: `--apply`, `--undo`, `--decline` (record "not wiring this project" as `settings.wire: "declined"` in `accept.json`, so it holds for teammates and fresh clones once committed; also adds `.accept/` to `.gitignore` if needed; changes nothing else), `--undecline` (remove that record), `--json`, `--root DIR`, `--force` (edit files with uncommitted changes; undo over later changes), `--gate` (also put `accept gate` before deploy steps that run no acceptance tests), `--accept CMD` (how scripts call the CLI; default the copy in the repository, installed to `scripts/` with `accept-eval` and `accept-wire` if missing). It looks at deploy, release, publish and promote shell scripts, `package.json` scripts and `Makefile` targets with those names, GitHub workflow `run:` steps and other CI files. Only clear matches are edited; the rest is listed for review by hand. `--apply` keeps the originals and a record in `.accept/wire.json`; `--undo` restores them byte for byte and refuses files changed since (unless `--force`). The pre-push hook and CI workflow come from `templates/` next to `accept-wire`; an in-repository copy under `scripts/` has none and says so.

**What counts as the change.** With `--base REF`: files changed on HEAD since its merge-base with REF, plus uncommitted and untracked files. Without `--base`: the same against the pull request target on GitHub Actions (`GITHUB_BASE_REF`), else `origin/HEAD`, `origin/main` or `origin/master`. If there is no such ref, or HEAD is on it, only uncommitted and untracked files count; if there are none, the last commit does. If even that fails, every scripted change-tier item runs. Untracked caches (`__pycache__`, `node_modules`) never count.

**Run records.** Each run appends one line to `.accept/history.jsonl` and writes `.accept/runs/<ts>/` (`summary.md`, `result.json`, one log per item). Besides tier, wall time, cost, tokens and per-item results, a record holds `changed_paths` (the files the change consisted of, up to 300, used by `accept learn`), `git_tree` (the tree hash `accept gate` compares), `no_gate` (true for `--no-gate` runs) and, after a full run that learned a rule, `learned` (`[{id, paths}]`).

**Exit codes.** `accept run`: 0 every item passed; 1 any item failed; 3 no failure, but something gave no verdict or was not run (inconclusive, evals stopped by a usage limit or by `--max-usd`); 2 usage error; 130 interrupted. An item reports "no verdict" by exiting 75. `accept check` and `accept gate`: 0 or 1. `accept status`: always 0.

`accept eval` with no run history prints one line saying so (exit 0; exit 1 with `--min-score`). `accept eval` (which runs `accept-eval` from the same directory) reads `accept.json` and the recorded runs and spends no model tokens. It reports time saved against a baseline of running every item on every change, test-run spend (tokens or dollars that eval items recorded) and agent-context tokens (what the agent avoids reading because it gets the summary instead of the logs; an estimate from bytes) as separate buckets, quality signals, and a score out of 10 from a weighted rubric. An escape (a failure a full run caught after selection skipped the item) caps the score at 4 until its path rule is learned and a later full run passes the item; the escape still counts against the quality sub-score. Options: `--json` for the full result, `--since N|DATE` to limit the window, `--md FILE` to also write a markdown report, `--min-score N` to exit 1 when a final score is below N or there is no score at all. A provisional score (some sub-score has too little data) below N prints a note and exits 0, so a new project does not fail its build; add `--strict` to fail on it too. `--root DIR` evaluates another project (default: the git top level of the current directory). The baseline method, the token buckets and the rubric are defined in [docs/evaluation.md](docs/evaluation.md).

### The evaluator notice

After each `accept run`, the evaluator's headline (score, whether it is provisional, the top action and its gain, unresolved escapes) is computed in-process from `bin/accept-eval` and stored in `.accept/eval-last.json`, with the previous headline kept beside it. It spends no model tokens; measured on the development machine, it took 21–28 ms on the demo project after setup and added about 65 ms to `accept run` with 300 recorded runs of a 30-item plan (linear in history size), and it is skipped (and the skip recorded) when `history.jsonl` is over 2 MB or the evaluation takes over 1 s. It never changes a run's output or exit code, except for one line when a notice newly becomes true.

A notice exists only when one of these holds, in this order:

1. an unresolved escape (a full run caught what selection skipped, and no later full run has passed it): fix `accept learn`, or `accept run --tier full` once the rule is learned;
2. the final (non-provisional) score fell by 1.0 or more below the reference, which is the final score when last noticed, raised whenever the score improves: fix `accept eval`;
3. the top action is worth +1.0 or more: fix the command named in that action, else `accept eval`.

The line reads `accept eval: <reason>. Run: <command>`. `accept run` prints it once, when it first becomes true; `accept status` prints it after the status line while it holds; the SessionStart hook shows it under the same once-a-day rule as its other notes. Otherwise all three are silent. Set `settings.eval_notice` to `false` in `accept.json` to turn it off.

## How a run stays fast and cheap

- **Selection.** A change runs the gate, the smoke tier and the items whose paths match or whose `cmd` names a changed file. A change to a file no item claims runs every scripted item, so the map fails safe. Evals run only on an explicit match or in the full tier; a script shared by several items (one script split into steps) is not an explicit match for its evals.
- **Fail fast.** Gate items run first, cheapest tier before any deployed test. Nothing that starts a model runs if the gate or smoke fails.
- **Parallel lanes.** Scripted items and evals run in separate pools (`lanes`, `eval_lanes`). Items that share a vendor rate limit take a named `lock`: they run one at a time, and `settings.locks.<name>.spacing_s` is the minimum gap between one holder finishing and the next starting, within one `accept run`.
- **Three outcomes.** Pass, fail and inconclusive. A usage limit, a turn cap or an eval timeout is no verdict, and the first usage-limit hit stops the remaining evals.
- **Small output.** The summary is one line per item plus the last 20 log lines of anything that failed. The agent reads that and nothing else.
- **Caps.** Eval items get `ACCEPT_MAX_TURNS` and `ACCEPT_MAX_USD` (from the item's `max_turns` and `max_usd`) in their environment; the command must pass them on, for example `claude -p ... --max-turns "$ACCEPT_MAX_TURNS" --max-budget-usd "$ACCEPT_MAX_USD"`. `--max-usd` caps a whole run.
- **Cost and tokens.** Read from the Claude Code result object an eval prints (`--output-format json` or `stream-json`): `total_cost_usd`, and tokens from `modelUsage` summed over models (it includes subagents), else `usage` (main agent loop only). Each session counts once: its largest cost and `modelUsage` total, since both are running totals. Other tools can print `ACCEPT_COST_USD=`, `ACCEPT_TOKENS_IN=` and `ACCEPT_TOKENS_OUT=` lines. Tokens are recorded as `null`, not 0, when an item printed none.

## How quality is kept

- The full tier runs everything before a promotion; the scheduled tier keeps slow vendor checks alive.
- Escapes are learned: after a full run, `accept run` adds the path rule that would have selected the failing item (see `accept learn`).
- `accept check` fails a change that adds an acceptance test without an item, puts an eval in the gate or smoke tier, or pushes an item or a tier over budget.
- `accept audit` and `accept tune` flag items that have never passed, flaky items, overlap and items over budget.
- `accept eval` reports escapes and whether each is resolved.

## Hooks

The plugin's hooks (`hooks/hooks.json`) are stdlib Python command hooks. They exit 0 with no output on any internal error, so a broken hook never stops a session, and they never write bytecode into the plugin.

- **SessionStart** (startup, resume, clear, compact). Runs `accept status --json` with a 2 s limit and, when the project needs attention, adds one line of context: the status summary, plus one instruction that names the fix once (`/acceptance-optimizer:accept-setup` for a project with acceptance tests and no plan or a draft plan; `accept register`, `accept learn` or `accept run --tier full` for a stale plan; `accept wire` when the plan is in use but nothing in the deploy path calls `accept run`, unless wiring was declined with `accept wire --decline`), and the evaluator notice when there is one. It tells the model to mention it once and not to start anything unasked. It is silent otherwise, outside a git repository, and in a fresh clone of an adopted project. The same note is shown at most once per project per day.
- **PostToolUse** on `Write`, `Edit` and `MultiEdit`. When the call created a file (`Write`, or an edit from an empty `old_string`) that is an acceptance test under an `accept.json`, it runs `accept register` and tells the agent in one line which item it added. Files created through Bash are not seen; `accept status` and `accept check` still catch them.
- **PreToolUse** on `Write`, only with `ACCEPT_OPTIMIZER_STRICT=1`: the v0.2 behaviour, denying the creation of an acceptance test that no item covers. The reason says the file was not created and gives the item to add (`id`, a `cmd` modelled on a sibling item where there is one, `tier`, `kind`, placeholder `paths`), then to repeat the Write. Without strict mode it does nothing.
- **PreToolUse** on `Bash` and `PowerShell`. Never blocks. Adds one line when the command is `accept run --tier full` (meant for promotion; not while `accept.json` is a draft, since setup measures with a full run), `playwright test` with no file or filter, `cypress run` without `--spec`, or matches `ACCEPT_OPTIMIZER_REMIND_RE`. In a repository without `accept.json`, a whole-suite Playwright or Cypress run instead gets, once a day, a pointer to setup.

Environment variables, read in the environment Claude Code starts in:

| Variable | Effect |
|---|---|
| `ACCEPT_OPTIMIZER_HOOKS=0` | turns every hook off |
| `ACCEPT_OPTIMIZER_STRICT=1` | deny untracked new acceptance tests instead of registering them |
| `ACCEPT_OPTIMIZER_REMIND_RE` | a regular expression for the project's own raw acceptance command, such as `npm run test:e2e` |
| `ACCEPT_OPTIMIZER_ACCEPT` | path of the `accept` CLI the hooks call (default: the plugin's `bin/accept`) |
| `ACCEPT_OPTIMIZER_HOOK_TIMEOUT` | seconds the hooks wait for `accept` (default 2 at session start, 5 for register) |

Cost, measured on the development machine: about 26 ms per tool hook call, about 110 ms when a created file may be a test and `accept register` runs, and about 120 ms at session start. The once-a-day stamps live in `.accept/hook-stamps.json` when the project has `.accept/`, otherwise in `$CLAUDE_PLUGIN_DATA` or `~/.cache/acceptance-optimizer/hook-stamps-<hash>.json` (the hooks never create `.accept/`).

## Enforcement

Three layers, from earliest to hardest. Only CI can be made mandatory; the other two give earlier feedback and can be bypassed.

| Layer | What it does | Bypass |
|---|---|---|
| Claude Code hooks (plugin) | Registers new acceptance tests; reminds on broad runs; strict mode blocks untracked tests | `ACCEPT_OPTIMIZER_HOOKS=0`, or disable the plugin |
| git pre-push hook (`templates/pre-push`) | Runs `accept check` before a push | `git push --no-verify` |
| CI (`templates/github/accept.yml`) | Runs `accept check` and the gate tier on every pull request; make `check` a required status check | None, once required |

**CI.** The workflow template has no `paths:` filter on purpose: a required check whose workflow is skipped by a path filter never reports and stays Pending, blocking the merge. The jobs stay cheap without one: `check` reads files and history, and `gate` runs only the gate tier. The template also has a scheduled job for `--tier scheduled`, a comment showing where `accept run --no-gate` goes after your deploy, and an optional job that runs `accept eval --min-score` and writes the report to the job summary. A fresh CI checkout has no run history, so budget checks and the evaluation only work in CI if you keep `.accept/history.jsonl` between runs. Selection in CI needs git history: give `actions/checkout` `fetch-depth: 0`.

## Other coding agents

The portable parts are the CLI, the skill folders (`skills/acceptance/`, `skills/accept-setup/`, frontmatter limited to `name` and `description`), `AGENTS.md`, the git hook and CI. `accept plan` writes `.accept/AGENTS.snippet.md`, project-specific rules that name your gate commands; paste it into `AGENTS.md` (or `CLAUDE.md`). `templates/AGENTS.fragment.md` is the generic version for before `plan` runs. [templates/ADAPTERS.md](templates/ADAPTERS.md) lists where Codex CLI, Cursor, GitHub Copilot and Gemini CLI read skills and instructions, and which of those details were verified.

## Limits

- Detection and classification are regular expressions and a small string scanner. Unusual layouts need the review step. `node_modules`, `dist`, `build`, `target`, `.venv`, `__pycache__` anywhere and `vendor/` at the repository root are never read.
- The gate's unit command from `plan` (for example `pytest -q`) also collects acceptance test files that live under the unit test directory; give it an `--ignore` or keep acceptance tests elsewhere.
- A fresh clone has no run history (see "What a fresh clone shares"). For a project that is neither wired nor declined, `accept status` reports "No full run recorded yet" there until one runs.
- The evaluator notice uses the evaluator's own rubric; on a new project most scores are provisional, so only escapes and large-gain actions produce a notice until there is enough history.
- The hooks load `bin/accept` from the plugin, so the two ship together. They need `python3` on `PATH` and a POSIX system; on Windows they fail open.
- Selection is only as good as the path map. Keep the full tier before promotion.
- Cost and tokens are recorded only for eval items that print a Claude Code result object or the `ACCEPT_*` lines. Costs are Claude Code's client-side estimates, not billing data.

## Layout

```
bin/accept, bin/accept-eval, bin/accept-wire   the CLI (single-file, stdlib Python 3.9+)
skills/accept-setup/, skills/acceptance/       the skills
agents/                                        the acceptance-evaluator subagent
hooks/                                         Claude Code hooks
templates/                                     pre-push hook, GitHub Actions workflow, AGENTS.md fragment, adapter notes
install.sh                                     per-project installer
scripts/bootstrap.sh, scripts/build-site.sh    machine-wide installer and the static site build (dist/site/)
site/                                          the website's pages
.claude-plugin/                                plugin and marketplace manifests
docs/evaluation.md                             evaluation definitions and rubric
docs/demo-walkthrough.md                       the v0.3 run on a simulated project
```

## License

MIT. See [LICENSE](LICENSE).
