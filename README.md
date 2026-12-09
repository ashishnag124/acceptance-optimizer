# acceptance-optimizer

Acceptance testing fitted to your project, not a template you fill in.

Projects built with LLM coding agents tend to grow slow, expensive acceptance suites: browser tests, scripts against a deployed URL, and evals that start a model session. Agents then run all of it after every change, or read every log, and the time and token bill grows with the suite.

`accept` reads the project, works out what its acceptance tests cover and cost, and from then on runs only what a change needs. The script does the mechanical work and spends no model tokens. A coding agent is used once, at setup, for the judgment calls the script flags. `accept eval` then reports what that saved and whether quality held.

## Status

Version 0.1. It has been exercised on demo repositories and a test suite only, not on a production project ([docs/demo-walkthrough.md](docs/demo-walkthrough.md) records one simulated end-to-end run). Detection is by pattern matching, so `scan` will miss unusual layouts; the review step exists for that. The path map has no measured miss rate: the full tier before promotion is the backstop, and any failure it catches that selection skipped should become a new path rule. The repository is not published yet; `OWNER/acceptance-optimizer` below is a placeholder to replace with the real `owner/repo` once it is.

## What it reads from your project

| Input | Where it comes from | Used for |
|---|---|---|
| Acceptance files | Test and script names, plus content (browser, deployed URL, `curl`). Any shell script under an `e2e/`, `acceptance/` or `smoke/` directory counts, except helpers (`lib.sh`, `common.sh`, `_*.sh` and similar) | The item list |
| Which items start a model | `claude -p`, Anthropic/OpenAI SDK imports and similar | Marking evals, keeping them off routine deploys |
| Fixed waits | `sleep`, `time.sleep`, `waitForTimeout` and similar, summed per file | Moving vendor waits to a scheduled tier |
| What each item covers | Git history: source directories that changed in the same commits, plus name matches | The path map used for selection |
| Product surfaces | MCP tool names and HTTP routes in source, checked against the acceptance files | Coverage gaps worth a new item |
| Deploy and CI scripts | Whether they run the unit tests | Putting the free tier in front of the upload |
| Measured durations before the first run | JUnit XML and Playwright, Vitest or Jest JSON reports already in the repo (`junit*.xml`, `test-results*.json`, files under `test-results/`, `playwright-report/` and similar, up to three directories deep) | Draft `budget_s` (1.5x the measured time) |
| Real durations and cost | Every `accept run`, recorded per item | Budgets, audit, CI check, evaluation |

It writes `accept.json` (the manifest, commit it) and `.accept/` (profile, run logs, history). Add `.accept/` to `.gitignore` unless you want run history in the repository.

## Quick start

Requires Python 3.9+ and git. No other dependencies.

### Claude Code plugin

```
claude plugin marketplace add OWNER/acceptance-optimizer
claude plugin install acceptance-optimizer@acceptance-optimizer
```

Inside a session the same commands are `/plugin marketplace add OWNER/acceptance-optimizer` and `/plugin install acceptance-optimizer@acceptance-optimizer`. To try it from a local clone without installing: `claude --plugin-dir /path/to/acceptance-optimizer`.

The plugin provides:

