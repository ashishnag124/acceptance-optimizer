"""Tests for the Claude Code hook scripts in hooks/.

Each test pipes the hook input JSON documented at https://code.claude.com/docs/en/hooks (common fields
plus the event's own: `source` for SessionStart; tool_name, tool_input and, after the call, tool_response
for PreToolUse/PostToolUse) to the script and checks the exit code and stdout.

The hooks call `accept status --json` and `accept register <path> --json`. Most tests point
ACCEPT_OPTIMIZER_ACCEPT at a stub that prints canned JSON and logs its calls; a few run the real
bin/accept and are skipped while it lacks the subcommand.
"""
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
HOOKS = ROOT / "hooks"
NEW_TEST = HOOKS / "new_acceptance_test.py"
REMINDER = HOOKS / "broad_run_reminder.py"
SESSION = HOOKS / "session_start.py"
ACCEPT_BIN = ROOT / "bin" / "accept"

MANIFEST = {
    "version": 1,
    "settings": {},
    "items": [
        {"id": "unit", "cmd": "pytest -q tests/unit", "tier": "gate", "kind": "scripted"},
        {"id": "login", "cmd": "npx playwright test e2e/login.spec.ts", "tier": "change", "kind": "scripted",
         "paths": ["src/auth/**"]},
        {"id": "smoke", "cmd": "bash scripts/smoke.sh", "tier": "smoke", "kind": "scripted"},
    ],
}
ENV_KEYS = ("ACCEPT_OPTIMIZER_HOOKS", "ACCEPT_OPTIMIZER_REMIND_RE", "ACCEPT_OPTIMIZER_STRICT", "ACCEPT_OPTIMIZER_ACCEPT",
            "ACCEPT_OPTIMIZER_HOOK_TIMEOUT", "CLAUDE_PLUGIN_ROOT", "CLAUDE_PLUGIN_DATA", "CLAUDE_PROJECT_DIR")


@pytest.fixture(autouse=True)
def clean_env(tmp_path_factory, monkeypatch):
    """Each test gets its own cache directory, so once-a-day stamps never leak between tests or into ~/.cache."""
    for k in ENV_KEYS:
        monkeypatch.delenv(k, raising=False)
    cache = tmp_path_factory.mktemp("cache")
    monkeypatch.setenv("XDG_CACHE_HOME", str(cache))
    return cache


def has_subcommand(name):
    p = subprocess.run([sys.executable, str(ACCEPT_BIN), name, "--help"], capture_output=True, text=True)
    return p.returncode == 0


def project(tmp_path, manifest=MANIFEST):
    (tmp_path / ".git").mkdir(parents=True, exist_ok=True)
    if manifest is not None:
        (tmp_path / "accept.json").write_text(json.dumps(manifest) if isinstance(manifest, dict) else manifest)
    return tmp_path


def event(tool, tool_input, cwd, hook="PreToolUse", response=None):
    ev = {
        "session_id": "abc123",
        "transcript_path": "/tmp/transcript.jsonl",
        "cwd": str(cwd),
        "permission_mode": "default",
        "hook_event_name": hook,
        "tool_name": tool,
        "tool_input": tool_input,
        "tool_use_id": "toolu_01",
    }
    if response is not None:
        ev["tool_response"] = response
    return ev


def run(script, payload, env=None, cwd=None):
    data = payload if isinstance(payload, str) else json.dumps(payload)
    e = dict(os.environ)
    e.update(env or {})
    p = subprocess.run([sys.executable, str(script)], input=data, capture_output=True, text=True, env=e, timeout=20,
                       cwd=cwd)
    return p.returncode, p.stdout, p.stderr


def stub(tmp_path, out, code=0, sleep=0):
    """An `accept` executable that logs argv and cwd to stub.log, then prints `out` and exits with `code`."""
    d = tmp_path / "stubbin"
    d.mkdir(exist_ok=True)
    log = d / "stub.log"
    exe = d / "accept"
    text = out if isinstance(out, str) else json.dumps(out)
    exe.write_text(f"""#!{sys.executable}
import json, os, sys, time
with open({str(log)!r}, "a") as fh:
    fh.write(json.dumps({{"argv": sys.argv[1:], "cwd": os.getcwd()}}) + "\\n")
time.sleep({sleep})
sys.stdout.write({text!r})
sys.exit({code})
""")
    exe.chmod(0o755)
    return exe


def calls(exe):
    log = exe.parent / "stub.log"
    return [json.loads(x) for x in log.read_text().splitlines()] if log.exists() else []


def context(out, hook):
    o = json.loads(out)["hookSpecificOutput"]
    assert o["hookEventName"] == hook
    assert "permissionDecision" not in o  # never blocks
    assert len(o["additionalContext"].splitlines()) <= 2
    return o["additionalContext"]


# ------------------------------------------------------------ PostToolUse: auto-registration

def post(tmp, rel, exe, content="page.goto('/')", tool="Write", response=None, env=None, tool_input=None, exists=True):
    path = tmp / rel
    if exists:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content)
    if tool_input is None:
        tool_input = {"file_path": str(path), "content": content}
    if response is None and tool == "Write":
        response = {"filePath": str(path), "type": "create"}
    e = {"ACCEPT_OPTIMIZER_ACCEPT": str(exe)}
    e.update(env or {})
    return run(NEW_TEST, event(tool, tool_input, tmp, hook="PostToolUse", response=response), env=e)


