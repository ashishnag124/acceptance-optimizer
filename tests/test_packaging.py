"""Tests for the plugin manifests, the skill, templates and install.sh."""
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SH = shutil.which("dash") or "sh"  # run shell scripts under a strict POSIX shell when available


# ------------------------------------------------------------ manifests

def test_plugin_manifest():
    m = json.loads((ROOT / ".claude-plugin" / "plugin.json").read_text())
    assert re.fullmatch(r"[a-z0-9]+(-[a-z0-9]+)*", m["name"])
    assert m["version"] and m["description"] and m["author"]["name"]
    # Component directories are found by default location; nothing to point at.
    for key in ("commands", "agents", "skills", "hooks"):
        assert key not in m


def test_marketplace_lists_this_repo_as_the_plugin():
    mk = json.loads((ROOT / ".claude-plugin" / "marketplace.json").read_text())
    plugin = json.loads((ROOT / ".claude-plugin" / "plugin.json").read_text())
    assert mk["name"] and mk["owner"]["name"]
    [entry] = mk["plugins"]
    assert entry["name"] == plugin["name"]  # entry name and manifest name must match
    assert entry["source"] == "./"


@pytest.mark.skipif(not shutil.which("claude"), reason="claude CLI not installed")
def test_claude_plugin_validate():
    p = subprocess.run(["claude", "plugin", "validate", str(ROOT)], capture_output=True, text=True, timeout=120)
    assert p.returncode == 0, p.stdout + p.stderr
    assert "Validation passed" in p.stdout


def test_license_is_mit():
    assert (ROOT / "LICENSE").read_text().startswith("MIT License")


# ------------------------------------------------------------ skill

def skill():
    text = (ROOT / "skills" / "acceptance" / "SKILL.md").read_text()
    m = re.match(r"---\n(.*?)\n---\n", text, re.S)
    assert m, "SKILL.md must start with frontmatter"
    fields = dict(line.split(":", 1) for line in m.group(1).splitlines())
    return text, {k.strip(): v.strip() for k, v in fields.items()}


def test_skill_frontmatter_is_portable():
    text, fm = skill()
    assert set(fm) == {"name", "description"}
    assert fm["name"] == "acceptance"
    assert len(fm["description"]) <= 1024


def test_skill_is_short_and_frugal_rules_come_first():
    text, _ = skill()
    assert len(text.splitlines()) < 500
    headings = re.findall(r"^## (.+)$", text, re.M)
    assert headings[0].lower().startswith("token rules")
    assert "acceptance-evaluator" in text and "accept eval" in text


# ------------------------------------------------------------ templates

def test_workflow_template():
    yaml = pytest.importorskip("yaml")
    wf = yaml.safe_load((ROOT / "templates" / "github" / "accept.yml").read_text())
    on = wf.get("on", wf.get(True))  # PyYAML reads a bare `on` key as True
    assert "pull_request" in on and "schedule" in on
    assert "paths" not in (on["pull_request"] or {})  # path-filtered required checks stay Pending
    runs = {name: " ".join(s.get("run", "") for s in job["steps"]) for name, job in wf["jobs"].items()}
    assert "accept check" in runs["check"]
    assert "accept run --tier gate" in runs["gate"]
    assert "accept run --tier scheduled" in runs["scheduled"]
    assert "accept eval" in runs["eval"] and "--min-score" in runs["eval"] and "GITHUB_STEP_SUMMARY" in runs["eval"]


def git(cwd, *args):
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True,
                   env=dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t", GIT_COMMITTER_NAME="t",
                            GIT_COMMITTER_EMAIL="t@t"))


@pytest.fixture
def target(tmp_path):
    r = tmp_path / "target"
    r.mkdir()
    git(r, "init", "-q")
    (r / "src").mkdir()
    (r / "src" / "app.py").write_text("x = 1\n")
    return r


def install(target, *args):
    p = subprocess.run([SH, str(ROOT / "install.sh"), *args, str(target)], capture_output=True, text=True)
    return p.returncode, p.stdout + p.stderr


def test_pre_push_hook_runs_accept_check(target):
    assert install(target, "--hook")[0] == 0
    hook = target / ".git" / "hooks" / "pre-push"
    assert os.access(hook, os.X_OK)
    # No accept.json yet: nothing to check, push allowed.
    assert subprocess.run([SH, str(hook)], cwd=target, capture_output=True).returncode == 0
    (target / "accept.json").write_text(json.dumps({"version": 1, "settings": {}, "items": []}))
    assert subprocess.run([SH, str(hook)], cwd=target, capture_output=True).returncode == 0
    (target / "e2e").mkdir()
    (target / "e2e" / "checkout.spec.ts").write_text("page.goto('/')")
    p = subprocess.run([SH, str(hook)], cwd=target, capture_output=True, text=True)
    assert p.returncode == 1
    assert "e2e/checkout.spec.ts" in p.stdout


