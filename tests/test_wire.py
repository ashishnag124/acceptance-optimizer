"""Tests for bin/accept-wire: finding the old suite invocation, dry run, apply, idempotence, undo."""
import json
import subprocess
import sys
from pathlib import Path

import pytest

WIRE = Path(__file__).resolve().parent.parent / "bin" / "accept-wire"
SHELL_ACC = '"$(git rev-parse --show-toplevel)/scripts/accept"'
ITEMS = [{"id": "unit", "cmd": "npx vitest run", "tier": "gate", "kind": "scripted"},
         {"id": "smoke", "cmd": "bash e2e/smoke.sh", "tier": "smoke", "kind": "scripted"},
         {"id": "api", "cmd": "bash e2e/api.sh", "tier": "change", "kind": "scripted", "paths": ["src/**"]},
         {"id": "ui", "cmd": "npx playwright test e2e/ui.spec.ts", "tier": "change", "kind": "scripted"}]
PACKAGE = """{
  "name": "demo",
  "scripts": {
    "test": "vitest run",
    "test:e2e": "playwright test",
    "deploy": "npm run build && npm run test:e2e && wrangler deploy",
    "release": "npx playwright test --grep @slow && wrangler deploy",
    "lint": "eslint ."
  }
}
"""
WORKFLOW = """name: ci
on: [push]
jobs:
  test:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - run: npm ci
      - run: npx playwright test
  deploy-production:
    runs-on: ubuntu-latest
    environment: production
    steps:
      - run: |
          npm ci
          npm run test:e2e
          wrangler deploy
"""


def wire(repo, *args):
    p = subprocess.run([sys.executable, str(WIRE), *args], cwd=repo.path, env=repo.env, capture_output=True, text=True,
                       timeout=60)
    return p


def plan(repo, *args):
    p = wire(repo, "--json", *args)
    assert p.returncode in (0, 1), p.stderr
    return json.loads(p.stdout)


def snapshot(repo):
    return {str(f.relative_to(repo.path)): f.read_bytes() for f in repo.path.rglob("*")
            if f.is_file() and ".git/objects" not in f.as_posix() and "/.git/logs" not in f.as_posix()}


@pytest.fixture
def proj(repo):
    repo.manifest(ITEMS)
    repo.write("e2e/smoke.sh", "curl \"$URL\"\n")
    repo.write("e2e/api.sh", "curl \"$URL/api\"\n")
    repo.write("e2e/ui.spec.ts", "test('x', () => {})\n")
    repo.write("scripts/deploy.sh", "#!/bin/bash\nset -e\nnpm run build\nbash e2e/smoke.sh\nbash e2e/api.sh\nwrangler deploy\n",
               mode=0o755)
    repo.write("scripts/promote-prod.sh", "#!/bin/sh\nset -e\nnpm run test:e2e\nwrangler deploy --env production\n")
    repo.write("package.json", PACKAGE)
    repo.write("Makefile", "e2e:\n\tbash e2e/smoke.sh\n\tbash e2e/api.sh\n\ndeploy: build\n\t@$(MAKE) e2e\n\twrangler deploy\n")
    repo.write(".github/workflows/ci.yml", WORKFLOW)
    repo.commit("init")
    return repo


def test_detects_suite_in_shell_package_make_and_workflow(proj):
    r = plan(proj)
    by = {(e["file"], e["line"]): e for e in r["edits"]}
    assert set(by) == {("scripts/deploy.sh", 4), ("scripts/promote-prod.sh", 3), ("package.json", 6),
                       ("Makefile", 6), (".github/workflows/ci.yml", 9), (".github/workflows/ci.yml", 16)}
    assert by[("scripts/promote-prod.sh", 3)]["tier"] == "full"            # promotion path
    assert by[(".github/workflows/ci.yml", 16)]["tier"] == "full"          # job with environment: production
    assert by[("scripts/deploy.sh", 4)]["tier"] == "changed"
    d = r["diff"]
    assert f"-bash e2e/smoke.sh\n-bash e2e/api.sh\n+{SHELL_ACC} run\n" in d
    assert '+    "deploy": "npm run build && scripts/accept run && wrangler deploy",' in d
    assert "+\t@scripts/accept run\n" in d
    assert "+      - run: python3 scripts/accept run\n" in d
    assert "+          python3 scripts/accept run --tier full\n" in d
    assert {i["file"] for i in r["install"]} >= {"scripts/accept", "scripts/accept-eval", "scripts/accept-wire", ".git/hooks/pre-push",
                                                 ".github/workflows/accept.yml"}