def added(rel="e2e/checkout.spec.ts", iid="checkout", tier="change", kind="scripted"):
    return [{"path": rel, "id": iid, "action": "added", "tier": tier, "kind": kind}]


def test_registers_new_acceptance_test(tmp_path):
    tmp = project(tmp_path)
    exe = stub(tmp_path, added())
    code, out, err = post(tmp, "e2e/checkout.spec.ts", exe)
    assert code == 0, err
    note = context(out, "PostToolUse")
    assert "e2e/checkout.spec.ts" in note and "`checkout`" in note
    assert "tier change" in note and "kind scripted" in note and "accept run" in note
    [c] = calls(exe)
    assert c["argv"] == ["register", "e2e/checkout.spec.ts", "--json"]
    assert os.path.realpath(c["cwd"]) == os.path.realpath(tmp)


@pytest.mark.parametrize("action", ["exists", "not_acceptance"])
def test_silent_when_register_adds_nothing(tmp_path, action):
    tmp = project(tmp_path)
    exe = stub(tmp_path, [{"path": "e2e/checkout.spec.ts", "id": "x", "action": action, "tier": None, "kind": None}])
    assert post(tmp, "e2e/checkout.spec.ts", exe) == (0, "", "")
    assert len(calls(exe)) == 1


@pytest.mark.parametrize("out,code,sleep", [
    ("no accept.json here\n", 2, 0),   # the contract's "no manifest" exit
    ("Traceback ...", 1, 0),           # crashed
    ("not json", 0, 0),                # garbage
    ('{"action": "added"}', 0, 0),     # wrong shape
    (json.dumps(added()), 0, 3),       # too slow (limit set to 1 s below)
])
def test_silent_when_register_fails(tmp_path, out, code, sleep):
    tmp = project(tmp_path)
    exe = stub(tmp_path, out, code=code, sleep=sleep)
    t0 = time.perf_counter()
    assert post(tmp, "e2e/checkout.spec.ts", exe, env={"ACCEPT_OPTIMIZER_HOOK_TIMEOUT": "1"}) == (0, "", "")
    assert time.perf_counter() - t0 < 2.5


def test_silent_without_manifest_and_register_not_called(tmp_path):
    tmp = project(tmp_path, manifest=None)
    exe = stub(tmp_path, added())
    assert post(tmp, "e2e/checkout.spec.ts", exe) == (0, "", "")
    assert calls(exe) == []


def test_silent_when_accept_missing(tmp_path):
    tmp = project(tmp_path)
    assert post(tmp, "e2e/checkout.spec.ts", tmp_path / "nope" / "accept") == (0, "", "")


@pytest.mark.parametrize("rel", ["src/checkout.ts", "README.md", "e2e/fixtures.ts", "docs/guide.md"])
def test_prefilter_skips_ordinary_files(tmp_path, rel):
    tmp = project(tmp_path)
    exe = stub(tmp_path, added())
    assert post(tmp, rel, exe) == (0, "", "")
    assert calls(exe) == []


def test_overwrite_is_not_registered(tmp_path):
    tmp = project(tmp_path)
    exe = stub(tmp_path, added())
    assert post(tmp, "e2e/checkout.spec.ts", exe, response={"type": "update"}) == (0, "", "")
    assert calls(exe) == []


def test_write_without_tool_response_still_registers(tmp_path):
    tmp = project(tmp_path)
    exe = stub(tmp_path, added())
    ev = event("Write", {"file_path": str(tmp / "e2e/checkout.spec.ts"), "content": "x"}, tmp, hook="PostToolUse")
    (tmp / "e2e").mkdir()
    (tmp / "e2e/checkout.spec.ts").write_text("x")
    assert context(run(NEW_TEST, ev, env={"ACCEPT_OPTIMIZER_ACCEPT": str(exe)})[1], "PostToolUse")


def test_edit_that_creates_a_file_registers(tmp_path):
    tmp = project(tmp_path)
    exe = stub(tmp_path, added())
    ti = {"file_path": str(tmp / "e2e/checkout.spec.ts"), "old_string": "", "new_string": "page.goto('/')"}
    assert context(post(tmp, "e2e/checkout.spec.ts", exe, tool="Edit", tool_input=ti)[1], "PostToolUse")
    ti = {"file_path": str(tmp / "e2e/checkout.spec.ts"), "edits": [{"old_string": "", "new_string": "x"}]}
    assert context(post(tmp, "e2e/checkout.spec.ts", exe, tool="MultiEdit", tool_input=ti)[1], "PostToolUse")


def test_edit_of_existing_file_is_not_registered(tmp_path):
    tmp = project(tmp_path)
    exe = stub(tmp_path, added())
    ti = {"file_path": str(tmp / "e2e/checkout.spec.ts"), "old_string": "a", "new_string": "b"}
    assert post(tmp, "e2e/checkout.spec.ts", exe, tool="Edit", tool_input=ti) == (0, "", "")
    assert calls(exe) == []


def test_registers_from_subdirectory_manifest_root(tmp_path):
    tmp = project(tmp_path)
    exe = stub(tmp_path, added("packages/web/e2e/cart.spec.ts", "cart"))
    code, out, _ = post(tmp, "packages/web/e2e/cart.spec.ts", exe)
    assert "`cart`" in context(out, "PostToolUse")
    assert calls(exe)[0]["argv"][1] == "packages/web/e2e/cart.spec.ts"


