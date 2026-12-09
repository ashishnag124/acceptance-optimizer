#!/usr/bin/env python3
"""New acceptance tests get registered in accept.json instead of being blocked.

One script, two events:

PostToolUse (Write|Edit|MultiEdit), the default: after the agent creates a file (Write with
tool_response.type "create", or Edit/MultiEdit with an empty old_string) that may be a test and sits
under an accept.json, run `accept register <path> --json`. When it reports "added", tell the agent in one
line which item was added (id, tier, kind) and that `accept run` will now select it. "exists",
"not_acceptance", a missing manifest, a failing or absent `accept register`: no output.

PreToolUse (Write), only with ACCEPT_OPTIMIZER_STRICT=1: the old behaviour. Deny creating an acceptance
test that no item's `cmd` in accept.json covers, decided by bin/accept's own is_acceptance/cmd_covers
(the functions `accept check` uses). Without strict mode this event is a no-op.

A file-name pre-filter (may_be_test) runs first, so ordinary writes cost one interpreter start.
Any error: exit 0, no output. Set ACCEPT_OPTIMIZER_HOOKS=0 to turn the acceptance-optimizer hooks off.
"""
import json
import os
import re
import sys

sys.dont_write_bytecode = True  # never write a __pycache__ into the plugin directory
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
try:
    import _hooklib as lib
except Exception:  # fail open, even with a broken install
    sys.exit(0)

# Cheap pre-filter, run before bin/accept is loaded. It must pass every path bin/accept calls a test: a name
# with one of these words, or a shell script under an e2e/, acceptance/ or smoke/ directory (bin/accept's
# ACCEPT_DIRS rule). tests/test_hooks.py checks the two stay in step.
NAME_HINT = re.compile(r"test|spec|e2e|accept|smoke", re.I)
DIR_HINT = re.compile(r"(^|/)(e2e|acceptance|smoke)/(.*/)?[^/]+\.(sh|bash)$", re.I)
ACCEPT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "bin", "accept")


def may_be_test(path):
    return bool(NAME_HINT.search(os.path.basename(path)) or DIR_HINT.search(path))


def load_accept(root):
    """bin/accept as a module, so strict mode classifies exactly as `accept check` does."""
    from importlib.machinery import SourceFileLoader
    from importlib.util import module_from_spec, spec_from_loader
    from pathlib import Path
    loader = SourceFileLoader("accept_cli", ACCEPT)
    mod = module_from_spec(spec_from_loader("accept_cli", loader))
    loader.exec_module(mod)
    mod.ROOT = Path(root)  # cmd_paths resolves bare tokens against the project root
    return mod


def find_manifest(start):
    return lib.find_root(start)[0]


def target(data):
    """(absolute normalised path, manifest dir, repo-relative path) for a candidate file, else None."""
    path = (data.get("tool_input") or {}).get("file_path")
    if not isinstance(path, str) or not path:
        return None
    path = path.replace("\\", "/")
    if not os.path.isabs(path):
        path = os.path.join(data.get("cwd") or os.getcwd(), path)
    path = os.path.normpath(path)
    if not may_be_test(path):
        return None  # cheap pre-filter: everything after this is the slow part
    root = find_manifest(os.path.dirname(path))
    if not root:
        return None
    rel = os.path.relpath(path, root).replace(os.sep, "/")
    if rel.startswith("../"):
        return None
    return path, root, rel


# ------------------------------------------------------------ PostToolUse: register

def created(data):
    """Did this tool call create the file? Write reports tool_response.type "create"; Edit and MultiEdit
    create a file only from an empty old_string."""
    tool, ti = data.get("tool_name"), data.get("tool_input") or {}
    if tool == "Write":
        resp = data.get("tool_response")
        kind = resp.get("type") if isinstance(resp, dict) else None
        return kind in (None, "create")  # absent: let `accept register` decide (it is idempotent)
    if tool == "Edit":
        return ti.get("old_string") == ""
    if tool == "MultiEdit":
        edits = ti.get("edits")
        return isinstance(edits, list) and bool(edits) and isinstance(edits[0], dict) and edits[0].get("old_string") == ""
    return False


def register(data):
    if lib.strict() or not created(data):
        return None
    t = target(data)
    if not t:
        return None
    path, root, rel = t
    if not os.path.isfile(path):
        return None
    res = lib.run_accept(["register", rel, "--json"], cwd=root, timeout=lib.timeout_s(5.0))
    if not res or res[0] != 0:
        return None
    rows = json.loads(res[1])
    added = [r for r in rows if isinstance(r, dict) and r.get("action") == "added"] if isinstance(rows, list) else []
    if not added:
        return None
    parts = [f"{r.get('path') or rel} as item `{r.get('id')}` (tier {r.get('tier')}, kind {r.get('kind')})" for r in added]
    return (f"acceptance-optimizer: registered {'; '.join(parts)} in accept.json; `accept run` will now select it "
            "when the diff touches it. Correct the tier or paths in accept.json if they are wrong.")


# ------------------------------------------------------------ PreToolUse: strict mode

def deny_reason(data):
    if not lib.strict() or data.get("tool_name") != "Write":
        return None
    t = target(data)
    if not t:
        return None
    path, root, rel = t
    if os.path.exists(path):
        return None  # overwriting an existing file is not creating a test
    ti = data.get("tool_input") or {}
    body = ti.get("content") if isinstance(ti.get("content"), str) else ""
    accept = load_accept(root)
    if accept.skipped(rel) or not accept.is_acceptance(rel, body):
        return None
    with open(os.path.join(root, "accept.json")) as fh:
        items = json.load(fh).get("items", [])
    if any(isinstance(i, dict) and accept.cmd_covers(str(i.get("cmd", "")), rel) for i in items):
        return None
    kind = "eval" if accept.starts_model(body) else "scripted"
    try:
        cmd = accept.sibling_cmd(rel, kind, [i for i in items if isinstance(i, dict) and isinstance(i.get("cmd"), str)])
    except Exception:
        cmd = None
    iid = re.sub(r"[^A-Za-z0-9_-]", "_", os.path.basename(rel).split(".")[0]) or "new_item"
    item = json.dumps({"id": iid, "cmd": cmd or f"<the command that runs {rel}>", "tier": "change", "kind": kind,
                       "paths": ["<source globs it exercises>"]})
    return (f"acceptance-optimizer (strict mode): blocked; {rel} was NOT created. It is a new acceptance test that no "
            f"item in accept.json runs. Add this item to the \"items\" list in accept.json first, filling in the "
            f"placeholders: {item} Then repeat the same Write unchanged. Or write a unit test instead.")


def main():
    if lib.disabled():
        return
    data = lib.read_event()
    event = data.get("hook_event_name")
    if event == "PostToolUse":
        note = register(data)
        if note:
            lib.emit("PostToolUse", note)
    elif event in ("PreToolUse", None):
        reason = deny_reason(data)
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