def test_unclear_candidates_are_listed_not_edited(proj):
    r = plan(proj)
    assert [(x["file"], x["line"]) for x in r["review"]] == [("package.json", 7)]   # playwright --grep: a filter
    changed = "".join(l for l in r["diff"].splitlines(True) if l[:1] in "+-" and l[:3] not in ("+++", "---"))
    assert '"release"' not in changed
    assert not any(e["file"] == "package.json" and e["line"] == 7 for e in r["edits"])
    # the alias definition itself (test:e2e) and the Makefile e2e target stay as they are
    assert '"test:e2e": "playwright test"' not in changed and "\tbash e2e/smoke.sh" not in changed


def test_single_item_call_is_review_only(repo):
    repo.manifest(ITEMS)
    repo.write("e2e/smoke.sh", "true\n")
    repo.write("deploy.sh", "#!/bin/sh\nwrangler deploy\nbash e2e/smoke.sh\n")
    repo.commit()
    r = plan(repo)
    assert r["edits"] == [] and r["review"][0]["file"] == "deploy.sh"
    assert "one acceptance item" in r["review"][0]["why"]


def test_dry_run_changes_nothing(proj):
    before = snapshot(proj)
    p = wire(proj)
    assert p.returncode == 0 and "dry run: nothing changed" in p.stdout
    assert snapshot(proj) == before


def test_apply_edits_records_and_is_idempotent(proj):
    p = wire(proj, "--apply")
    assert p.returncode == 0, p.stdout + p.stderr
    assert (proj.path / "scripts/deploy.sh").read_text().splitlines()[3] == f"{SHELL_ACC} run"
    assert (proj.path / "scripts/deploy.sh").stat().st_mode & 0o777 == 0o755        # mode kept
    assert (proj.path / "scripts/promote-prod.sh").stat().st_mode & 0o777 == 0o644
    assert (proj.path / "scripts/accept").stat().st_mode & 0o111
    assert "accept check" in (proj.path / ".git/hooks/pre-push").read_text()
    rec = json.loads((proj.path / ".accept/wire.json").read_text())
    assert rec["version"] == 1 and rec["applied_at"]
    assert {e["file"] for e in rec["edits"]} == {"scripts/deploy.sh", "scripts/promote-prod.sh", "package.json", "Makefile",
                                                 ".github/workflows/ci.yml"}
    assert all({"file", "before_sha", "after_sha", "backup"} <= set(e) for e in rec["edits"])
    assert ".git/hooks/pre-push" in [i["file"] for i in rec["installed"]]
    after = snapshot(proj)
    p = wire(proj, "--apply")
    assert p.returncode == 0 and "nothing to do" in p.stdout
    assert snapshot(proj) == after
    assert plan(proj)["edits"] == []


def test_undo_restores_byte_for_byte(proj):
    proj.write("scripts/crlf-deploy.sh", "#!/bin/sh\r\nnpx playwright test\r\nwrangler deploy\r\n")
    proj.commit("crlf")
    before = snapshot(proj)
    assert wire(proj, "--apply").returncode == 0
    assert (proj.path / "scripts/crlf-deploy.sh").read_bytes() == f"#!/bin/sh\r\n{SHELL_ACC} run\r\nwrangler deploy\r\n".encode()
    p = wire(proj, "--undo")
    assert p.returncode == 0 and "undone" in p.stdout, p.stdout
    assert snapshot(proj) == before
    assert not (proj.path / ".git/hooks/pre-push").exists()
    assert wire(proj, "--undo").stdout.strip() == "nothing to undo."