def test_post_silent_in_strict_mode_and_when_disabled(tmp_path):
    tmp = project(tmp_path)
    exe = stub(tmp_path, added())
    assert post(tmp, "e2e/checkout.spec.ts", exe, env={"ACCEPT_OPTIMIZER_STRICT": "1"}) == (0, "", "")
    assert post(tmp, "e2e/checkout.spec.ts", exe, env={"ACCEPT_OPTIMIZER_HOOKS": "0"}) == (0, "", "")
    assert calls(exe) == []


def test_pre_write_allowed_by_default(tmp_path):
    """Without strict mode the PreToolUse event never denies: the write goes ahead and is registered after."""
    tmp = project(tmp_path)
    ev = event("Write", {"file_path": str(tmp / "e2e/checkout.spec.ts"), "content": "page.goto('/')"}, tmp)
    assert run(NEW_TEST, ev) == (0, "", "")


@pytest.mark.skipif(not has_subcommand("register"), reason="bin/accept has no `register` subcommand yet")
def test_registers_with_real_accept(tmp_path):
    tmp = project(tmp_path)
    subprocess.run(["git", "init", "-q", str(tmp)], check=True)
    code, out, err = post(tmp, "e2e/checkout.spec.ts", ACCEPT_BIN, content="import { test } from '@playwright/test'")
    assert code == 0, err
    note = context(out, "PostToolUse")
    assert "e2e/checkout.spec.ts" in note
    items = json.loads((tmp / "accept.json").read_text())["items"]
    assert any("e2e/checkout.spec.ts" in i["cmd"] for i in items)
    # a second registration of the same file is "exists": silent
    assert post(tmp, "e2e/checkout.spec.ts", ACCEPT_BIN, content="import { test } from '@playwright/test'") == (0, "", "")


# ------------------------------------------------------------ PreToolUse strict mode: deny untracked tests

STRICT = {"ACCEPT_OPTIMIZER_STRICT": "1"}


def write(tmp, rel, content="", cwd=None, env=STRICT):
    return run(NEW_TEST, event("Write", {"file_path": str(tmp / rel), "content": content}, cwd or tmp), env=env)


def denied(out):
    o = json.loads(out)["hookSpecificOutput"]
    assert o["hookEventName"] == "PreToolUse"
    assert o["permissionDecision"] == "deny"
    return o["permissionDecisionReason"]


@pytest.mark.parametrize("rel,content", [
    ("e2e/checkout.spec.ts", "import { test } from '@playwright/test'"),
    ("tests/acceptance/test_orders.py", "def test_x(): pass"),
    ("scripts/e2e-billing.sh", "curl -fsS $BASE_URL/health"),
    ("tests/test_api_live.py", "import os\nURL = os.environ['API_URL']\n"),
    ("acceptance/run.sh", "curl -fsS $BASE_URL/health"),
])
def test_strict_blocks_new_untracked_acceptance_test(tmp_path, rel, content):
    tmp = project(tmp_path)
    code, out, err = write(tmp, rel, content)
    assert code == 0, err
    reason = denied(out)
    assert rel in reason and "accept.json" in reason
    assert len(reason.splitlines()) <= 2
    assert write(tmp, rel, content, env={}) == (0, "", "")  # not strict: allowed


def test_strict_allows_new_test_already_in_manifest(tmp_path):
    tmp = project(tmp_path)
    assert write(tmp, "e2e/login.spec.ts", "page.goto('/')") == (0, "", "")


def test_strict_allows_file_whose_directory_an_item_runs(tmp_path):
    m = json.loads(json.dumps(MANIFEST))
    m["items"].append({"id": "api", "cmd": "pytest -q tests/acceptance", "tier": "change"})
    tmp = project(tmp_path, m)
    assert write(tmp, "tests/acceptance/test_new.py", "def test_x(): pass")[1] == ""


def test_strict_allows_edit_of_existing_file(tmp_path):
    tmp = project(tmp_path)
    (tmp / "e2e").mkdir()
    (tmp / "e2e" / "old.spec.ts").write_text("old")
    assert write(tmp, "e2e/old.spec.ts", "page.goto('/')") == (0, "", "")


def test_strict_ignores_edit_tool(tmp_path):
    tmp = project(tmp_path)
    ev = event("Edit", {"file_path": str(tmp / "e2e/new.spec.ts"), "old_string": "a", "new_string": "b"}, tmp)
    assert run(NEW_TEST, ev, env=STRICT) == (0, "", "")


@pytest.mark.parametrize("rel,content", [
    ("src/utils/format.test.ts", "import { describe } from 'vitest'"),
    ("tests/test_parser.py", "def test_parse(): pass"),
    ("src/checkout.ts", "export const x = 1"),
    ("e2e/README.md", "how to run"),
    ("e2e/lib.sh", "wait_for() { :; }"),
    ("node_modules/x/e2e.spec.ts", "page.goto('/')"),
])
def test_strict_allows_unit_tests_and_non_tests(tmp_path, rel, content):
    tmp = project(tmp_path)
    assert write(tmp, rel, content) == (0, "", "")


def test_strict_allows_when_project_has_no_manifest(tmp_path):
    tmp = project(tmp_path, manifest=None)
    assert write(tmp, "e2e/checkout.spec.ts", "page.goto('/')") == (0, "", "")


