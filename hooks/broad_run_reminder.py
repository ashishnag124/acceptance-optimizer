#!/usr/bin/env python3
"""PreToolUse hook (Bash|PowerShell): a non-blocking reminder when the agent
starts a broad acceptance run in a project that has accept.json.

It never blocks. It adds one line of context for the agent when the command:
  - is `accept run --tier full` without --dry-run (meant for promotion);
  - runs the whole Playwright suite (`playwright test` with no file, --grep
    or --last-failed/--only-changed filter);
  - runs the whole Cypress suite (`cypress run` without --spec);
  - matches the regular expression in ACCEPT_OPTIMIZER_REMIND_RE, if set (for a
    project's own raw e2e command, for example `npm run test:e2e`).
Anything else, including any internal error, exits 0 with no output.

Set ACCEPT_OPTIMIZER_HOOKS=0 to turn the acceptance-optimizer hooks off.
"""
import json
import os
import re
import shlex
import sys

SEGMENT_RE = re.compile(r"&&|\|\||[;|\n]")
PW_VALUE_FLAGS = {"--project", "--config", "-c", "--workers", "-j", "--reporter", "--retries", "--shard",
                  "--timeout", "--repeat-each", "--max-failures", "-x", "--output", "--grep-invert", "--trace",
                  "--browser", "--global-timeout"}
PW_FILTER_FLAGS = {"--grep", "-g", "--last-failed", "--only-changed"}


def has_manifest(start):
    d = os.path.abspath(start)
    while True:
        if os.path.isfile(os.path.join(d, "accept.json")):
            return True
        if os.path.exists(os.path.join(d, ".git")):
            return False
        parent = os.path.dirname(d)
        if parent == d:
            return False
        d = parent


def tokens(segment):
    toks = shlex.split(segment, posix=True)
    while toks and re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", toks[0]):
        toks.pop(0)
    return toks


def after(toks, *words):
    """Tokens after the first run of `words`, or None if absent."""
    n = len(words)
    for i in range(len(toks) - n + 1):
        if [os.path.basename(t) if j == 0 else t for j, t in enumerate(toks[i:i + n])] == list(words):
            return toks[i + n:]
    return None


def full_tier(toks):
    rest = after(toks, "accept", "run")
    if rest is None or "--dry-run" in rest:
        return False
    for i, t in enumerate(rest):
        if t == "--tier=full" or (t == "--tier" and i + 1 < len(rest) and rest[i + 1] == "full"):
            return True
    return False


def whole_playwright(toks):
    rest = after(toks, "playwright", "test")
    if rest is None:
        return False
    skip = False
    for t in rest:
        if skip:
            skip = False
            continue
        flag = t.split("=", 1)[0]
        if flag in PW_FILTER_FLAGS:
            return False
        if t.startswith("-"):
            skip = flag in PW_VALUE_FLAGS and "=" not in t
            continue
        return False  # a positional argument narrows the run to files
    return True


def whole_cypress(toks):
    rest = after(toks, "cypress", "run")
    return rest is not None and not any(t.split("=", 1)[0] in ("--spec", "-s") for t in rest)


def decide(data):
    if data.get("tool_name") not in ("Bash", "PowerShell"):
        return None
    cmd = (data.get("tool_input") or {}).get("command")
    if not isinstance(cmd, str) or not cmd.strip():
        return None
    if not has_manifest(data.get("cwd") or os.getcwd()):
        return None
    for seg in SEGMENT_RE.split(cmd):
        try:
            toks = tokens(seg)
        except ValueError:
            continue
        if not toks:
            continue
        if full_tier(toks):
            return ("acceptance-optimizer: `accept run --tier full` runs every item and is meant for promotion. "
                    "For a change, `accept run` runs only what the diff needs.")
        if whole_playwright(toks) or whole_cypress(toks):
            return ("acceptance-optimizer: this runs the whole browser suite outside accept.json. "
                    "`accept run` runs only the items the diff needs and records time and cost.")
    pat = os.environ.get("ACCEPT_OPTIMIZER_REMIND_RE")
    if pat and re.search(pat, cmd):
        return ("acceptance-optimizer: this looks like the project's raw acceptance command. "
                "`accept run` runs only the items the diff needs and records time and cost.")
    return None


def main():
    if os.environ.get("ACCEPT_OPTIMIZER_HOOKS", "1").lower() in ("0", "off", "false", "no"):
        return
    try:
        note = decide(json.loads(sys.stdin.read() or "{}"))
    except Exception:
        return  # fail open
    if note:
        print(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "additionalContext": note}}))


if __name__ == "__main__":
    try:
        main()
    except Exception:
        pass
    sys.exit(0)