def test_undo_refuses_files_modified_since(proj):
    wire(proj, "--apply")
    f = proj.path / "scripts/deploy.sh"
    f.write_text(f.read_text() + "echo later\n")
    p = wire(proj, "--undo")
    assert p.returncode == 1
    assert "refused  scripts/deploy.sh" in p.stdout
    assert f.read_text().endswith("echo later\n")                        # left alone
    assert (proj.path / "package.json").read_text() == PACKAGE           # others restored
    rec = json.loads((proj.path / ".accept/wire.json").read_text())
    assert [e["file"] for e in rec["edits"]] == ["scripts/deploy.sh"]
    assert wire(proj, "--undo", "--force").returncode == 0
    assert "bash e2e/smoke.sh" in f.read_text()


def test_apply_refuses_uncommitted_target_unless_forced(proj):
    (proj.path / "Makefile").write_text((proj.path / "Makefile").read_text() + "\n# local edit\n")
    before = snapshot(proj)
    p = wire(proj, "--apply")
    assert p.returncode == 1 and "uncommitted changes in Makefile" in p.stdout
    assert snapshot(proj) == before
    assert wire(proj, "--apply", "--force").returncode == 0
    assert "scripts/accept run" in (proj.path / "Makefile").read_text()


def test_foreign_pre_push_hook_is_not_clobbered(proj):
    hook = proj.path / ".git/hooks/pre-push"
    hook.write_text("#!/bin/sh\necho mine\n")
    r = plan(proj)
    assert ".git/hooks/pre-push" not in [i["file"] for i in r["install"]]
    assert any("pre-push" in n and "not ours" in n for n in r["notes"])
    wire(proj, "--apply")
    assert hook.read_text() == "#!/bin/sh\necho mine\n"
    wire(proj, "--undo")
    assert hook.read_text() == "#!/bin/sh\necho mine\n"


def test_existing_cli_copy_and_workflow_are_reused(proj):
    proj.write("scripts/accept", (WIRE.parent / "accept").read_text(), mode=0o755)
    proj.write(".github/workflows/accept.yml", "jobs: {check: {steps: [{run: python3 scripts/accept check}]}}\n")
    proj.commit("cli")
    r = plan(proj)
    assert not {"scripts/accept", "scripts/accept-eval", ".github/workflows/accept.yml"} & {i["file"] for i in r["install"]}
    assert "+      - run: accept run\n" in plan(proj, "--accept", "accept")["diff"]


def test_gate_is_optional(repo):
    repo.manifest(ITEMS)
    repo.write("scripts/release.sh", "#!/bin/sh\nset -e\n  wrangler deploy\n")
    repo.commit()
    r = plan(repo)
    assert r["edits"] == [] and r["gate"] and "--gate" in " ".join(r["notes"])
    r = plan(repo, "--gate")
    assert f"+  {SHELL_ACC} gate\n" in r["diff"]


def test_needs_a_manifest(repo):
    repo.commit()
    p = wire(repo)
    assert p.returncode == 2 and "accept plan" in p.stderr


def test_no_recursion_when_an_item_runs_the_deploy_script(repo):
    repo.manifest(ITEMS + [{"id": "dep", "cmd": "bash scripts/deploy-check.sh", "tier": "full"}])
    repo.write("e2e/smoke.sh", "true\n")
    repo.write("e2e/api.sh", "true\n")
    repo.write("scripts/deploy-check.sh", "#!/bin/sh\nbash e2e/smoke.sh && bash e2e/api.sh\n")
    repo.commit()
    r = plan(repo)
    assert r["edits"] == [] and "call itself" in r["review"][0]["why"]