def test_strict_manifest_found_from_subdirectory_file(tmp_path):
    tmp = project(tmp_path)
    code, out, _ = write(tmp, "packages/web/e2e/cart.spec.ts", "page.goto('/')", cwd=tmp / "packages")
    assert "packages/web/e2e/cart.spec.ts" in denied(out)


def test_does_not_cross_repository_root(tmp_path):
    (tmp_path / "accept.json").write_text(json.dumps(MANIFEST))
    inner = tmp_path / "other"
    inner.mkdir()
    (inner / ".git").mkdir()
    assert write(inner, "e2e/x.spec.ts", "page.goto('/')") == (0, "", "")
    exe = stub(tmp_path, added())
    assert post(inner, "e2e/x.spec.ts", exe) == (0, "", "")
    assert calls(exe) == []


def test_windows_style_path(tmp_path):
    tmp = project(tmp_path)
    win = str(tmp / "e2e" / "pay.spec.ts").replace("/", "\\")
    code, out, _ = run(NEW_TEST, event("Write", {"file_path": win, "content": ""}, tmp), env=STRICT)
    assert code == 0
    if os.sep == "/":
        # On POSIX the backslashes are normalised, so the rule still applies.
        assert "e2e/pay.spec.ts" in denied(out)


@pytest.mark.parametrize("payload", ["", "not json", "[]", json.dumps({"tool_name": "Write"}),
                                     json.dumps({"tool_name": "Write", "tool_input": {"file_path": 5}}),
                                     json.dumps({"hook_event_name": "PostToolUse", "tool_name": "Write",
                                                 "tool_input": None, "tool_response": "x"}),
                                     json.dumps({"hook_event_name": "PostToolUse", "tool_name": "MultiEdit",
                                                 "tool_input": {"file_path": "/x/e2e/a.spec.ts", "edits": [5]}})])
@pytest.mark.parametrize("env", [{}, STRICT])
def test_fails_open_on_bad_input(payload, env):
    code, out, err = run(NEW_TEST, payload, env=env)
    assert (code, out) == (0, "")


def test_fails_open_on_broken_manifest(tmp_path):
    tmp = project(tmp_path, manifest="{not json")
    assert write(tmp, "e2e/x.spec.ts", "page.goto('/')") == (0, "", "")


def test_can_be_turned_off(tmp_path):
    tmp = project(tmp_path)
    ev = event("Write", {"file_path": str(tmp / "e2e/x.spec.ts"), "content": ""}, tmp)
    assert run(NEW_TEST, ev, env={"ACCEPT_OPTIMIZER_HOOKS": "0", **STRICT}) == (0, "", "")


def test_agrees_with_accept_check(tmp_path):
    """A file strict mode blocks is one `accept check` fails on, and vice versa."""
    tmp = project(tmp_path)
    subprocess.run(["git", "init", "-q", str(tmp)], check=True)
    blocked, allowed = "e2e/checkout.spec.ts", "e2e/login.spec.ts"
    for rel in (blocked, allowed):
        assert (bool(write(tmp, rel, "page.goto('/')")[1]) is (rel == blocked))
        (tmp / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp / rel).write_text("page.goto('/')")
    p = subprocess.run([sys.executable, str(ACCEPT_BIN), "check"], cwd=tmp, capture_output=True, text=True)
    assert p.returncode == 1
    assert blocked in p.stdout and allowed not in p.stdout


def test_name_prefilter_covers_every_name_accept_calls_a_test():
    from importlib.machinery import SourceFileLoader
    from importlib.util import module_from_spec, spec_from_loader

    def load(name, path):
        loader = SourceFileLoader(name, str(path))
        mod = module_from_spec(spec_from_loader(name, loader))
        loader.exec_module(mod)
        return mod
    accept = load("accept_for_hook_test", ACCEPT_BIN)
    hook = load("hook_under_test", NEW_TEST)
    names = ["a.test.ts", "a.spec.mjs", "a.e2e.js", "test_a.py", "a_test.go", "a_test.py", "e2e/run.sh",
             "scripts/smoke.py", "scripts/acceptRun.ts", "tests/acceptance_flow.js", "smoke.sh", "ci/e2e-deploy.bash",
             "src/app.ts", "README.md", "tests/conftest.py", "e2e/run.sh", "acceptance/flows/checkout.bash",
             "smoke/ping.sh", "e2e/lib.sh", "e2e/_common.sh", "e2e/fixtures.ts", "src/e2e_util.go"]
    for n in names:
        if accept.is_test(n):
            assert hook.may_be_test("/abs/proj/" + n), n
    # shell scripts in an acceptance directory are tests whatever their name; helpers and other languages are not
    assert accept.is_test("e2e/run.sh") and accept.is_test("acceptance/flows/checkout.bash")
    assert not accept.is_test("e2e/lib.sh") and not accept.is_test("e2e/_common.sh")
    assert not accept.is_test("e2e/fixtures.ts") and not accept.is_test("src/run.sh")


