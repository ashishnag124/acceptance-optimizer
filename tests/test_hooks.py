"""Tests for the Claude Code hook scripts in hooks/.

Each test pipes the PreToolUse JSON documented at
https://code.claude.com/docs/en/hooks (common fields plus tool_name and
tool_input) to the script and checks the exit code and stdout.
"""
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
NEW_TEST = ROOT / "hooks" / "new_acceptance_test.py"
REMINDER = ROOT / "hooks" / "broad_run_reminder.py"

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


def project(tmp_path, manifest=MANIFEST):
    (tmp_path / ".git").mkdir()
    if manifest is not None:
        (tmp_path / "accept.json").write_text(json.dumps(manifest) if isinstance(manifest, dict) else manifest)
    return tmp_path


def event(tool, tool_input, cwd):
    return {
        "session_id": "abc123",
        "transcript_path": "/tmp/transcript.jsonl",
        "cwd": str(cwd),
        "permission_mode": "default",
        "hook_event_name": "PreToolUse",
        "tool_name": tool,
        "tool_input": tool_input,
        "tool_use_id": "toolu_01",
    }


def run(script, payload, env=None):
    data = payload if isinstance(payload, str) else json.dumps(payload)
    e = dict(os.environ)
    e.pop("ACCEPT_OPTIMIZER_HOOKS", None)
    e.pop("ACCEPT_OPTIMIZER_REMIND_RE", None)
    e.update(env or {})
    p = subprocess.run([sys.executable, str(script)], input=data, capture_output=True, text=True, env=e, timeout=10)
    return p.returncode, p.stdout, p.stderr


def write(tmp, rel, content="", cwd=None):
    return run(NEW_TEST, event("Write", {"file_path": str(tmp / rel), "content": content}, cwd or tmp))


def denied(out):
    o = json.loads(out)["hookSpecificOutput"]
    assert o["hookEventName"] == "PreToolUse"
    assert o["permissionDecision"] == "deny"
    return o["permissionDecisionReason"]


# ------------------------------------------------------------ new acceptance test guard

@pytest.mark.parametrize("rel,content", [
    ("e2e/checkout.spec.ts", "import { test } from '@playwright/test'"),
    ("tests/acceptance/test_orders.py", "def test_x(): pass"),
    ("scripts/e2e-billing.sh", "curl -fsS $BASE_URL/health"),
    ("tests/test_api_live.py", "import os\nURL = os.environ['API_URL']\n"),
    ("acceptance/run.sh", "curl -fsS $BASE_URL/health"),
])
def test_blocks_new_untracked_acceptance_test(tmp_path, rel, content):
    tmp = project(tmp_path)
    code, out, err = write(tmp, rel, content)
    assert code == 0, err
    reason = denied(out)
    assert rel in reason and "accept.json" in reason
    assert len(reason.splitlines()) <= 2


def test_allows_new_test_already_in_manifest(tmp_path):
    tmp = project(tmp_path)
    assert write(tmp, "e2e/login.spec.ts", "page.goto('/')") == (0, "", "")


def test_allows_file_whose_directory_an_item_runs(tmp_path):
    m = json.loads(json.dumps(MANIFEST))
    m["items"].append({"id": "api", "cmd": "pytest -q tests/acceptance", "tier": "change"})
    tmp = project(tmp_path, m)
    assert write(tmp, "tests/acceptance/test_new.py", "def test_x(): pass")[1] == ""


def test_allows_edit_of_existing_file(tmp_path):
    tmp = project(tmp_path)
    (tmp / "e2e").mkdir()
    (tmp / "e2e" / "old.spec.ts").write_text("old")
    assert write(tmp, "e2e/old.spec.ts", "page.goto('/')") == (0, "", "")


def test_ignores_edit_tool(tmp_path):
    tmp = project(tmp_path)
    ev = event("Edit", {"file_path": str(tmp / "e2e/new.spec.ts"), "old_string": "a", "new_string": "b"}, tmp)
    assert run(NEW_TEST, ev) == (0, "", "")


@pytest.mark.parametrize("rel,content", [
    ("src/utils/format.test.ts", "import { describe } from 'vitest'"),
    ("tests/test_parser.py", "def test_parse(): pass"),
    ("src/checkout.ts", "export const x = 1"),
    ("e2e/README.md", "how to run"),
    ("e2e/lib.sh", "wait_for() { :; }"),
    ("node_modules/x/e2e.spec.ts", "page.goto('/')"),
])
def test_allows_unit_tests_and_non_tests(tmp_path, rel, content):
    tmp = project(tmp_path)
    assert write(tmp, rel, content) == (0, "", "")


def test_allows_when_project_has_no_manifest(tmp_path):
    tmp = project(tmp_path, manifest=None)
    assert write(tmp, "e2e/checkout.spec.ts", "page.goto('/')") == (0, "", "")


def test_manifest_found_from_subdirectory_file(tmp_path):
    tmp = project(tmp_path)
    code, out, _ = write(tmp, "packages/web/e2e/cart.spec.ts", "page.goto('/')", cwd=tmp / "packages")
    assert "packages/web/e2e/cart.spec.ts" in denied(out)


def test_does_not_cross_repository_root(tmp_path):
    (tmp_path / "accept.json").write_text(json.dumps(MANIFEST))
    inner = tmp_path / "other"
    inner.mkdir()
    (inner / ".git").mkdir()
    assert write(inner, "e2e/x.spec.ts", "page.goto('/')") == (0, "", "")


def test_windows_style_path(tmp_path):
    tmp = project(tmp_path)
    win = str(tmp / "e2e" / "pay.spec.ts").replace("/", "\\")
    code, out, _ = run(NEW_TEST, event("Write", {"file_path": win, "content": ""}, tmp))
    assert code == 0
    if os.sep == "/":
        # On POSIX the backslashes are normalised, so the rule still applies.
        assert "e2e/pay.spec.ts" in denied(out)


