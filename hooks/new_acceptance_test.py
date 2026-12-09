#!/usr/bin/env python3
"""PreToolUse hook (Write): stop the agent creating an acceptance test that
accept.json does not track.

Blocks only when all of these hold:
  - the tool is Write and the target file does not exist yet (a new file);
  - an accept.json exists in the file's directory or a parent, up to the
    repository root;
  - the file is an acceptance test, and no item's `cmd` in accept.json
    covers it. Both checks call bin/accept's own functions (is_acceptance,
    cmd_covers), the ones `accept check` uses.
Anything else, including any internal error, exits 0 with no output.

Set ACCEPT_OPTIMIZER_HOOKS=0 to turn the acceptance-optimizer hooks off.
"""
import json
import os
import re
import sys
from pathlib import Path

# Cheap pre-filter, run before bin/accept is loaded. It must pass every path bin/accept calls a test: a name
# with one of these words, or a shell script under an e2e/, acceptance/ or smoke/ directory (bin/accept's
# ACCEPT_DIRS rule). tests/test_hooks.py checks the two stay in step.
NAME_HINT = re.compile(r"test|spec|e2e|accept|smoke", re.I)
DIR_HINT = re.compile(r"(^|/)(e2e|acceptance|smoke)/(.*/)?[^/]+\.(sh|bash)$", re.I)


def may_be_test(path):
    return bool(NAME_HINT.search(os.path.basename(path)) or DIR_HINT.search(path))
ACCEPT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "bin", "accept")


def load_accept(root):
    """bin/accept as a module, so the hook classifies exactly as `accept check` does."""
    from importlib.machinery import SourceFileLoader
    from importlib.util import module_from_spec, spec_from_loader
    sys.dont_write_bytecode = True  # never write a __pycache__ into the plugin directory
    loader = SourceFileLoader("accept_cli", ACCEPT)
    mod = module_from_spec(spec_from_loader("accept_cli", loader))
    loader.exec_module(mod)
    mod.ROOT = Path(root)  # cmd_paths resolves bare tokens against the project root
    return mod


def find_manifest(start):
    d = start
    while True:
        if os.path.isfile(os.path.join(d, "accept.json")):
            return d
        if os.path.exists(os.path.join(d, ".git")):
            return None
        parent = os.path.dirname(d)
        if parent == d:
            return None
        d = parent


def decide(data):
    if data.get("tool_name") != "Write":
        return None
    ti = data.get("tool_input") or {}
    path = ti.get("file_path")
    if not isinstance(path, str) or not path:
        return None
    path = path.replace("\\", "/")
    if not os.path.isabs(path):
        path = os.path.join(data.get("cwd") or os.getcwd(), path)
    path = os.path.normpath(path)
    if os.path.exists(path):
        return None  # overwriting an existing file is not creating a test
    if not may_be_test(path):
        return None  # cheap pre-filter: loading bin/accept is the slow part
    root = find_manifest(os.path.dirname(path))
    if not root:
        return None
    rel = os.path.relpath(path, root).replace(os.sep, "/")
    if rel.startswith("../"):
        return None
    body = ti.get("content") if isinstance(ti.get("content"), str) else ""
    accept = load_accept(root)
    if accept.skipped(rel) or not accept.is_acceptance(rel, body):
        return None
    with open(os.path.join(root, "accept.json")) as fh:
        items = json.load(fh).get("items", [])
    if any(isinstance(i, dict) and accept.cmd_covers(str(i.get("cmd", "")), rel) for i in items):
        return None
    return (f"acceptance-optimizer: {rel} is a new acceptance test that no item in accept.json runs. "
            "Add an item first (id, cmd naming this file, tier, kind, paths), or write a unit test instead.")


def main():
    if os.environ.get("ACCEPT_OPTIMIZER_HOOKS", "1").lower() in ("0", "off", "false", "no"):
        return
    try:
        reason = decide(json.loads(sys.stdin.read() or "{}"))
    except Exception:
        return  # fail open
    if reason:
        print(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse",
                                                 "permissionDecision": "deny",
                                                 "permissionDecisionReason": reason}}))


if __name__ == "__main__":
    try:
        main()
    except Exception:
        pass
    sys.exit(0)