def test_apply_ignores_dot_accept_and_undo_restores_gitignore(proj):
    # no .gitignore: one is installed, and undo removes it
    r = plan(proj)
    assert ".gitignore" in {i["file"] for i in r["install"]}
    assert wire(proj, "--apply").returncode == 0
    assert (proj.path / ".gitignore").read_text() == ".accept/\n"
    assert proj.git("status", "--porcelain", "--", ".accept") == ""
    assert wire(proj, "--undo").returncode == 0 and not (proj.path / ".gitignore").exists()
    # an existing .gitignore without .accept/ gets one line appended; undo restores it byte for byte
    proj.write(".gitignore", "node_modules")
    proj.commit("gi")
    r = plan(proj)
    assert any(e["file"] == ".gitignore" and e["line"] == 2 for e in r["edits"])
    assert wire(proj, "--apply").returncode == 0
    assert (proj.path / ".gitignore").read_text() == "node_modules\n.accept/\n"
    assert wire(proj, "--undo").returncode == 0 and (proj.path / ".gitignore").read_text() == "node_modules"
    # already ignored: no change
    proj.write(".gitignore", "/.accept\n")
    proj.commit("gi2")
    r = plan(proj)
    assert not any(e["file"] == ".gitignore" for e in r["edits"]) and ".gitignore" not in {i["file"] for i in r["install"]}


def test_in_repo_copy_without_templates_says_so(proj, tmp_path):
    copy = tmp_path / "copy" / "scripts"
    copy.mkdir(parents=True)
    (copy / "accept-wire").write_text(WIRE.read_text())
    p = subprocess.run([sys.executable, str(copy / "accept-wire"), "--json"], cwd=proj.path, env=proj.env,
                       capture_output=True, text=True, timeout=60)
    r = json.loads(p.stdout)
    assert any("no templates next to this accept-wire" in n for n in r["notes"])
    assert not {".git/hooks/pre-push", ".github/workflows/accept.yml"} & {i["file"] for i in r["install"]}


def test_decline_records_in_manifest_and_silences_status(proj):
    accept = WIRE.parent / "accept"
    def st():
        return json.loads(subprocess.run([sys.executable, str(accept), "status", "--json"], cwd=proj.path, env=proj.env,
                                         capture_output=True, text=True).stdout)
    before = snapshot(proj)
    assert st()["wired"] is False and st()["wire_declined"] is False
    p = wire(proj, "--decline")
    assert p.returncode == 0 and "declined" in p.stdout and "--undecline" in p.stdout
    m = json.loads((proj.path / "accept.json").read_text())
    assert m["settings"]["wire"] == "declined" and [i["id"] for i in m["items"]] == [i["id"] for i in ITEMS]
    after = snapshot(proj)
    # nothing in the deploy path; .accept/ (local run state) is ignored, as --apply would
    assert {k for k in after if after[k] != before.get(k)} == {"accept.json", ".gitignore"}
    assert after[".gitignore"] == b".accept/\n" and not (proj.path / ".accept").exists()
    got = st()
    assert got["wired"] is False and got["wire_declined"] is True
    assert wire(proj, "--decline").stdout.startswith("accept wire: already declined")
    assert "settings.wire" in " ".join(plan(proj)["notes"])          # a later dry run says so
    p = wire(proj, "--undecline", "--json")
    assert p.returncode == 0 and json.loads(p.stdout)["changed"] is True
    assert "wire" not in json.loads((proj.path / "accept.json").read_text())["settings"]
    assert st()["wire_declined"] is False
    assert wire(proj, "--undecline").stdout.strip() == "accept wire: nothing to undecline."


def test_decline_needs_a_manifest_and_excludes_apply(repo):
    repo.commit()
    assert wire(repo, "--decline").returncode == 2
    repo.manifest(ITEMS)
    p = wire(repo, "--decline", "--apply")
    assert p.returncode == 2 and "not allowed with" in p.stderr
