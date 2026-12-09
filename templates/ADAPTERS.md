# Using acceptance-optimizer with other coding agents

The portable parts work with any agent that can run a shell command:

1. `scripts/accept` and `scripts/accept-eval` in the repo (`install.sh` copies them; after the one-line install from https://acceptance-optimizer.launchpa.dev it is `~/.acceptance-optimizer/current/install.sh`, and `accept` is also on `PATH` via `~/.local/bin`).
2. The skill folder `skills/acceptance/` (a `SKILL.md` with only `name` and `description` in its frontmatter, per the Agent Skills format).
3. Project instructions in `AGENTS.md`: paste `.accept/AGENTS.snippet.md` after `accept plan` (or `templates/AGENTS.fragment.md` before it).
4. The git pre-push hook (`templates/pre-push`) and the CI workflow (`templates/github/accept.yml`). CI is the only hard gate.

Only Claude Code gets the editor-time hooks in `hooks/`. We do not ship hook configs for other tools: their formats were not verified and a wrong hook config is worse than none.

The skill text refers to `accept`. Outside the Claude Code plugin it is not on `PATH`; either put `scripts/` on `PATH` or tell the agent in `AGENTS.md` to run `scripts/accept`.

## Per tool

"Verified" means checked against the tool's own documentation on 2026-12-09. Everything else is unverified: check the tool's current docs before relying on it.

| Tool | Skill folder | Instructions file | Status |
|---|---|---|---|
| Gemini CLI | `.gemini/skills/acceptance/` or `.agents/skills/acceptance/` in the repo | `GEMINI.md` by default. To have it read `AGENTS.md`, set `"context": {"fileName": ["AGENTS.md", "GEMINI.md"]}` in its `settings.json` | Verified from `docs/cli/skills.md` and `docs/cli/gemini-md.md` in the google-gemini/gemini-cli repository. Skills activate after a consent prompt. |
| Codex CLI | Unverified. Codex documents skills, but its docs site was not reachable; `.agents/skills/acceptance/` is the likely location | `AGENTS.md` (unverified here; its repo points to developers.openai.com, which was not reachable) | Unverified |
| Cursor | Unverified | Unverified whether it reads `AGENTS.md`; Cursor has its own project rules files. If unsure, copy the snippet into a project rule | Unverified |
| GitHub Copilot | Unverified | Unverified. Copilot has repository custom instructions (`.github/copilot-instructions.md`); whether it reads `AGENTS.md` or skill folders depends on the surface (editor, CLI, coding agent) | Unverified |

If a tool does not load skill folders, put one line in its instructions file instead: "For acceptance or end-to-end testing, read `skills/acceptance/SKILL.md` and follow it."
