#!/usr/bin/env python3
"""SessionStart hook: tell the agent, in one line, when the project's acceptance testing needs attention.

Runs `accept status --json` (2 s limit) in the project and, only when the state calls for it, adds the
status `summary` (what is wrong) plus a short instruction that names the fix once, as context for the model:
  - unplanned: acceptance tests but no accept.json -> mention /acceptance-optimizer:accept-setup once;
  - draft:     a plan still marked draft            -> name the command that finishes it;
  - stale:     untracked tests, no recent full run or an open escape -> name the fixing command(s);
  - ok, but `wired` is false                         -> suggest `accept wire` once (not if `wire_declined`);
  - `eval_notice` set (score drop, unresolved escape, an action worth +1) -> its line and command, once.
Silent for `none`, for `ok` otherwise, and for anything it cannot read. The same state and summary are
shown at most once per project per day (a stamp in .accept/ if that directory exists, otherwise in the
plugin data or user cache directory; .accept/ is never created here).

Does nothing outside a git repository or a directory with accept.json. Any error: exit 0, no output.
Set ACCEPT_OPTIMIZER_HOOKS=0 to turn the acceptance-optimizer hooks off.
"""
import json
import os
import sys

sys.dont_write_bytecode = True  # never write a __pycache__ into the plugin directory
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
try:
    import _hooklib as lib
except Exception:  # fail open, even with a broken install
    sys.exit(0)

SETUP = "/acceptance-optimizer:accept-setup"


def _quote(paths, n=3):
    shown = [str(p) for p in paths[:n]]
    return " ".join(shown) + (" ..." if len(paths) > n else "")


def instruction(st):
    """What the model should do with the note. Names the fix once; the status summary above it never does."""
    state = st.get("state")
    if state == "unplanned":
        return (f"Tell the user this once, in one sentence, and offer {SETUP} to set it up "
                "(it can cut their acceptance-test time); do not start it unless they ask.")
    if state == "draft":
        return (f"Fix: finish the plan with {SETUP} (or review accept.json and run `accept tune --apply`); "
                "mention this once and do not start it unasked.")
    if state == "stale":
        fix = st.get("fix")
        if not fix:  # an older `accept status` without the fix field
            untracked = st.get("untracked") or []
            fix = (f"accept register {_quote(untracked)}" if untracked else
                   "accept learn" if st.get("open_escapes") else "accept run --tier full")
        return f"Fix: `{fix}`; mention this once and do not run it unasked."
    if state == "ok" and st.get("wired") is False and not st.get("wire_declined"):
        return ("Suggest `accept wire` once, in one sentence, so the deploy script and CI call `accept run`; "
                "do not run it unasked.")
    return None


def decide(data):
    cwd = data.get("cwd") or os.environ.get("CLAUDE_PROJECT_DIR") or os.getcwd()
    if not os.path.isdir(cwd):
        return None
    manifest_dir, project = lib.find_root(cwd)
    if not project:
        return None  # not a repository and no plan: nothing to look at, and scanning it could be slow
    res = lib.run_accept(["status", "--json"], cwd=project, timeout=lib.timeout_s(2.0))
    if not res:
        return None
    st = json.loads(res[1])
    if not isinstance(st, dict):
        return None
    # summary: what is wrong, without the fix (the instruction below names it); message: older `accept status`
    message = " ".join(str(st.get("summary") or st.get("message") or "").split())
    if not message and st.get("state") == "ok" and st.get("wired") is False and not st.get("wire_declined"):
        message = "accept.json is in use, but no deploy script or CI file calls `accept run`."
    todo = instruction(st) if message else None
    en = st.get("eval_notice") if isinstance(st.get("eval_notice"), dict) else None
    ev = None
    if en and en.get("summary") and en.get("fix"):
        ev = f"accept eval: {' '.join(str(en['summary']).split())} Fix: `{en['fix']}`"
    if not todo and not ev:
        return None
    if not lib.once_today(project, f"session|{st.get('state')}|{message if todo else ''}|{ev or ''}"):
        return None
    if not todo:
        return f"acceptance-optimizer: {ev}; mention this once and do not run it unasked."
    head = message if message.lower().startswith("acceptance-optimizer") else f"acceptance-optimizer: {message}"
    return f"{head}{' Also ' + ev + '.' if ev else ''}\n{todo}"


def main():
    if lib.disabled():
        return
    note = decide(lib.read_event())
    if note:
        lib.emit("SessionStart", note)


if __name__ == "__main__":
    try:
        main()
    except Exception:
        pass
    sys.exit(0)