- `accept` and `accept-eval` on the Bash tool's `PATH` (from `bin/`).
- The `acceptance` skill (`/acceptance-optimizer:acceptance`), which drives setup and routine runs.
- The `acceptance-evaluator` subagent (`acceptance-optimizer:acceptance-evaluator`), which runs the evaluation and returns a short report so the main conversation does not spend context on it.
- Two `PreToolUse` hooks, described under [Enforcement](#enforcement).

Then ask Claude to set up acceptance testing for the project, or run `/acceptance-optimizer:acceptance`.

claude.ai and Cowork do not install plugins that have a top-level `bin/` directory, so this plugin is for Claude Code only. `claude plugin validate .` passes with warnings (the `bin/` folder, no icon); `--strict` fails on them.

### Without the plugin (any tool)

From a clone of this repository:

```
sh install.sh /path/to/your/repo                 # copies accept and accept-eval to scripts/
sh install.sh --all --skill .agents/skills /path/to/your/repo
cd /path/to/your/repo && scripts/accept scan && scripts/accept plan
```

`install.sh` options: `--bin-dir DIR` (default `scripts`), `--hook` (git pre-push hook), `--workflow` (`.github/workflows/accept.yml`), `--skill DIR` (copies the skill to `DIR/acceptance/`), `--agents-md` (appends the generic rules to `AGENTS.md` once), `--all` (hook, workflow and AGENTS.md), `--force`. It never overwrites a file that differs without `--force`, running it twice changes nothing, and it prints one line per file. It exits 1 if it skipped something because a different file was already there.

## Commands

```
accept scan      profile the project (writes .accept/profile.json)
accept plan      draft accept.json from the profile, with review notes
accept select    show which items the current change needs, and why
accept run       gate, then smoke, then the selected items in parallel
accept audit     time and cost per item, and what to demote, fix or delete
accept check     for CI: fails on untracked acceptance tests and blown budgets
accept eval      what acceptance-optimizer saved, and whether quality held, with a score out of 10
```

`accept run` options: `--tier gate|smoke|changed|full|scheduled` (default `changed`), `--base <ref>`, `--items a,b`, `--rerun-failed` (items that did not pass last time), `--no-gate`, `--dry-run`, `--max-usd X` (launch no further evals once this run has recorded $X), `--tail N` (log lines shown per failed item, default 20). `accept select` takes `--base` and `--json`; `accept plan` takes `--force`.

**What counts as the change.** With `--base REF`: files changed on HEAD since its merge-base with REF, plus uncommitted and untracked files. Without `--base`: the same against the pull request target on GitHub Actions (`GITHUB_BASE_REF`), else `origin/HEAD`, `origin/main` or `origin/master`. If there is no such ref, or HEAD is on it, only uncommitted and untracked files count; if there are none, the last commit does. If even that fails, every scripted change-tier item runs. Untracked caches (`__pycache__`, `node_modules`) never count.

**Exit codes.** `accept run`: 0 every item passed; 1 any item failed; 3 no failure, but something gave no verdict or was not run (inconclusive, evals stopped by a usage limit or by `--max-usd`); 2 usage error; 130 interrupted. An item reports "no verdict" by exiting 75. `accept check`: 0 or 1.

`accept eval` (which runs `accept-eval` from the same directory) reads `accept.json` and the recorded runs and spends no model tokens. It reports time saved against a baseline of running every item on every change, test-run spend (tokens or dollars that eval items recorded) and agent-context tokens (what the agent avoids reading because it gets the summary instead of the logs; an estimate from bytes) as separate buckets, quality signals, and a score out of 10 from a weighted rubric. Options: `--json` for the full result, `--since N|DATE` to limit the window, `--md FILE` to also write a markdown report, `--min-score N` to exit 1 when a final score is below N or there is no score at all. A provisional score (some sub-score has too little data) below N prints a note and exits 0, so a new project does not fail its build; add `--strict` to fail on it too. `--root DIR` evaluates another project (default: the git top level of the current directory). The baseline method, the token buckets and the rubric are defined in [docs/evaluation.md](docs/evaluation.md).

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
- `accept check` fails a change that adds an acceptance test without an item, puts an eval in the gate or smoke tier, or pushes an item or a tier over budget.
- `accept audit` flags items that have never passed, never failed, overlap, or sit over budget.
- `accept eval` reports failures that selection skipped and the full tier later caught.

## Enforcement

Three layers, from earliest to hardest. Only CI can be made mandatory; the other two give earlier feedback and can be bypassed.

| Layer | What it does | Bypass |
|---|---|---|
| Claude Code hooks (plugin) | Stops the agent creating an untracked acceptance test; reminds it when it starts a broad run | `ACCEPT_OPTIMIZER_HOOKS=0`, or disable the plugin |
| git pre-push hook (`templates/pre-push`) | Runs `accept check` before a push | `git push --no-verify` |
| CI (`templates/github/accept.yml`) | Runs `accept check` and the gate tier on every pull request; make `check` a required status check | None, once required |

**Hooks.** Both are `PreToolUse` command hooks in `hooks/hooks.json`, stdlib Python, and do nothing in a project without `accept.json`.

- On `Write`, when the target file does not exist yet, is an acceptance test, and no item's `cmd` in `accept.json` covers it or its directory (both decided by `bin/accept`'s own functions, the ones `accept check` uses), the hook denies the write with one line telling the agent to add the item first or write a unit test. It does not look at edits to existing files, unit tests or other files. Files created through Bash (`cat > file`) are not seen; `accept check` still catches them.
- On `Bash` and `PowerShell`, it never blocks. It adds one line of context for the agent when the command is `accept run --tier full` (meant for promotion), `playwright test` with no file or filter, or `cypress run` without `--spec`. Set `ACCEPT_OPTIMIZER_REMIND_RE` to a regular expression to also match the project's own raw acceptance command, such as `npm run test:e2e`.