def test_fails_open_without_bin_accept_or_helper(tmp_path):
    """A hook copied without bin/accept or _hooklib.py next to it stays silent."""
    for with_lib in (False, True):
        hooks = tmp_path / f"plugin{with_lib}" / "hooks"
        hooks.mkdir(parents=True)
        copy = hooks / NEW_TEST.name
        copy.write_text(NEW_TEST.read_text())
        if with_lib:
            (hooks / "_hooklib.py").write_text((HOOKS / "_hooklib.py").read_text())
        (tmp_path / f"proj{with_lib}").mkdir()
        proj = project(tmp_path / f"proj{with_lib}")
        ev = event("Write", {"file_path": str(proj / "e2e/x.spec.ts"), "content": "page.goto('/')"}, proj)
        assert run(copy, ev, env=STRICT) == (0, "", "")
        (proj / "e2e").mkdir()
        (proj / "e2e/x.spec.ts").write_text("x")
        assert run(copy, event("Write", ev["tool_input"], proj, hook="PostToolUse",
                               response={"type": "create"})) == (0, "", "")


# ------------------------------------------------------------ SessionStart

def session(cwd, exe, env=None, source="startup"):
    ev = {"session_id": "abc123", "transcript_path": "/tmp/t.jsonl", "cwd": str(cwd),
          "hook_event_name": "SessionStart", "source": source}
    e = {"ACCEPT_OPTIMIZER_ACCEPT": str(exe)}
    e.update(env or {})
    return run(SESSION, ev, env=e)


def status(state, message="", **kw):
    st = {"state": state, "acceptance_files": 3, "untracked": [], "runs_since_full": None, "days_since_full": None,
          "open_escapes": [], "wired": None, "message": message}
    st.update(kw)
    return st


@pytest.mark.parametrize("st,expect", [
    (status("unplanned", "12 acceptance tests and no accept.json."), ["12 acceptance tests", "accept-setup", "once"]),
    (status("draft", "accept.json is still a draft."), ["still a draft", "accept-setup"]),
    (status("stale", "2 acceptance tests are not in accept.json.", untracked=["e2e/a.spec.ts", "e2e/b.spec.ts"]),
     ["accept register e2e/a.spec.ts e2e/b.spec.ts"]),
    (status("stale", "An escape is unresolved.", open_escapes=["esc-1"]), ["accept learn"]),
    (status("stale", "No full run for 9 days.", days_since_full=9, runs_since_full=40), ["accept run --tier full"]),
    (status("ok", "accept.json is fine but the deploy script does not call accept run.", wired=False), ["accept wire"]),
])
def test_session_start_speaks_when_needed(tmp_path, st, expect):
    tmp = project(tmp_path, manifest=None if st["state"] == "unplanned" else MANIFEST)
    exe = stub(tmp_path, st)
    code, out, err = session(tmp, exe)
    assert code == 0, err
    note = context(out, "SessionStart")
    assert note.startswith("acceptance-optimizer")
    assert st["message"] in note
    for word in expect:
        assert word in note
    assert "unless they ask" in note or "unasked" in note
    [c] = calls(exe)
    assert c["argv"] == ["status", "--json"] and os.path.realpath(c["cwd"]) == os.path.realpath(tmp)


@pytest.mark.parametrize("st", [
    status("none", "No acceptance tests found."),
    status("ok", "All good.", wired=True),
    status("ok", "All good.", wired=None),
    status("ok", "All good."),
    status("unplanned", ""),
    status("stale", "   "),
    status("mystery", "Something new."),
])
def test_session_start_silent_otherwise(tmp_path, st):
    tmp = project(tmp_path)
    assert session(tmp, stub(tmp_path, st)) == (0, "", "")


def test_session_start_ok_but_unwired_speaks_without_a_message(tmp_path):
    tmp = project(tmp_path)
    note = context(session(tmp, stub(tmp_path, status("ok", "", wired=False)))[1], "SessionStart")
    assert "accept wire" in note and "unasked" in note


@pytest.mark.parametrize("st,fix", [
    (status("unplanned", "x", summary="4 acceptance tests, no plan (accept.json).",
            fix="/acceptance-optimizer:accept-setup in Claude Code, or: accept scan && accept plan"), "accept-setup"),
    (status("stale", "x", summary="1 acceptance test is not in accept.json.", fix="accept register e2e/a.spec.ts",
            untracked=["e2e/a.spec.ts"]), "accept register e2e/a.spec.ts"),
    (status("stale", "x", summary="api failed in a full run after selection skipped it.", fix="accept learn",
            open_escapes=["api"]), "accept learn"),
])
def test_session_start_names_the_fix_once(tmp_path, st, fix):
    """The note is the status summary plus one instruction; the command appears once, not in both."""
    tmp = project(tmp_path, manifest=None if st["state"] == "unplanned" else MANIFEST)
    note = context(session(tmp, stub(tmp_path, st))[1], "SessionStart")
    assert note.startswith("acceptance-optimizer: " + st["summary"])
    assert note.count(fix) == 1 and "accept scan" not in note


def test_session_start_once_per_day_per_state_and_message(tmp_path, clean_env):
    tmp = project(tmp_path, manifest=None)
    exe = stub(tmp_path, status("unplanned", "5 acceptance tests and no accept.json."))
    assert context(session(tmp, exe)[1], "SessionStart")
    assert session(tmp, exe, source="resume") == (0, "", "")
    assert session(tmp, exe, source="compact") == (0, "", "")
    assert not (tmp / ".accept").exists()  # never created in a project without a plan
    stamps = list((clean_env / "acceptance-optimizer").glob("hook-stamps-*.json"))
    assert len(stamps) == 1
    # a different message is news
    exe = stub(tmp_path, status("unplanned", "6 acceptance tests and no accept.json."))
    assert context(session(tmp, exe)[1], "SessionStart")
    # a new day shows it again
    data = json.loads(stamps[0].read_text())
    stamps[0].write_text(json.dumps({**data, "day": "2000-01-01"}))
    assert context(session(tmp, exe)[1], "SessionStart")
    # another project is separate
    other = project(tmp_path / "other", manifest=None)
    assert context(session(other, exe)[1], "SessionStart")