def test_pre_push_hook_skips_when_accept_missing(target):
    shutil.copy(ROOT / "templates" / "pre-push", target / "pre-push")
    (target / "accept.json").write_text("{}")
    p = subprocess.run([SH, "pre-push"], cwd=target, capture_output=True, text=True,
                       env=dict(os.environ, PATH="/usr/bin:/bin"))
    assert p.returncode == 0 and "accept not found" in p.stderr


# ------------------------------------------------------------ install.sh

def test_install_copies_cli_and_is_idempotent(target):
    code, out = install(target)
    assert code == 0, out
    accept = target / "scripts" / "accept"
    assert os.access(accept, os.X_OK)
    assert accept.read_bytes() == (ROOT / "bin" / "accept").read_bytes()
    if (ROOT / "bin" / "accept-eval").exists():
        assert (target / "scripts" / "accept-eval").read_bytes() == (ROOT / "bin" / "accept-eval").read_bytes()
        # `accept eval` finds accept-eval beside the copied accept.
        p = subprocess.run([sys.executable, str(accept), "eval", "--json"], cwd=target, capture_output=True, text=True)
        assert p.returncode == 0 and "score" in json.loads(p.stdout), p.stderr
        assert not (target / "scripts" / "__pycache__").exists()   # nothing written next to the CLI
    # The copied CLI runs in the target target.
    p = subprocess.run([sys.executable, str(accept), "scan"], cwd=target, capture_output=True, text=True)
    assert p.returncode == 0, p.stderr
    code, out = install(target)
    assert code == 0 and "installed" not in out and "unchanged  scripts/accept" in out


def test_install_all_options(target):
    code, out = install(target, "--all", "--skill", ".agents/skills")
    assert code == 0, out
    assert (target / ".github" / "workflows" / "accept.yml").is_file()
    assert (target / ".git" / "hooks" / "pre-push").is_file()
    assert (target / ".agents" / "skills" / "acceptance" / "SKILL.md").read_text() == \
        (ROOT / "skills" / "acceptance" / "SKILL.md").read_text()
    agents = (target / "AGENTS.md").read_text()
    assert agents.count("## Acceptance testing") == 1
    snapshot = {p: p.read_bytes() for p in target.rglob("*") if p.is_file() and ".git/objects" not in str(p)}
    code, out = install(target, "--all", "--skill", ".agents/skills")
    assert code == 0 and "installed" not in out and "appended" not in out
    assert {p: p.read_bytes() for p in snapshot} == snapshot


def test_install_never_overwrites_without_force(target):
    (target / "scripts").mkdir()
    (target / "scripts" / "accept").write_text("# my own script\n")
    (target / ".github" / "workflows").mkdir(parents=True)
    (target / ".github" / "workflows" / "accept.yml").write_text("name: mine\n")
    code, out = install(target, "--workflow")
    assert code == 1
    assert "skipped    scripts/accept" in out and "skipped    .github/workflows/accept.yml" in out
    assert (target / "scripts" / "accept").read_text() == "# my own script\n"
    assert (target / ".github" / "workflows" / "accept.yml").read_text() == "name: mine\n"
    code, out = install(target, "--workflow", "--force")
    assert code == 0 and "replaced   scripts/accept" in out
    assert (target / "scripts" / "accept").read_bytes() == (ROOT / "bin" / "accept").read_bytes()


def test_install_custom_bin_dir_rewrites_templates(target):
    code, out = install(target, "--bin-dir", "tools", "--workflow", "--hook")
    assert code == 0, out
    assert (target / "tools" / "accept").is_file()
    wf = (target / ".github" / "workflows" / "accept.yml").read_text()
    assert "tools/accept check" in wf and "scripts/accept" not in wf
    assert "tools/accept" in (target / ".git" / "hooks" / "pre-push").read_text()


def test_install_hook_outside_git_repo(tmp_path):
    code, out = install(tmp_path, "--hook")
    assert code == 1 and "not a git repository" in out
    assert (tmp_path / "scripts" / "accept").is_file()


def test_install_rejects_unknown_option(target):
    assert install(target, "--bogus")[0] == 2


def test_readme_documents_every_cli_option():
    readme = (ROOT / "README.md").read_text()
    for cmd in (["bin/accept", "run"], ["bin/accept", "select"], ["bin/accept", "plan"], ["bin/accept-eval"]):
        p = subprocess.run([sys.executable, str(ROOT / cmd[0]), *cmd[1:], "--help"], capture_output=True, text=True)
        opts = set(re.findall(r"(--[a-z][a-z-]+)", p.stdout)) - {"--help"}
        assert opts, p.stderr
        missing = sorted(o for o in opts if f"`{o}" not in readme)
        assert not missing, f"{' '.join(cmd)}: options not in README.md: {missing}"