Both hooks exit 0 with no output on any internal error, so a broken hook never stops a session. On the development machine the Bash hook took about 25 ms per call, and the Write hook about 35 ms, or 75 ms when the path may be a test (a test word in the file name, or a shell script under `e2e/`, `acceptance/` or `smoke/`) and it loads `bin/accept` to classify it. Set `ACCEPT_OPTIMIZER_HOOKS=0` in the environment Claude Code starts in to turn them off.

**CI.** The workflow template has no `paths:` filter on purpose: a required check whose workflow is skipped by a path filter never reports and stays Pending, blocking the merge. The jobs stay cheap without one: `check` reads files and history, and `gate` runs only the gate tier. The template also has a scheduled job for `--tier scheduled`, a comment showing where `accept run --no-gate` goes after your deploy, and an optional job that runs `accept eval --min-score` and writes the report to the job summary. A fresh CI checkout has no run history, so budget checks and the evaluation only work in CI if you keep `.accept/history.jsonl` between runs.

## Other coding agents

The portable parts are the CLI, the skill folder (`skills/acceptance/`, frontmatter limited to `name` and `description`), `AGENTS.md`, the git hook and CI. `accept plan` writes `.accept/AGENTS.snippet.md`, project-specific rules that name your gate commands; paste it into `AGENTS.md` (or `CLAUDE.md`). `templates/AGENTS.fragment.md` is the generic version for before `plan` runs. [templates/ADAPTERS.md](templates/ADAPTERS.md) lists where Codex CLI, Cursor, GitHub Copilot and Gemini CLI read skills and instructions, and which of those details were verified.

## Limits

- Detection and classification are regular expressions. Unusual layouts need the review step. `node_modules`, `dist`, `build`, `target`, `.venv`, `__pycache__` anywhere and `vendor/` at the repository root are never read.
- The `Write` hook loads `bin/accept` from the plugin to classify files, so it needs the two to ship together.
- Hooks need `python3` on `PATH` and a POSIX system. On Windows they fail open (Claude Code shows a hook failure notice and the action proceeds).
- Selection is only as good as the path map. Keep the full tier before promotion.
- Cost and tokens are recorded only for eval items that print a Claude Code result object or the `ACCEPT_*` lines. Costs are Claude Code's client-side estimates, not billing data.

## Layout

```
bin/accept, bin/accept-eval     the CLI (single-file, stdlib Python)
skills/acceptance/SKILL.md      the skill
agents/                         the acceptance-evaluator subagent
hooks/                          Claude Code hooks
templates/                      pre-push hook, GitHub Actions workflow, AGENTS.md fragment, adapter notes
install.sh                      non-plugin installer
.claude-plugin/                 plugin and marketplace manifests
docs/evaluation.md              evaluation definitions and rubric
docs/demo-walkthrough.md        one end-to-end run on a simulated project
```

## License

MIT. See [LICENSE](LICENSE).