def test_session_start_stamp_lives_in_dot_accept_when_present(tmp_path, clean_env):
    tmp = project(tmp_path)
    (tmp / ".accept").mkdir()
    exe = stub(tmp_path, status("stale", "No full run for 9 days."))
    assert context(session(tmp, exe)[1], "SessionStart")
    assert (tmp / ".accept" / "hook-stamps.json").is_file()
    assert not (clean_env / "acceptance-optimizer").exists()
    assert session(tmp, exe) == (0, "", "")


def test_session_start_uses_plugin_data_dir(tmp_path, clean_env):
    tmp = project(tmp_path, manifest=None)
    data = tmp_path / "plugin-data"
    exe = stub(tmp_path, status("unplanned", "5 tests."))
    assert context(session(tmp, exe, env={"CLAUDE_PLUGIN_DATA": str(data)})[1], "SessionStart")
    assert list(data.glob("hook-stamps-*.json"))


def test_session_start_unwritable_stamp_still_speaks(tmp_path):
    tmp = project(tmp_path, manifest=None)
    exe = stub(tmp_path, status("unplanned", "5 tests."))
    blocker = tmp_path / "file"
    blocker.write_text("")
    assert context(session(tmp, exe, env={"CLAUDE_PLUGIN_DATA": str(blocker / "sub")})[1], "SessionStart")


def test_session_start_disabled(tmp_path):
    tmp = project(tmp_path, manifest=None)
    exe = stub(tmp_path, status("unplanned", "5 tests."))
    assert session(tmp, exe, env={"ACCEPT_OPTIMIZER_HOOKS": "off"}) == (0, "", "")
    assert calls(exe) == []


def test_session_start_outside_a_repository_does_not_run_accept(tmp_path):
    (tmp_path / "plain").mkdir()
    exe = stub(tmp_path, status("unplanned", "5 tests."))
    assert session(tmp_path / "plain", exe) == (0, "", "")
    assert calls(exe) == []


def test_session_start_finds_root_from_subdirectory(tmp_path):
    tmp = project(tmp_path)
    (tmp / "pkg" / "web").mkdir(parents=True)
    exe = stub(tmp_path, status("stale", "No full run."))
    assert context(session(tmp / "pkg" / "web", exe)[1], "SessionStart")
    assert os.path.realpath(calls(exe)[0]["cwd"]) == os.path.realpath(tmp)


@pytest.mark.parametrize("out,code", [
    ("Traceback (most recent call last): ...", 1),
    ("usage: accept ... invalid choice: 'status'", 2),
    ("not json", 0),
    ("[1, 2]", 0),
    ('{"state": "unplanned", "message": "x"', 0),
    ("", 0),
])
def test_session_start_fails_open_on_broken_accept(tmp_path, out, code):
    tmp = project(tmp_path)
    assert session(tmp, stub(tmp_path, out, code=code)) == (0, "", "")


def test_session_start_fails_open_when_accept_missing(tmp_path):
    tmp = project(tmp_path)
    assert session(tmp, tmp_path / "missing" / "accept") == (0, "", "")


def test_session_start_times_out_at_two_seconds(tmp_path):
    tmp = project(tmp_path, manifest=None)
    exe = stub(tmp_path, status("unplanned", "5 tests."), sleep=8)
    t0 = time.perf_counter()
    assert session(tmp, exe) == (0, "", "")
    assert time.perf_counter() - t0 < 4


@pytest.mark.parametrize("payload", ["", "garbage", "[]", json.dumps({"cwd": 5}), json.dumps({"cwd": "/nonexistent/x"})])
def test_session_start_fails_open_on_bad_input(tmp_path, payload):
    exe = stub(tmp_path, status("unplanned", "5 tests."))
    (tmp_path / "plain").mkdir()  # an empty event falls back to the process cwd: not a repository here
    assert run(SESSION, payload, env={"ACCEPT_OPTIMIZER_ACCEPT": str(exe)}, cwd=tmp_path / "plain")[:2] == (0, "")


def test_session_start_falls_back_to_project_dir(tmp_path):
    tmp = project(tmp_path / "proj", manifest=None)
    exe = stub(tmp_path, status("unplanned", "5 tests."))
    env = {"ACCEPT_OPTIMIZER_ACCEPT": str(exe), "CLAUDE_PROJECT_DIR": str(tmp)}
    assert context(run(SESSION, "{}", env=env, cwd=tmp_path)[1], "SessionStart")