@pytest.mark.parametrize("payload", ["", "not json", "[]", json.dumps({"tool_name": "Write"}),
                                     json.dumps({"tool_name": "Write", "tool_input": {"file_path": 5}})])
def test_fails_open_on_bad_input(payload):
    code, out, err = run(NEW_TEST, payload)
    assert (code, out) == (0, "")


def test_fails_open_on_broken_manifest(tmp_path):
    tmp = project(tmp_path, manifest="{not json")
    assert write(tmp, "e2e/x.spec.ts", "page.goto('/')") == (0, "", "")


def test_can_be_turned_off(tmp_path):
    tmp = project(tmp_path)
    ev = event("Write", {"file_path": str(tmp / "e2e/x.spec.ts"), "content": ""}, tmp)
    assert run(NEW_TEST, ev, env={"ACCEPT_OPTIMIZER_HOOKS": "0"}) == (0, "", "")


def test_agrees_with_accept_check(tmp_path):
    """A file the hook blocks is one `accept check` fails on, and vice versa."""
    tmp = project(tmp_path)
    subprocess.run(["git", "init", "-q", str(tmp)], check=True)
    blocked, allowed = "e2e/checkout.spec.ts", "e2e/login.spec.ts"
    for rel in (blocked, allowed):
        assert (bool(write(tmp, rel, "page.goto('/')")[1]) is (rel == blocked))
        (tmp / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp / rel).write_text("page.goto('/')")
    p = subprocess.run([sys.executable, str(ROOT / "bin" / "accept"), "check"], cwd=tmp, capture_output=True, text=True)
    assert p.returncode == 1
    assert blocked in p.stdout and allowed not in p.stdout


# ------------------------------------------------------------ broad run reminder

def bash(tmp, command, env=None, tool="Bash"):
    return run(REMINDER, event(tool, {"command": command, "description": "x"}, tmp), env=env)


def context(out):
    o = json.loads(out)["hookSpecificOutput"]
    assert o["hookEventName"] == "PreToolUse"
    assert "permissionDecision" not in o  # never blocks
    assert len(o["additionalContext"].splitlines()) <= 2
    return o["additionalContext"]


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
    assert "accept run" in context(out)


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


def test_silent_without_manifest(tmp_path):
    tmp = project(tmp_path, manifest=None)
    assert bash(tmp, "npx playwright test") == (0, "", "")


def test_powershell_tool(tmp_path):
    tmp = project(tmp_path)
    assert context(bash(tmp, "npx playwright test", tool="PowerShell")[1])


def test_custom_pattern(tmp_path):
    tmp = project(tmp_path)
    env = {"ACCEPT_OPTIMIZER_REMIND_RE": r"npm run test:e2e\b"}
    assert context(bash(tmp, "npm run test:e2e", env=env)[1])
    assert bash(tmp, "npm run test:unit", env=env) == (0, "", "")


def test_bad_custom_pattern_fails_open(tmp_path):
    tmp = project(tmp_path)
    assert bash(tmp, "npm run e2e", env={"ACCEPT_OPTIMIZER_REMIND_RE": "("}) == (0, "", "")


@pytest.mark.parametrize("payload", ["", "garbage", json.dumps({"tool_name": "Bash", "tool_input": None})])
def test_reminder_fails_open_on_bad_input(payload):
    assert run(REMINDER, payload)[:2] == (0, "")


# ------------------------------------------------------------ speed and wiring

@pytest.mark.parametrize("script", [NEW_TEST, REMINDER])
def test_hooks_are_fast(tmp_path, script):
    tmp = project(tmp_path)
    ev = (event("Write", {"file_path": str(tmp / "e2e/x.spec.ts"), "content": "page.goto('/')"}, tmp)
          if script == NEW_TEST else event("Bash", {"command": "npx playwright test"}, tmp))
    run(script, ev)  # warm the interpreter cache
    t0 = time.perf_counter()
    for _ in range(5):
        run(script, ev)
    assert (time.perf_counter() - t0) / 5 < 0.2


def test_hooks_json_wiring():
    cfg = json.loads((ROOT / "hooks" / "hooks.json").read_text())
    groups = cfg["hooks"]["PreToolUse"]
    by_matcher = {g["matcher"]: g["hooks"] for g in groups}
    assert set(by_matcher) == {"Write", "Bash|PowerShell"}
    for handlers in by_matcher.values():
        for h in handlers:
            assert h["type"] == "command"
            script = h["command"].replace("${CLAUDE_PLUGIN_ROOT}", str(ROOT))
            assert Path(script).is_file() and os.access(script, os.X_OK)
            assert Path(script).read_text().startswith("#!/usr/bin/env python3")


def test_name_prefilter_covers_every_name_accept_calls_a_test():
    from importlib.machinery import SourceFileLoader
    from importlib.util import module_from_spec, spec_from_loader
    def load(name, path):
        loader = SourceFileLoader(name, str(path))
        mod = module_from_spec(spec_from_loader(name, loader))
        loader.exec_module(mod)
        return mod
    accept = load("accept_for_hook_test", ROOT / "bin" / "accept")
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


def test_fails_open_without_bin_accept(tmp_path):
    hooks = tmp_path / "plugin" / "hooks"
    hooks.mkdir(parents=True)
    copy = hooks / NEW_TEST.name
    copy.write_text(NEW_TEST.read_text())
    (tmp_path / "proj").mkdir()
    proj = project(tmp_path / "proj")
    ev = event("Write", {"file_path": str(proj / "e2e/x.spec.ts"), "content": "page.goto('/')"}, proj)
    assert run(copy, ev) == (0, "", "")