@pytest.mark.skipif(not has_subcommand("status"), reason="bin/accept has no `status` subcommand yet")
def test_session_start_with_real_accept(tmp_path):
    tmp = project(tmp_path, manifest=None)
    subprocess.run(["git", "init", "-q", str(tmp)], check=True)
    (tmp / "e2e").mkdir()
    (tmp / "e2e" / "checkout.spec.ts").write_text("import { test } from '@playwright/test'\n")
    p = subprocess.run([sys.executable, str(ACCEPT_BIN), "status", "--json"], cwd=tmp, capture_output=True, text=True)
    assert p.returncode == 0
    st = json.loads(p.stdout)
    assert st["state"] == "unplanned"
    code, out, err = session(tmp, ACCEPT_BIN)
    assert code == 0, err
    if st["message"]:
        assert "accept-setup" in context(out, "SessionStart")
    else:
        assert out == ""


# ------------------------------------------------------------ broad run reminder

def bash(tmp, command, env=None, tool="Bash"):
    return run(REMINDER, event(tool, {"command": command, "description": "x"}, tmp), env=env)


@pytest.mark.parametrize("command", [
    "accept run --tier full",
    "scripts/accept run --tier=full",
    "cd app && python3 bin/accept run --tier full --base main",
    "npx playwright test",
    "npx playwright test --project chromium --workers=4",
    "FOO=1 pnpm exec playwright test --reporter=line",
    "npx cypress run",
])
def test_reminds_on_broad_runs(tmp_path, command):
    tmp = project(tmp_path)
    code, out, err = bash(tmp, command)
    assert code == 0, err
    note = context(out, "PreToolUse")
    assert "accept run" in note and "selects by diff" in note


@pytest.mark.parametrize("command", [
    "accept run",
    "accept run --tier gate",
    "accept run --items login",
    "accept run --tier full --dry-run",
    "npx playwright test e2e/login.spec.ts",
    "npx playwright test --grep @smoke",
    "npx playwright test --last-failed",
    "npx cypress run --spec cypress/e2e/a.cy.ts",
    "npm test",
    "pytest -q",
    "git commit -m 'accept run --tier full'",
    "echo \"unterminated",
])
def test_silent_on_narrow_or_unrelated_commands(tmp_path, command):
    tmp = project(tmp_path)
    assert bash(tmp, command) == (0, "", "")


def test_no_full_run_reminder_while_the_plan_is_a_draft(tmp_path):
    """accept-setup runs `accept run --tier full` to measure, while accept.json is still a draft."""
    tmp = project(tmp_path, manifest=dict(MANIFEST, draft=True))
    assert bash(tmp, "accept run --tier full") == (0, "", "")
    assert "selects by diff" in context(bash(tmp, "npx playwright test")[1], "PreToolUse")


def test_without_manifest_points_at_setup_once_a_day(tmp_path):
    tmp = project(tmp_path, manifest=None)
    note = context(bash(tmp, "npx playwright test")[1], "PreToolUse")
    assert "accept-setup" in note and "no accept.json" in note
    assert bash(tmp, "npx playwright test") == (0, "", "")
    assert bash(tmp, "npx cypress run") == (0, "", "")
    assert not (tmp / ".accept").exists()


def test_without_manifest_silent_for_unrelated_and_outside_repo(tmp_path):
    tmp = project(tmp_path, manifest=None)
    assert bash(tmp, "npm test") == (0, "", "")
    assert bash(tmp, "accept run --tier full") == (0, "", "")

def test_without_manifest_silent_outside_repo(tmp_path_factory):
    plain = tmp_path_factory.mktemp("plain")
    assert not any((p / ".git").exists() for p in [plain, *plain.parents])
    assert bash(plain, "npx playwright test") == (0, "", "")


def test_powershell_tool(tmp_path):
    tmp = project(tmp_path)
    assert context(bash(tmp, "npx playwright test", tool="PowerShell")[1], "PreToolUse")


def test_custom_pattern(tmp_path):
    tmp = project(tmp_path)
    env = {"ACCEPT_OPTIMIZER_REMIND_RE": r"npm run test:e2e\b"}
    assert context(bash(tmp, "npm run test:e2e", env=env)[1], "PreToolUse")
    assert bash(tmp, "npm run test:unit", env=env) == (0, "", "")


def test_bad_custom_pattern_fails_open(tmp_path):
    tmp = project(tmp_path)
    assert bash(tmp, "npm run e2e", env={"ACCEPT_OPTIMIZER_REMIND_RE": "("}) == (0, "", "")


def test_reminder_can_be_turned_off(tmp_path):
    tmp = project(tmp_path)
    assert bash(tmp, "npx playwright test", env={"ACCEPT_OPTIMIZER_HOOKS": "0"}) == (0, "", "")


@pytest.mark.parametrize("payload", ["", "garbage", json.dumps({"tool_name": "Bash", "tool_input": None})])
def test_reminder_fails_open_on_bad_input(payload):
    assert run(REMINDER, payload)[:2] == (0, "")


# ------------------------------------------------------------ speed and wiring

def _noop_cases(tmp_path, plain):
    tmp = project(tmp_path)
    exe = stub(tmp_path, status("ok", "", wired=True))
    (tmp / "src").mkdir()
    (tmp / "src" / "app.ts").write_text("x")
    return {
        "pre_write": (NEW_TEST, event("Write", {"file_path": str(tmp / "e2e/x.spec.ts"), "content": "x"}, tmp), {}),
        "post_write": (NEW_TEST, event("Write", {"file_path": str(tmp / "src/app.ts"), "content": "x"}, tmp,
                                       hook="PostToolUse", response={"type": "create"}), {}),
        "bash": (REMINDER, event("Bash", {"command": "npm test"}, tmp), {}),
        "session_outside_repo": (SESSION, {"cwd": str(plain), "hook_event_name": "SessionStart", "source": "startup"}, {}),
        "session_ok_stub": (SESSION, {"cwd": str(tmp), "hook_event_name": "SessionStart", "source": "startup"},
                            {"ACCEPT_OPTIMIZER_ACCEPT": str(exe)}),
    }


@pytest.mark.parametrize("case", ["pre_write", "post_write", "bash", "session_outside_repo", "session_ok_stub"])
def test_hooks_are_fast_on_the_common_path(tmp_path, tmp_path_factory, case):
    script, ev, env = _noop_cases(tmp_path, tmp_path_factory.mktemp("plain"))[case]
    run(script, ev, env=env)  # warm the interpreter cache
    t0 = time.perf_counter()
    for _ in range(5):
        assert run(script, ev, env=env)[:2] == (0, "")
    limit = 0.4 if case == "session_ok_stub" else 0.2  # the stub is a second interpreter start
    assert (time.perf_counter() - t0) / 5 < limit


def test_hooks_json_wiring():
    cfg = json.loads((HOOKS / "hooks.json").read_text())
    assert "description" in cfg
    assert set(cfg["hooks"]) == {"SessionStart", "PreToolUse", "PostToolUse"}
    by_matcher = {(ev, g["matcher"]): g["hooks"] for ev, groups in cfg["hooks"].items() for g in groups}
    assert set(by_matcher) == {("SessionStart", "startup|resume|clear|compact"), ("PreToolUse", "Write"),
                               ("PreToolUse", "Bash|PowerShell"), ("PostToolUse", "Write|Edit|MultiEdit")}
    expected = {("SessionStart", "startup|resume|clear|compact"): SESSION, ("PreToolUse", "Write"): NEW_TEST,
                ("PreToolUse", "Bash|PowerShell"): REMINDER, ("PostToolUse", "Write|Edit|MultiEdit"): NEW_TEST}
    for key, handlers in by_matcher.items():
        [h] = handlers
        assert h["type"] == "command" and h["args"] == []
        assert isinstance(h["timeout"], int) and 1 <= h["timeout"] <= 10
        script = Path(h["command"].replace("${CLAUDE_PLUGIN_ROOT}", str(ROOT)))
        assert script == expected[key]
        assert script.is_file() and os.access(script, os.X_OK)
        assert script.read_text().startswith("#!/usr/bin/env python3")
    # the session hook's own 2 s limit on `accept status` sits inside the handler timeout
    assert by_matcher[("SessionStart", "startup|resume|clear|compact")][0]["timeout"] >= 3


def test_hooks_leave_no_bytecode_in_plugin(tmp_path):
    tmp = project(tmp_path)
    run(SESSION, {"cwd": str(tmp), "hook_event_name": "SessionStart"}, env={"ACCEPT_OPTIMIZER_ACCEPT": "/nonexistent"})
    run(REMINDER, event("Bash", {"command": "npm test"}, tmp))
    run(NEW_TEST, event("Write", {"file_path": str(tmp / "a.ts")}, tmp))
    assert not (HOOKS / "__pycache__").exists()


def test_session_start_silent_when_wiring_declined(tmp_path):
    tmp = project(tmp_path)
    assert session(tmp, stub(tmp_path, status("ok", "", wired=False, wire_declined=True))) == (0, "", "")


def test_session_start_shows_the_eval_notice(tmp_path):
    tmp = project(tmp_path)
    n = {"reason": "score_drop", "summary": "evaluator score fell from 8.2 to 6.9.", "fix": "accept eval"}
    note = context(session(tmp, stub(tmp_path, status("ok", "", wired=True, eval_notice=n)))[1], "SessionStart")
    assert note.startswith("acceptance-optimizer: accept eval: evaluator score fell from 8.2 to 6.9.")
    assert "`accept eval`" in note and "unasked" in note and note.count("\n") == 0
    # alongside another note: both, the eval line last
    tmp2 = project(tmp_path / "two")
    note = context(session(tmp2, stub(tmp_path / "two", status("ok", "", wired=False, eval_notice=n)))[1], "SessionStart")
    assert "accept wire" in note and "Also accept eval: evaluator score fell" in note.splitlines()[0]
    assert session(tmp2, stub(tmp_path / "two", status("ok", "", wired=False, eval_notice=n))) == (0, "", "")  # once a day


def test_strict_deny_reason_is_actionable(tmp_path):
    """Live run (Haiku): after the old reason the model chmod-ed the file it believed was written. The reason now
    says the file was not created, gives the item to add (cmd modelled on a sibling item) and says to retry."""
    tmp = project(tmp_path)
    (tmp / "e2e").mkdir()
    (tmp / "e2e" / "login.spec.ts").write_text("import { test } from '@playwright/test'\n")
    reason = denied(write(tmp, "e2e/checkout.spec.ts", "import { test } from '@playwright/test'")[1])
    assert "NOT created" in reason and "repeat the same Write" in reason
    item = json.loads(reason[reason.index("{"):reason.rindex("}") + 1])
    assert item["id"] == "checkout" and item["cmd"] == "npx playwright test e2e/checkout.spec.ts"
    assert item["tier"] == "change" and item["kind"] == "scripted"
