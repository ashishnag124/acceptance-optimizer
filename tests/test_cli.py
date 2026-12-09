import json
import re
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

from conftest import ACCEPT

ITEM_FIELDS = {"id", "outcome", "s", "usd", "why", "tier", "kind", "tokens_in", "tokens_out", "log_bytes", "reason"}
RUN_FIELDS = {"ts", "tier", "wall_s", "usd", "items", "tokens_in", "tokens_out", "summary_bytes",
              "skipped_by_selection", "changed_files", "git_head"}


def item(iid, cmd="true", tier="change", **kw):
    return {"id": iid, "cmd": cmd, "tier": tier, **kw}


def by_id(record):
    return {r["id"]: r for r in record["items"]}


# ---------------------------------------------------------------- scan / plan

def seed_project(repo):
    repo.write("package.json", json.dumps({"devDependencies": {"vitest": "1", "@playwright/test": "1"},
                                           "scripts": {"deploy": "wrangler deploy"}}))
    repo.write("tsconfig.json", "{}")
    repo.write("src/api/routes.ts", "app.get('/health', h)\napp.post('/orders', h)\n")
    repo.write("src/mcp/server.ts", "server.tool('search_docs', x)\nserver.tool('create_order', y)\n")
    repo.write("src/acceptInvite.ts", "export const a = 1\n")
    repo.write("src/smoke-detector.ts", "export const b = 1\n")
    repo.write("src/a.test.ts", "it('works', () => {})\ntest('x', () => {})\n")
    repo.write("tests/db.test.ts", "const u = process.env.DATABASE_URL\nit('db', () => {})\n")
    repo.commit("init")
    for n in range(3):  # co-change history: orders test moves with src/api
        repo.write("src/api/routes.ts", f"app.get('/health', h)\napp.post('/orders', h)\n// {n}\n")
        repo.write("e2e/orders.spec.ts", f"import {{ test }} from '@playwright/test'\ntest('o', async ({{page}}) => {{ await page.goto(process.env.BASE_URL + '/orders') }})\n// {n}\n")
        repo.commit(f"orders {n}")
    repo.write("scripts/smoke.sh", "#!/bin/bash\ncurl -sf $BASE_URL/health\n# sleep 500 in a comment does not count\n")
    repo.write("tests/e2e/agent_e2e.sh", "#!/bin/bash\nsleep 90\nclaude --model x -p 'use the search_docs tool' --output-format json\n")
    repo.write("tests/e2e/notes_e2e.sh", "#!/bin/bash\n# we never call claude -p here\necho 'from anthropic docs'\nsleep 1m\n")
    repo.write("e2e/wait.spec.ts", "test('w', async ({page}) => { await page.waitForTimeout(2_000); setTimeout(() => go(), 500) })\n")
    repo.write("tests/e2e/test_py_wait.py", "import time\ndef test_x():\n    time.sleep(3)\n    import os; os.environ['BASE_URL']\n")
    repo.write("deploy.sh", "wrangler deploy\n")
    repo.commit("more")


def test_scan_profile(repo):
    seed_project(repo)
    out = repo.accept("scan")
    assert out.returncode == 0, out.stderr
    p = json.loads((repo.path / ".accept/profile.json").read_text())
    acc = {t["file"]: t for t in p["acceptance"]}
    assert set(acc) == {"e2e/orders.spec.ts", "scripts/smoke.sh", "tests/e2e/agent_e2e.sh", "tests/e2e/notes_e2e.sh",
                        "e2e/wait.spec.ts", "tests/e2e/test_py_wait.py"}
    # source files whose names contain accept/smoke are not tests and stay source dirs
    assert "src/acceptInvite.ts" not in acc and "src/smoke-detector.ts" not in acc
    assert p["unit"]["files"] == 2  # src/a.test.ts, tests/db.test.ts (DATABASE_URL is not a deployment URL)
    assert acc["tests/e2e/agent_e2e.sh"]["llm"] is True
    assert acc["tests/e2e/notes_e2e.sh"]["llm"] is False  # comment and prose do not count
    assert acc["tests/e2e/agent_e2e.sh"]["sleep_s"] == 90
    assert acc["tests/e2e/notes_e2e.sh"]["sleep_s"] == 60
    assert acc["scripts/smoke.sh"]["sleep_s"] == 0
    assert acc["e2e/wait.spec.ts"]["sleep_s"] == 2.5
    assert acc["tests/e2e/test_py_wait.py"]["sleep_s"] == 3  # seconds, not also 3ms via the JS pattern
    assert "src/api/**" in acc["e2e/orders.spec.ts"]["suggested_paths"]
    assert p["surfaces"]["uncovered_tools"] == ["create_order"]
    assert p["deploy"][0]["runs_tests"] is False
    assert "typecheck" in [g["id"] for g in p["gate"]]
    assert "findings (" in out.stdout


def test_scan_skips_root_vendor_only(repo):
    repo.write("src/vendor/limits.py", "PAGE = 10\n")
    repo.write("vendor/github.com/x/y.go", "package y\n")
    repo.write("node_modules/a/e2e/run.sh", "curl x\n")
    repo.commit("init")
    assert repo.accept("scan").returncode == 0
    p = json.loads((repo.path / ".accept/profile.json").read_text())
    assert "src/vendor" in p["source_dirs"] and "vendor/github.com" not in p["source_dirs"]
    assert p["acceptance"] == []


def test_scan_imports_timing_reports(repo):
    repo.write(".gitignore", "test-results/\nplaywright-report/\nreports/\n")
    repo.write("e2e/login.spec.ts", "import { test } from '@playwright/test'\n")
    repo.write("e2e/cart.spec.ts", "import { test } from '@playwright/test'\n")
    repo.write("tests/e2e/test_api.py", "def test_a():\n    pass\n")
    repo.write("scripts/smoke.sh", "curl -sf $BASE_URL\n")
    repo.commit("init")
    repo.write("test-results/junit.xml", """<?xml version="1.0"?>
<testsuites>
 <testsuite name="pytest">
  <testcase classname="tests.e2e.test_api" name="test_a" time="4.5"/>
  <testcase classname="tests.e2e.test_api" name="test_b" time="1.5"/>
 </testsuite>
 <testsuite name="e2e/login.spec.ts" time="9"><testcase classname="login" name="x" time="7.0"/></testsuite>
</testsuites>""")
    pw = {"config": {"rootDir": str(repo.path / "e2e")},
          "suites": [{"title": "cart.spec.ts", "file": "cart.spec.ts", "specs": [
              {"title": "t", "file": "cart.spec.ts", "tests": [{"results": [{"duration": 12000}, {"duration": 3000}]}]}],
              "suites": []}]}
    repo.write("playwright-report/results.json", json.dumps(pw))
    vt = {"testResults": [{"name": "/ci/runner/work/proj/e2e/login.spec.ts", "startTime": 1000, "endTime": 21000,
                           "assertionResults": []}]}
    repo.write("reports/vitest-report.json", json.dumps(vt))
    repo.write("reports/unrelated.json", "{\"hello\": 1}")
    out = repo.accept("scan")
    assert out.returncode == 0, out.stderr
    p = json.loads((repo.path / ".accept/profile.json").read_text())
    d = p["timing"]["durations"]
    assert d["tests/e2e/test_api.py"] == 6.0
    assert d["e2e/cart.spec.ts"] == 15.0
    assert d["e2e/login.spec.ts"] == 20.0  # max across reports (junit 7s, vitest 20s)
    assert len(p["timing"]["reports"]) == 3
    assert "timing: 3 acceptance files measured" in out.stdout
    assert repo.accept("plan").returncode == 0
    m = json.loads((repo.path / "accept.json").read_text())
    items = {i["id"]: i for i in m["items"]}
    assert items["cart"]["budget_s"] == 22  # 1.5 x 15s
    assert items["test_api"]["budget_s"] == 9
    assert "budget_s" not in items["smoke"]


def test_plan_drafts_manifest(repo):
    seed_project(repo)
    repo.accept("scan")
    out = repo.accept("plan")
    assert out.returncode == 0, out.stderr
    m = json.loads((repo.path / "accept.json").read_text())
    items = {i["id"]: i for i in m["items"]}
    assert items["typecheck"]["tier"] == "gate" and items["unit"]["cmd"] == "npx vitest run"
    assert items["agent_e2e"]["kind"] == "eval" and items["agent_e2e"]["max_turns"] == 35
    assert items["smoke"]["tier"] == "smoke"
    assert items["orders"]["cmd"] == "npx playwright test e2e/orders.spec.ts"
    assert m["draft"] is True
    assert (repo.path / ".accept/AGENTS.snippet.md").exists()
    assert repo.accept("plan").returncode == 2  # refuses to overwrite
    assert repo.accept("plan", "--force").returncode == 0


def test_plan_notes_one_big_mixed_script(repo):
    repo.write("pyproject.toml", "[tool.pytest]\n")
    repo.write("e2e/run.sh", "step_a() { sleep 270; curl $BASE_URL; }\nstep_b() { claude -p 'x' --output-format json; }\n")
    repo.commit("init")
    repo.accept("scan")
    out = repo.accept("plan")
    it = {i["id"]: i for i in json.loads((repo.path / "accept.json").read_text())["items"]}["run"]
    assert it["tier"] == "scheduled" and it["kind"] == "eval"
    notes = " ".join(it["review"])
    assert "Split it into one item per step" in notes
    assert "full tier" not in notes   # it is scheduled, so a "runs only in the full tier" note would be wrong


# ---------------------------------------------------------------- select

def select_repo(repo):
    repo.manifest([item("lint", tier="gate"), item("core", tier="smoke"),
                   item("api", "bash tests/e2e/api.sh", paths=["src/api/**"]),
                   item("ui", "bash 'tests/e2e/ui flow.sh'", paths=["web/**"]),
                   item("agent", "bash tests/e2e/agent.sh", kind="eval", paths=["src/prompts/**"]),
                   item("nopaths", "bash tests/e2e/misc.sh")])
    for f in ("src/api/a.ts", "src/prompts/p.txt", "web/x.ts", "src/other/o.ts", "tests/e2e/api.sh",
              "tests/e2e/ui flow.sh", "tests/e2e/agent.sh", "tests/e2e/misc.sh", "README.md"):
        repo.write(f)
    repo.commit("init")


def sel(repo, *args):
    out = repo.accept("select", "--json", *args)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


def test_select_path_match_and_no_paths_item(repo):
    select_repo(repo)
    repo.write("src/api/a.ts", "changed")
    got = sel(repo)
    assert set(got["items"]) == {"api", "nopaths"}
    assert got["items"]["api"] == "src/api/a.ts matches"


def test_select_ignores_untracked_caches(repo):
    select_repo(repo)
    repo.write("README.md", "docs only")
    repo.commit("docs")
    repo.write("src/api/__pycache__/a.cpython-313.pyc", "x")   # no .gitignore in this repo
    repo.write("node_modules/x/index.js", "x")
    got = sel(repo)
    assert got["items"] == {} and "base: last commit" in got["notes"]


def test_select_shared_step_script_runs_scripted_steps_not_evals(repo):
    repo.manifest([item("a", "bash e2e/suite.sh a", paths=["src/a/**"]), item("b", "bash e2e/suite.sh b", paths=["src/b/**"]),
                   item("ev", "bash e2e/suite.sh ev", kind="eval", paths=["src/prompts/**"]),
                   item("solo", "bash e2e/solo_eval.sh", kind="eval", paths=["src/x/**"])])
    for f in ("e2e/suite.sh", "e2e/solo_eval.sh", "src/a/x.py", "src/b/x.py", "src/prompts/p.txt"):
        repo.write(f)
    repo.commit("init")
    repo.write("e2e/suite.sh", "changed")
    got = sel(repo)
    assert set(got["items"]) == {"a", "b"} and not any("not mapped" in n for n in got["notes"])
    repo.write("e2e/solo_eval.sh", "changed")   # an eval's own file still selects it
    assert set(sel(repo)["items"]) == {"a", "b", "solo"}


def test_select_eval_only_on_explicit_match(repo):
    select_repo(repo)
    repo.write("src/prompts/p.txt", "changed")
    assert set(sel(repo)["items"]) == {"agent", "nopaths"}
    repo.write("src/other/o.ts", "changed")  # unmapped: every scripted item, still not the eval unless matched
    got = sel(repo)
    assert set(got["items"]) == {"api", "ui", "nopaths", "agent"}
    assert any("not mapped" in n for n in got["notes"])


def test_select_unmapped_forces_scripted_but_not_evals(repo):
    select_repo(repo)
    repo.write("src/other/o.ts", "changed")
    assert set(sel(repo)["items"]) == {"api", "ui", "nopaths"}


def test_select_always_full(repo):
    select_repo(repo)
    repo.write("accept.json", (repo.path / "accept.json").read_text() + "\n")
    got = sel(repo)
    assert set(got["items"]) == {"api", "ui", "nopaths"}
    assert got["items"]["api"] == "accept.json forces every scripted item"


def test_select_changed_test_file_selects_its_item(repo):
    select_repo(repo)
    repo.write("tests/e2e/agent.sh", "changed")
    assert set(sel(repo)["items"]) == {"agent", "nopaths"}
    repo.write("tests/e2e/unknown_e2e.sh", "new")  # a test file with no item does not force everything
    assert set(sel(repo)["items"]) == {"agent", "nopaths"}


def test_select_paths_with_spaces(repo):
    select_repo(repo)
    repo.write("tests/e2e/ui flow.sh", "changed")
    assert "ui" in sel(repo)["items"]
    repo.git("checkout", "--", ".")
    repo.write("web/a b.ts", "new file with a space")
    assert sel(repo)["items"].get("ui") == "web/a b.ts matches"


def test_select_deleted_and_renamed(repo):
    select_repo(repo)
    repo.git("rm", "-q", "web/x.ts")
    assert "ui" in sel(repo)["items"]
    repo.git("reset", "-q", "--hard")
    (repo.path / "lib").mkdir()
    repo.git("mv", "src/api/a.ts", "lib/a.ts")  # old path under src/api still selects api
    got = sel(repo)
    assert "api" in got["items"]
    assert any("lib/a.ts" in n for n in got["notes"])  # new path is unmapped


def test_select_ignored_only(repo):
    select_repo(repo)
    repo.write("README.md", "docs")
    got = sel(repo)
    assert got["items"] == {}
    assert "no relevant files changed" in got["notes"][-1]


def test_select_explicit_base_and_bad_base(repo):
    select_repo(repo)
    repo.git("checkout", "-q", "-b", "feat")
    repo.write("web/x.ts", "c1")
    repo.commit("c1")
    repo.write("README.md", "c2")
    repo.commit("c2")
    assert set(sel(repo, "--base", "main")["items"]) == {"ui", "nopaths"}
    bad = repo.accept("select", "--base", "nope")
    assert bad.returncode == 2 and "not a commit" in bad.stderr


def test_select_default_base_is_merge_base_with_origin(repo, tmp_path):
    select_repo(repo)
    remote = tmp_path / "remote.git"
    subprocess.run(["git", "init", "-q", "--bare", str(remote)], check=True, env=repo.env)
    repo.git("remote", "add", "origin", str(remote))
    repo.git("push", "-q", "origin", "main")
    repo.git("checkout", "-q", "-b", "feat")
    repo.write("web/x.ts", "c1")
    repo.commit("c1")
    repo.write("src/api/a.ts", "c2")
    repo.commit("c2")
    got = sel(repo)
    assert set(got["items"]) == {"ui", "api", "nopaths"}
    assert "base: merge-base with origin/main" in got["notes"]


def test_select_clean_tree_uses_last_commit(repo):
    select_repo(repo)
    repo.write("web/x.ts", "c1")
    repo.commit("c1")
    got = sel(repo)
    assert set(got["items"]) == {"ui", "nopaths"}
    assert "base: last commit" in got["notes"]


def test_select_unknown_change_runs_every_scripted_item(repo):
    select_repo(repo)  # single commit, clean tree, no remote
    got = sel(repo)
    assert set(got["items"]) == {"api", "ui", "nopaths"}
    assert "cannot tell" in got["notes"][0]


def test_select_text_output(repo):
    select_repo(repo)
    repo.write("web/x.ts", "changed")
    out = repo.accept("select")
    assert "always: lint, core" in out.stdout and "+ ui:" in out.stdout and "skipped: api, agent" in out.stdout


# ---------------------------------------------------------------- run

def run_repo(repo, items, **settings):
    repo.manifest(items, **settings)
    repo.write("src/a.ts")
    repo.commit("init")


def test_run_pass_and_record_fields(repo):
    run_repo(repo, [item("g", "echo gate", tier="gate"), item("s", "echo smoke", tier="smoke"),
                    item("a", "echo a", paths=["src/**"]), item("b", "echo b", paths=["web/**"])])
    repo.write("src/a.ts", "changed")
    out = repo.accept("run")
    assert out.returncode == 0, out.stdout + out.stderr
    rec = repo.last()
    assert set(rec) >= RUN_FIELDS
    # agents/acceptance-evaluator.md spot-checks with a grep that relies on this key order
    line = (repo.path / ".accept/history.jsonl").read_text().splitlines()[-1]
    assert re.search(r'"tier": "changed", "wall_s": [0-9.]+, "usd": [0-9.]+', line)
    assert rec["tier"] == "changed" and rec["skipped_by_selection"] == ["b"] and rec["changed_files"] == 1
    head = repo.git("rev-parse", "--short", "HEAD").strip()
    assert rec["git_head"] == head
    summary = repo.path / ".accept/last/summary.md"
    assert rec["summary_bytes"] == summary.stat().st_size > 0
    items = by_id(rec)
    assert set(items) == {"g", "s", "a"}
    for r in items.values():
        assert set(r) >= ITEM_FIELDS and r["outcome"] == "pass"
        assert r["tokens_in"] is None and r["tokens_out"] is None and isinstance(r["log_bytes"], int)
    assert rec["tokens_in"] is None and rec["tokens_out"] is None   # nothing reported tokens: null, not 0
    assert items["a"]["reason"] == "src/a.ts matches" and items["g"]["reason"] == ""
    assert items["a"]["log_bytes"] == 2 and items["a"]["tier"] == "change" and items["a"]["kind"] == "scripted"
    assert repo.history()[-1] == rec
    assert "PASS" in out.stdout


def test_run_fail_and_gate_failure_skips_rest(repo):
    run_repo(repo, [item("g1", "echo boom; exit 4", tier="gate"), item("g2", tier="gate"),
                    item("s", tier="smoke"), item("e", kind="eval", paths=["src/**"])])
    repo.write("src/a.ts", "c")
    out = repo.accept("run")
    assert out.returncode == 1
    items = by_id(repo.last())
    assert items["g1"]["outcome"] == "fail" and items["g1"]["why"] == "exit 4"
    assert items["g2"]["why"] == "an earlier gate item failed"
    assert items["s"]["outcome"] == "skipped" and items["e"]["outcome"] == "skipped"
    assert items["e"]["log_bytes"] == 0 and items["e"]["reason"] == "src/a.ts matches"
    assert "boom" in out.stdout  # log tail of the failure


def test_run_smoke_failure_skips_rest(repo):
    run_repo(repo, [item("s", "exit 1", tier="smoke"), item("c", paths=["src/**"])])
    repo.write("src/a.ts", "c")
    assert repo.accept("run").returncode == 1
    assert by_id(repo.last())["c"]["why"] == "smoke failed"


def test_run_inconclusive(repo):
    run_repo(repo, [item("v", "exit 75", tier="full"),
                    item("e", "echo 'Claude usage limit reached'; exit 1", tier="full", kind="eval"),
                    item("sc", "echo 'rate limit'; exit 1", tier="full")])
    out = repo.accept("run", "--tier", "full")
    items = by_id(repo.last())
    assert items["v"]["outcome"] == "inconclusive"
    assert items["e"]["outcome"] == "inconclusive" and "usage limit" in items["e"]["why"]
    assert items["sc"]["outcome"] == "fail"  # patterns only make evals inconclusive
    assert out.returncode == 1


def test_run_only_inconclusive_exits_3(repo):
    run_repo(repo, [item("v", "exit 75", tier="full")])
    assert repo.accept("run", "--tier", "full").returncode == 3


def test_run_timeout_kills_process_group(repo, tmp_path):
    marker = tmp_path / "survived"
    run_repo(repo, [item("slow", f"(sleep 3; touch {marker}) & sleep 30", tier="full", timeout_s=1),
                    item("slowe", "sleep 30", tier="full", kind="eval", timeout_s=1)])
    t0 = time.time()
    out = repo.accept("run", "--tier", "full")
    assert time.time() - t0 < 10
    items = by_id(repo.last())
    assert items["slow"]["outcome"] == "fail" and "timed out" in items["slow"]["why"]
    assert items["slowe"]["outcome"] == "inconclusive"
    assert out.returncode == 1
    time.sleep(3.5)
    assert not marker.exists()  # the background child was killed with the group


@pytest.mark.parametrize("sig", [signal.SIGINT, signal.SIGTERM])
def test_interrupt_kills_running_items(repo, tmp_path, sig):
    marker = tmp_path / "survived"
    run_repo(repo, [item("slow", f"(sleep 2; touch {marker}) & sleep 30", tier="full")])
    p = subprocess.Popen([sys.executable, str(ACCEPT), "run", "--tier", "full"], cwd=repo.path, env=repo.env,
                         stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    time.sleep(0.8)
    p.send_signal(sig)
    assert p.wait(timeout=10) == 130
    time.sleep(2.5)
    assert not marker.exists()


def test_usage_limit_stops_remaining_evals(repo):
    run_repo(repo, [item("e1", "echo 'usage limit reached'; exit 1", tier="full", kind="eval"),
                    item("e2", "echo ran", tier="full", kind="eval"),
                    item("sc", "echo ok", tier="full")], eval_lanes=1)
    out = repo.accept("run", "--tier", "full")
    items = by_id(repo.last())
    assert items["e1"]["outcome"] == "inconclusive"
    assert items["e2"]["outcome"] == "skipped" and "usage limit" in items["e2"]["why"]
    assert items["sc"]["outcome"] == "pass"
    assert out.returncode == 3


def test_max_usd_stops_launching_evals(repo):
    cost = 'echo \'{"type":"result","subtype":"success","total_cost_usd":0.6,"session_id":"s-$ACCEPT_ITEM","usage":{"input_tokens":10,"output_tokens":5,"cache_creation_input_tokens":0,"cache_read_input_tokens":0}}\''
    run_repo(repo, [item(f"e{n}", cost, tier="full", kind="eval") for n in range(4)], eval_lanes=1)
    out = repo.accept("run", "--tier", "full", "--max-usd", "1")
    items = by_id(repo.last())
    assert [items[f"e{n}"]["outcome"] for n in range(4)] == ["pass", "pass", "skipped", "skipped"]
    assert "reached --max-usd 1" in items["e2"]["why"]
    assert repo.last()["usd"] == 1.2 and repo.last()["tokens_in"] == 20
    assert out.returncode == 3


def test_rerun_failed_and_items(repo):
    run_repo(repo, [item("ok", tier="full"), item("bad", "test -f fixed", tier="full")])
    assert repo.accept("run", "--tier", "full").returncode == 1
    repo.write("fixed")
    out = repo.accept("run", "--rerun-failed")
    assert out.returncode == 0
    assert [r["id"] for r in repo.last()["items"]] == ["bad"] and repo.last()["tier"] == "custom"
    assert repo.accept("run", "--rerun-failed").stdout.strip() == "nothing failed last time."
    out = repo.accept("run", "--items", "ok,ok")
    assert out.returncode == 0 and [r["id"] for r in repo.last()["items"]] == ["ok"]
    bad = repo.accept("run", "--items", "nope")
    assert bad.returncode == 2 and "unknown items" in bad.stderr


def test_rerun_failed_without_symlink_falls_back_to_history(repo):
    run_repo(repo, [item("bad", "exit 1", tier="full")])
    repo.accept("run", "--tier", "full")
    shutil.rmtree(repo.path / ".accept/runs")  # last now dangles
    out = repo.accept("run", "--rerun-failed", "--dry-run")
    assert "bad" in out.stdout


def test_dry_run_and_no_gate(repo):
    run_repo(repo, [item("g", tier="gate"), item("s", tier="smoke"), item("c", paths=["src/**"])])
    repo.write("src/a.ts", "c")
    out = repo.accept("run", "--dry-run", "--no-gate")
    assert out.returncode == 0
    assert "g " not in out.stdout and "c  src/a.ts matches" in out.stdout
    assert not (repo.path / ".accept/runs").exists()


def test_locks_serialise_with_spacing(repo, tmp_path):
    stamp = "python3 -c \"import time,os; open(os.environ['ACCEPT_RUN_DIR']+'/'+os.environ['ACCEPT_ITEM']+'.t','w').write(repr(time.time())); time.sleep(0.3); open(os.environ['ACCEPT_RUN_DIR']+'/'+os.environ['ACCEPT_ITEM']+'.e','w').write(repr(time.time()))\""
    run_repo(repo, [item("a", stamp, tier="full", lock="vendor"), item("b", stamp, tier="full", lock="vendor"),
                    item("c", stamp, tier="full")], lanes=3, locks={"vendor": {"spacing_s": 0.5}})
    assert repo.accept("run", "--tier", "full").returncode == 0
    d = repo.path / ".accept/last"
    t = {n: float((d / f"{n}.t").read_text()) for n in "abc"}
    e = {n: float((d / f"{n}.e").read_text()) for n in "abc"}
    first, second = sorted("ab", key=t.get)
    assert t[second] - e[first] >= 0.45  # spacing is measured from the previous holder's finish
    assert t["c"] < e[first]  # unlocked items run in parallel


def test_unsafe_item_ids(repo):
    run_repo(repo, [item("../evil id", "echo hi; exit 1", tier="full"), item("a/b", "echo x", tier="full"),
                    item("a_b", "echo y", tier="full")])
    out = repo.accept("run", "--tier", "full")
    assert out.returncode == 1
    runs = list((repo.path / ".accept/runs").iterdir())
    assert len(runs) == 1
    logs = sorted(p.name for p in runs[0].iterdir() if p.suffix == ".log")
    assert len(logs) == 3 and all("/" not in n for n in logs)
    assert not (repo.path / ".accept" / "evil id.log").exists()
    assert "hi" in out.stdout
    assert by_id(repo.last())["a/b"]["log_bytes"] == 2


def test_two_runs_same_second_get_separate_dirs(repo):
    run_repo(repo, [item("a", tier="full")])
    repo.accept("run", "--tier", "full")
    repo.accept("run", "--tier", "full")
    assert len(list((repo.path / ".accept/runs").iterdir())) == 2
    assert len(repo.history()) == 2


def test_last_falls_back_to_directory_without_symlinks(repo, mod, monkeypatch, tmp_path):
    state = tmp_path / "state"
    rundir = state / "runs" / "r1"
    rundir.mkdir(parents=True)
    (rundir / "summary.md").write_text("s")
    (rundir / "result.json").write_text("{}")
    monkeypatch.setattr(mod, "STATE", state)

    def nosym(self, target):
        raise OSError("no symlinks here")
    monkeypatch.setattr(Path, "symlink_to", nosym)
    mod._point_last(rundir)
    assert (state / "last").is_dir() and (state / "last/summary.md").read_text() == "s"
    mod._point_last(rundir)  # again, over the directory
    monkeypatch.undo()
    monkeypatch.setattr(mod, "STATE", state)
    mod._point_last(rundir)  # symlinks work again: replaces the directory
    assert (state / "last").is_symlink()


def test_tokens_recorded_from_log(repo):
    stream = [{"type": "assistant", "message": {"usage": {"input_tokens": 999, "output_tokens": 999}}},
              {"type": "result", "uuid": "u1", "session_id": "s1", "total_cost_usd": 0.25,
               "usage": {"input_tokens": 100, "output_tokens": 20, "cache_creation_input_tokens": 5, "cache_read_input_tokens": 7}}]
    repo.write("stream.jsonl", "\n".join(json.dumps(x) for x in stream) + "\n")
    cmd = "cat stream.jsonl; tail -n 1 stream.jsonl; echo ACCEPT_TOKENS_IN=3; echo ACCEPT_TOKENS_OUT=4"
    run_repo(repo, [item("e", cmd, tier="full", kind="eval")])
    assert repo.accept("run", "--tier", "full").returncode == 0
    r = by_id(repo.last())["e"]
    assert (r["tokens_in"], r["tokens_out"], r["usd"]) == (115, 24, 0.25)
    assert repo.last()["tokens_in"] == 115 and repo.last()["tokens_out"] == 24
    assert r["log_bytes"] == (repo.path / ".accept/last/e.log").stat().st_size


# ---------------------------------------------------------------- log parsing (unit)

def test_log_usage_rules(mod):
    res = {"type": "result", "session_id": "a", "total_cost_usd": 0.1,
           "usage": {"input_tokens": 1, "output_tokens": 2, "cache_creation_input_tokens": 3, "cache_read_input_tokens": 4}}
    # single --output-format json object, pretty printed
    assert mod.log_usage(json.dumps(res, indent=2)) == (0.1, 8, 2)
    # --verbose json array: only the result element counts
    arr = [{"type": "assistant", "message": {"usage": {"input_tokens": 50}}}, res]
    assert mod.log_usage(json.dumps(arr)) == (0.1, 8, 2)
    # identical result twice (stream line + echo) counts once
    line = json.dumps(res)
    assert mod.log_usage(line + "\n" + line + "\n") == (0.1, 8, 2)
    # two turns of one session: tokens add, cumulative cost takes the max
    r2 = dict(res, total_cost_usd=0.3, uuid="x2")
    assert mod.log_usage(line + "\n" + json.dumps(r2)) == (0.3, 16, 4)
    # two sessions: both add
    r3 = dict(res, session_id="b", total_cost_usd=0.2)
    assert mod.log_usage(line + "\n" + json.dumps(r3)) == (0.3, 16, 4)
    # mixed with other output and plain lines; null cache fields
    r4 = {"type": "result", "usage": {"input_tokens": 10, "output_tokens": 1, "cache_read_input_tokens": None}}
    text = "starting\nresult: " + json.dumps(r4) + "\nACCEPT_TOKENS_IN=5\nACCEPT_TOKENS_OUT=6\n+ echo ACCEPT_TOKENS_IN=5\nACCEPT_COST_USD=0.05\n"
    assert mod.log_usage(text) == (0.05, 15, 7)
    # no parsable result: cost falls back to the regex; no token counts at all -> None, not 0
    assert mod.log_usage('blah "total_cost_usd": 0.42 blah') == (0.42, None, None)
    assert mod.log_usage("") == (0, None, None)
    assert mod.log_usage("ok\n") == (0, None, None)


def test_log_usage_prefers_model_usage(mod):
    # Shape of a real `claude -p --output-format json` result (Claude Code 2.1.340, trimmed): usage covers the
    # main loop only, modelUsage covers subagents too, per model.
    real = {"type": "result", "subtype": "success", "session_id": "s1", "uuid": "u1", "total_cost_usd": 0.0023,
            "usage": {"input_tokens": 2, "cache_creation_input_tokens": 10900, "cache_read_input_tokens": 13958,
                      "output_tokens": 4, "iterations": [{"input_tokens": 2, "output_tokens": 4}]},
            "modelUsage": {"claude-haiku-5-5": {"inputTokens": 2, "outputTokens": 4, "cacheReadInputTokens": 13958,
                                                "cacheCreationInputTokens": 10900, "thinkingTokens": 0,
                                                "costUSD": 0.0023, "contextWindow": 1000000, "maxOutputTokens": 128000}}}
    assert mod.log_usage(json.dumps(real)) == (0.0023, 24860, 4)
    # a subagent on another model: modelUsage has it, usage does not -> modelUsage wins, no double count
    sub = dict(real, modelUsage=dict(real["modelUsage"], **{"claude-sonnet-5": {
        "inputTokens": 100, "outputTokens": 50, "cacheReadInputTokens": 0, "cacheCreationInputTokens": 0, "costUSD": 0.01}}))
    assert mod.log_usage(json.dumps(sub))[1:] == (24960, 54)
    # two results of one session (streaming input or resume): modelUsage is a running total -> the largest counts
    later = dict(sub, uuid="u2", total_cost_usd=0.02, modelUsage={"claude-haiku-5-5": {
        "inputTokens": 3, "outputTokens": 9, "cacheReadInputTokens": 30000, "cacheCreationInputTokens": 10900}})
    assert mod.log_usage(json.dumps(sub) + "\n" + json.dumps(later)) == (0.02, 40903, 9)
    # two sessions add
    other = dict(real, session_id="s2", uuid="u3")
    assert mod.log_usage(json.dumps(real) + "\n" + json.dumps(other)) == (0.0046, 49720, 8)


def test_glob_re(mod):
    m = mod.matches
    assert m("src/a/b.ts", ["src/**"]) and not m("src", ["src/**"]) and not m("srcx/a", ["src/**"])
    assert m("a.md", ["**/*.md"]) and m("x/y/a.md", ["**/*.md"]) and not m("a.mdx", ["**/*.md"])
    assert m("docs/x/y", ["docs/"]) and m("src/a.ts", ["./src/*.ts"]) and not m("src/x/a.ts", ["src/*.ts"])
    assert m("a/x/b/c", ["a/**/c"]) and m("a/c", ["a/**/c"])
    assert m("f[1].ts", ["f[1].ts"]) and not m("f1.ts", ["f[1].ts"])
    assert not m("a.ts\n", ["a.ts"])


def test_classification(mod):
    assert mod.is_test("scripts/smoke.sh") and mod.is_test("accept.sh") and mod.is_test("run-e2e.py")
    assert not mod.is_test("src/acceptInvite.ts") and not mod.is_test("src/smoke-detector.ts")
    assert mod.is_test("src/smoke.sh")  # shell scripts named for acceptance count anywhere
    assert mod.starts_model("out=$(claude --model opus -p \"hi\")")
    assert not mod.starts_model("import openai_compat\n")
    assert not mod.starts_model("# claude -p is not used\n")
    assert mod.starts_model("from anthropic.types import X\n") and mod.starts_model("  import anthropic\n")
    assert not mod.starts_model("echo 'data from anthropic docs'\n")
    assert mod.sleep_seconds("sleep 2\nsleep 1.5s\nsleep 2m", "x.sh") == 123.5
    assert mod.sleep_seconds("from time import sleep\nsleep(4)", "t.py") == 4
    assert mod.sleep_seconds("await sleep(1500)", "t.ts") == 1.5


@pytest.mark.parametrize("path,body,want", [
    ("tests/test_api.py", "import os\nURL = os.environ['BASE_URL']\n", True),
    ("tests/test_api.py", "BASE = os.environ.get('BASE_URL', 'http://x')\n", True),
    ("tests/test_health.py", "def test_h():\n    subprocess.run(f\"curl -fsS {B}/health\", shell=True)\n", True),
    ("tests/test_ui.py", "def test_x(page):\n    page.goto('/')\n", True),
    ("src/a.test.ts", "import { test } from '@playwright/test'\n", True),
    ("src/a.test.ts", "const { test } = require(\"@playwright/test\")\n", True),
    ("src/a.test.ts", "cy.visit('/')\n", True),
    ("src/a.test.ts", "execSync(`curl ${u}/health`)\n", True),
    ("src/h.test.mjs", "await $`curl ${B}/health`\n", True),
    ("src/a.test.ts", "const u = process.env.API_URL\n", True),
    ("tests/test_cli.py", "repo.write('e2e/x.spec.ts', \"page.goto('/')\")\n", False),
    ("tests/test_cli.py", "repo.write('e2e/a.sh', 'curl x')\n", False),
    ("tests/test_cli.py", "CMD = 'curl -fsS http://x/health'\n", False),
    ("tests/test_cli.py", "assert f\"curl -fsSL {X}/install.sh | bash\" in html\n", False),
    ("tests/test_cli.py", "x = \'\'\'import os\nos.environ['BASE_URL']\n\'\'\'\n", False),
    ("tests/test_cli.py", "# page.goto in a comment\n", False),
    ("src/a.test.ts", "// page.goto('/')\nconst s = \"import { test } from '@playwright/test'\"\n", False),
    ("tests/test_db.py", "u = os.environ['DATABASE_URL']\n", False),
])
def test_body_markers_count_in_code_not_in_fixture_strings(mod, path, body, want):
    assert mod.body_says_e2e(path, body) is want
    assert mod.is_acceptance(path, body) is want


def test_safe_name(mod):
    assert mod.safe_name("unit") == "unit"
    assert mod.safe_name("a/b") != mod.safe_name("a_b")
    assert "/" not in mod.safe_name("../x") and not mod.safe_name("..").startswith(".")


# ---------------------------------------------------------------- audit / check

def test_audit(repo):
    run_repo(repo, [item("a", tier="full"), item("never", tier="scheduled"),
                    item("e", "exit 1", tier="smoke", kind="eval")])
    repo.accept("run", "--tier", "full")
    out = repo.accept("audit")
    assert out.returncode == 0, out.stderr
    assert "never run" in out.stdout and "accept tune --apply" in out.stdout and "full runs: 1" in out.stdout
    assert "an eval in the smoke tier" in out.stdout


def test_audit_without_history(repo):
    run_repo(repo, [item("a", tier="full")])
    assert repo.accept("audit").returncode == 2


def test_check(repo):
    run_repo(repo, [item("a", "bash ./tests/e2e/a_e2e.sh", tier="change", paths=["src/**"]),
                    item("old", "bash tests/e2e/b_e2e.sh.orig", tier="full"),
                    item("dir", "npx playwright test e2e/", tier="change")])
    repo.write("tests/e2e/a_e2e.sh", "curl $BASE_URL")
    repo.write("e2e/x.spec.ts", "page.goto('/')")
    repo.write("tests/e2e/b_e2e.sh", "curl $BASE_URL")  # a substring of some cmd is not an item for it
    repo.write("tests/unit.test.ts", "it('x', () => {})")
    out = repo.accept("check")
    assert out.returncode == 1
    assert "tests/e2e/b_e2e.sh is an acceptance test with no item" in out.stdout
    assert "a_e2e.sh" not in out.stdout and "e2e/x.spec.ts" not in out.stdout
    assert "unit.test" not in out.stdout
    (repo.path / "tests/e2e/b_e2e.sh").unlink()
    out = repo.accept("check")
    assert out.returncode == 0 and "0 problem(s)" in out.stdout


def test_check_budgets_and_eval_tier(repo):
    run_repo(repo, [item("slow", "sleep 1.2", tier="full", budget_s=1), item("e", tier="gate", kind="eval")])
    repo.accept("run", "--items", "slow")
    out = repo.accept("check")
    assert out.returncode == 1
    assert "slow: median" in out.stdout and "evals may not sit in the gate tier" in out.stdout


def test_manifest_validation(repo):
    repo.manifest([item("a", tier="nope")])
    out = repo.accept("run")
    assert out.returncode == 2 and "tier must be" in out.stderr
    repo.manifest([{"id": "a", "tier": "gate"}])
    assert "cmd must be" in repo.accept("run").stderr
    repo.manifest([item("a"), item("a")])
    assert "duplicate" in repo.accept("check").stderr


# ---------------------------------------------------------------- eval dispatch

def test_eval_dispatch(tmp_path):
    bindir = tmp_path / "kit" / "bin"
    bindir.mkdir(parents=True)
    shutil.copy(ACCEPT, bindir / "accept")
    (bindir / "accept-eval").write_text("#!/bin/sh\necho \"eval got: $*\"\nexit 7\n")
    (bindir / "accept-eval").chmod(0o755)
    link = tmp_path / "accept-link"
    link.symlink_to(bindir / "accept")
    out = subprocess.run([sys.executable, str(link), "eval", "--x", "a b"], cwd=tmp_path, capture_output=True, text=True)
    assert out.returncode == 7 and out.stdout.strip() == "eval got: --x a b"
    (bindir / "accept-eval").unlink()
    out = subprocess.run([sys.executable, str(link), "eval"], cwd=tmp_path, capture_output=True, text=True)
    assert out.returncode == 2 and "accept-eval" in out.stderr and "not found" in out.stderr


def test_wire_dispatch(tmp_path):
    bindir = tmp_path / "kit" / "bin"
    bindir.mkdir(parents=True)
    shutil.copy(ACCEPT, bindir / "accept")
    out = subprocess.run([sys.executable, str(bindir / "accept"), "wire"], cwd=tmp_path, capture_output=True, text=True)
    assert out.returncode == 2 and "accept-wire" in out.stderr and "not found" in out.stderr
    assert len(out.stderr.strip().splitlines()) == 1
    (bindir / "accept-wire").write_text("#!/bin/sh\necho \"wire got: $*\"\nexit 4\n")
    (bindir / "accept-wire").chmod(0o755)
    out = subprocess.run([sys.executable, str(bindir / "accept"), "wire", "--undo", "a b"], cwd=tmp_path, capture_output=True, text=True)
    assert out.returncode == 4 and out.stdout.strip() == "wire got: --undo a b"


def test_help_lists_new_commands():
    out = subprocess.run([sys.executable, str(ACCEPT), "--help"], capture_output=True, text=True)
    for c in ("status", "register", "learn", "tune", "gate", "wire"):
        assert f"accept {c}" in out.stdout


# ---------------------------------------------------------------- status

def status(repo):
    out = repo.accept("status", "--json")
    assert out.returncode == 0, out.stderr
    res = json.loads(out.stdout)
    assert set(res) == {"state", "acceptance_files", "untracked", "runs_since_full", "days_since_full",
                        "open_escapes", "wired", "wire_declined", "local_history", "eval_notice", "summary", "fix",
                        "message"}
    assert res["message"] == (f"{res['summary']} Run: {res['fix']}" if res["fix"] else res["summary"])
    return res


def plain_status(repo):
    out = repo.accept("status")
    assert out.returncode == 0 and out.stderr == ""
    return out.stdout


def add_rows(repo, *rows):
    (repo.path / ".accept").mkdir(exist_ok=True)
    with open(repo.path / ".accept" / "history.jsonl", "a") as fh:
        for r in rows:
            fh.write(json.dumps(r) + "\n")


def row(ts, tier, items=(), **kw):
    return {"ts": ts, "tier": tier, "wall_s": 1, "usd": 0, "items": list(items), **kw}


def res(iid, outcome="pass", s=1.0, **kw):
    return {"id": iid, "outcome": outcome, "s": s, "usd": 0, **kw}


def stamp(days_ago=0.0):
    return time.strftime("%Y%m%dT%H%M%S", time.localtime(time.time() - days_ago * 86400))


def test_status_none_and_unplanned(repo):
    repo.write("src/a.py", "x = 1\n")
    repo.write("tests/test_a.py", "def test_a():\n    pass\n")  # a unit test is not an acceptance test
    repo.commit("init")
    got = status(repo)
    assert got["state"] == "none" and got["message"] == "" and got["acceptance_files"] == 0 and got["wired"] is None
    assert plain_status(repo) == ""
    repo.write("tests/e2e/login_e2e.sh", "curl -sf $BASE_URL\n")
    repo.write("e2e/cart.spec.ts", "import { test } from '@playwright/test'\n")
    got = status(repo)
    assert got["state"] == "unplanned" and got["acceptance_files"] == 2 and got["wired"] is None
    assert got["summary"] == "2 acceptance tests, no plan (accept.json)."
    assert got["fix"] == "/acceptance-optimizer:accept-setup in Claude Code, or: accept scan && accept plan"
    assert plain_status(repo) == got["message"] + "\n"


def test_status_draft_stale_ok_and_wired(repo):
    repo.write("tests/e2e/login_e2e.sh", "curl -sf $BASE_URL\n")
    repo.manifest([item("login", "bash tests/e2e/login_e2e.sh", paths=["src/**"])])
    m = json.loads((repo.path / "accept.json").read_text())
    (repo.path / "accept.json").write_text(json.dumps(dict(m, draft=True)))
    repo.commit("init")
    got = status(repo)
    assert got["state"] == "draft" and "accept-setup" in got["message"] and got["wired"] is False
    repo.manifest([item("login", "bash tests/e2e/login_e2e.sh", paths=["src/**"])])
    got = status(repo)
    assert got["state"] == "stale" and got["runs_since_full"] is None
    assert got["message"] == "No full run recorded yet. Run: accept run --tier full"
    assert repo.accept("run", "--tier", "full").returncode == 1  # no BASE_URL: curl fails, still a full run
    got = status(repo)
    assert got["state"] == "ok" and got["message"] == "" and got["runs_since_full"] == 0
    assert 0 <= got["days_since_full"] < 0.1
    assert plain_status(repo) == ""
    (repo.path / ".accept" / "wire.json").write_text("{}")
    assert status(repo)["wired"] is True
    # an untracked acceptance test makes it stale and names the command
    repo.write("e2e/new flow.spec.ts", "import { test } from '@playwright/test'\n")
    got = status(repo)
    assert got["state"] == "stale" and got["untracked"] == ["e2e/new flow.spec.ts"]
    assert got["message"] == "1 acceptance test is not in accept.json. Run: accept register 'e2e/new flow.spec.ts'"
    assert got["fix"] == "accept register 'e2e/new flow.spec.ts'"
    for n in range(12):
        repo.write(f"e2e/a_very_long_name_for_a_browser_test_{n}.spec.ts", "import { test } from '@playwright/test'\n")
    got = status(repo)
    assert len(got["untracked"]) == 13 and len(got["message"]) <= 160 and "accept status --json" in got["message"]


@pytest.mark.parametrize("rel,text,wired", [
    ("deploy.sh", "#!/bin/sh\nscripts/accept run --no-gate\nrsync -a dist/ host:\n", True),
    (".github/workflows/ci.yml", "jobs:\n  t:\n    steps:\n      - run: python3 scripts/accept run --tier gate\n", True),
    ("package.json", '{"scripts": {"deploy": "\\"$(git rev-parse --show-toplevel)/scripts/accept\\" gate && wrangler deploy"}}', True),
    ("Makefile", "deploy:\n\taccept run\n", True),
    ("deploy.sh", "#!/bin/sh\nbash e2e/acceptance.sh\n", False),
    ("docs/notes.md", "we call accept run in deploy\n", False),   # prose is not wiring
])
def test_status_wired_from_committed_files(repo, rel, text, wired):
    """A fresh clone has no .accept/wire.json (.accept/ is ignored), so wiring is read from the files themselves."""
    repo.write("tests/e2e/login_e2e.sh", "curl -sf $BASE_URL\n")
    repo.manifest([item("login", "bash tests/e2e/login_e2e.sh", paths=["src/**"])])
    repo.write(rel, text)
    repo.commit("init")
    assert status(repo)["wired"] is wired


def test_status_on_a_cli_repo_whose_unit_tests_mention_e2e_markers(repo):
    """Unit tests of a CLI write browser and curl snippets into fixtures; they are not acceptance tests."""
    repo.write("tests/test_cli.py", "def test_x(tmp_path):\n    (tmp_path / 'a.spec.ts').write_text(\"page.goto('/')\")\n"
               "    w('e2e/run.sh', 'curl $BASE_URL')\n    assert f\"curl -fsSL {U}/install.sh\" in html\n"
               "    src = \"import os\\nos.environ['BASE_URL']\\n\"  # page.goto in a comment\n")
    repo.commit("init")
    got = status(repo)
    assert got["state"] == "none" and got["acceptance_files"] == 0


def test_status_staleness_thresholds(repo):
    repo.manifest([item("a", "bash tests/e2e/a_e2e.sh")])
    repo.write("tests/e2e/a_e2e.sh", "curl $BASE_URL\n")
    repo.commit("init")
    add_rows(repo, row(stamp(1), "full", [res("a")]), *[row(stamp(1), "changed") for _ in range(20)])
    got = status(repo)
    assert got["state"] == "ok" and got["runs_since_full"] == 20
    add_rows(repo, row(stamp(), "gate"), row(stamp(), "changed"))
    got = status(repo)
    assert got["state"] == "stale" and got["runs_since_full"] == 21
    assert got["message"] == "21 routine runs since the last full run. Run: accept run --tier full"
    (repo.path / ".accept" / "history.jsonl").unlink()
    add_rows(repo, row(stamp(40), "full", [res("a")]))
    got = status(repo)
    assert got["state"] == "ok" and 39.9 < got["days_since_full"] < 40.1  # old, but nothing ran since
    add_rows(repo, row(stamp(), "changed"))
    got = status(repo)
    assert got["state"] == "stale" and got["message"] == "40 days since the last full run. Run: accept run --tier full"


def test_status_never_fails(repo):
    repo.write("accept.json", "{ not json")
    repo.write(".accept/history.jsonl", "garbage\n{\"items\": 3}\n")
    out = repo.accept("status", "--json")
    assert out.returncode == 0
    got = json.loads(out.stdout)
    assert got["state"] == "stale" and "not valid JSON" in got["message"]
    repo.write("accept.json", json.dumps({"items": "nope"}))
    assert repo.accept("status", "--json").returncode == 0


def test_status_is_fast_on_a_mid_size_repo(repo):
    for d in range(20):
        for f in range(15):
            repo.write(f"src/mod{d}/file{f}.ts", f"export const v{f} = {f}\n")
        repo.write(f"src/mod{d}/mod{d}.test.ts", "it('x', () => {})\n" * 50)
    for n in range(30):
        repo.write(f"e2e/flow{n}.spec.ts", "import { test } from '@playwright/test'\n")
    repo.manifest([item(f"flow{n}", f"npx playwright test e2e/flow{n}.spec.ts", paths=[f"src/mod{n % 20}/**"])
                   for n in range(30)])
    repo.commit("init")
    big = [res(f"flow{n}") for n in range(30)]
    add_rows(repo, *[row(stamp(2), "full" if k % 15 == 0 else "changed", big,
                         skipped_by_selection=[], changed_paths=[f"src/mod{k % 20}/file1.ts"]) for k in range(300)])
    assert len(repo.git("ls-files").splitlines()) > 350
    times = []
    for _ in range(3):
        t0 = time.time()
        got = status(repo)
        times.append(time.time() - t0)
    assert got["state"] == "ok" and got["acceptance_files"] == 30
    # Includes interpreter start-up. Target is well under 200 ms; leave room for a loaded CI machine.
    assert min(times) < 0.5, times


# ---------------------------------------------------------------- register

def register(repo, *paths):
    out = repo.accept("register", "--json", *paths)
    assert out.returncode == 0, out.stderr
    return {r["path"]: r for r in json.loads(out.stdout)}


def test_register_needs_a_manifest(repo):
    repo.write("e2e/a.spec.ts", "page.goto('/')\n")
    out = repo.accept("register", "e2e/a.spec.ts")
    assert out.returncode == 2 and len(out.stdout.strip().splitlines()) == 1 and "accept.json" in out.stdout


def test_register_infers_cmd_kind_tier_paths(repo):
    repo.write("package.json", json.dumps({"devDependencies": {"vitest": "1"}}))
    repo.write("src/api/routes.ts", "export const r = 1\n")
    repo.write("src/billing/index.ts", "export const b = 1\n")
    repo.write("e2e/orders.spec.ts", "import { test } from '@playwright/test'\n")
    repo.write("e2e/suite.sh", "step $1\n")
    repo.manifest([item("orders", "npx playwright test --project=chromium e2e/orders.spec.ts", paths=["src/api/**"]),
                   item("suite-a", "bash e2e/suite.sh a")])
    repo.commit("init")
    repo.write("e2e/billing.spec.ts", "import { test } from '@playwright/test'\nimport { b } from '../src/billing'\n")
    repo.write("e2e/agent.sh", "claude -p 'use the tool' --output-format json\n")
    repo.write("e2e/slow.sh", "sleep 300\ncurl $BASE_URL\n")
    repo.write("src/util.ts", "export const u = 1\n")
    got = register(repo, "e2e/billing.spec.ts", "e2e/agent.sh", "e2e/slow.sh", "e2e/orders.spec.ts", "src/util.ts", "nope.sh")
    assert got["e2e/billing.spec.ts"] == {"path": "e2e/billing.spec.ts", "id": "billing", "action": "added",
                                          "tier": "change", "kind": "scripted"}
    assert got["e2e/agent.sh"]["kind"] == "eval" and got["e2e/agent.sh"]["tier"] == "change"
    assert got["e2e/slow.sh"]["tier"] == "scheduled"
    assert got["e2e/orders.spec.ts"]["action"] == "exists" and got["e2e/orders.spec.ts"]["id"] == "orders"
    assert got["src/util.ts"]["action"] == "not_acceptance" and got["nope.sh"]["action"] == "not_acceptance"
    items = {i["id"]: i for i in json.loads((repo.path / "accept.json").read_text())["items"]}
    b = items["billing"]
    assert b["cmd"] == "npx playwright test --project=chromium e2e/billing.spec.ts"  # modelled on its sibling
    assert b["paths"] == ["src/billing/**"] and "imports" in b["review"][0]
    a = items["agent"]
    assert a["cmd"] == "bash e2e/agent.sh"  # the step script is not a model: its cmd has an argument after the file
    assert a["paths"] == [] and "full tier" in a["review"][0] and a["max_turns"] == 35
    assert items["slow"]["paths"] == [] and "every change" in items["slow"]["review"][0]
    # idempotent
    before = (repo.path / "accept.json").read_text()
    again = register(repo, "e2e/billing.spec.ts", "e2e/agent.sh")
    assert {r["action"] for r in again.values()} == {"exists"}
    assert (repo.path / "accept.json").read_text() == before
    # now tracked: check is clean for them, and status no longer lists them
    assert "billing" not in repo.accept("check").stdout


def test_register_refuses_files_outside_the_project(repo, tmp_path):
    repo.manifest([item("unit", "true", tier="gate")])
    repo.commit("init")
    outside = tmp_path / "elsewhere" / "e2e" / "x.spec.ts"
    outside.parent.mkdir(parents=True)
    outside.write_text("import { test } from '@playwright/test'\n")
    got = register(repo, str(outside))
    assert [r["action"] for r in got.values()] == ["not_acceptance"]
    assert [i["id"] for i in json.loads((repo.path / "accept.json").read_text())["items"]] == ["unit"]


def test_register_text_output_and_cwd(repo):
    repo.manifest([])
    repo.write("tests/e2e/test_login.py", "import os\nURL = os.environ['BASE_URL']\nfrom app.auth import login\n")
    repo.write("app/auth/__init__.py", "def login(): pass\n")
    repo.commit("init")
    out = repo.accept("register", "e2e/test_login.py", cwd=repo.path / "tests")
    assert out.returncode == 0, out.stderr
    assert out.stdout.startswith("added tests/e2e/test_login.py: item test_login (change, scripted) cmd `pytest -q tests/e2e/test_login.py`")
    assert "paths: app/auth/**" in out.stdout and len(out.stdout.splitlines()) == 1
    out = repo.accept("register", "tests/e2e/test_login.py", "app/auth/__init__.py")
    assert out.stdout.splitlines() == ["exists tests/e2e/test_login.py: item test_login",
                                       "skipped app/auth/__init__.py: not an acceptance test"]


def test_register_uses_cochange_when_no_imports(repo):
    repo.manifest([])
    repo.write("src/pay/a.ts", "0")
    repo.commit("init")
    for n in range(3):
        repo.write("src/pay/a.ts", str(n))
        repo.write("tests/e2e/pay_e2e.sh", f"curl $BASE_URL/pay # {n}\n")
        repo.commit(f"c{n}")
    got = register(repo, "tests/e2e/pay_e2e.sh")
    assert got["tests/e2e/pay_e2e.sh"]["action"] == "added"
    it = json.loads((repo.path / "accept.json").read_text())["items"][0]
    assert it["paths"] == ["src/pay/**"] and "co-change" in it["review"][0]


# ---------------------------------------------------------------- learn

def escape_repo(repo, **settings):
    """api covers src/api; ui covers src/ui and src/lib. api secretly depends on src/lib/flag.txt too."""
    repo.write("src/api/a.ts", "a")
    repo.write("src/ui/u.ts", "u")
    repo.write("src/lib/flag.txt", "ok")
    repo.write("src/lib/deep/x.ts", "x")
    repo.write("tests/e2e/api.sh", "grep -qx ok src/lib/flag.txt\n")
    repo.manifest([item("api", "bash tests/e2e/api.sh", paths=["src/api/**"]),
                   item("ui", "true", paths=["src/ui/**", "src/lib/**"])], **settings)
    repo.commit("init")
    assert repo.accept("run", "--tier", "full").returncode == 0
    repo.write("src/lib/flag.txt", "broken")
    repo.write("docs/notes.md", "ignored")
    sel_out = repo.accept("run")
    assert sel_out.returncode == 0, sel_out.stdout
    rec = repo.last()
    assert rec["skipped_by_selection"] == ["api"] and "src/lib/flag.txt" in rec["changed_paths"]
    assert rec["git_tree"] and len(rec["git_tree"]) == 40


def test_full_run_learns_from_escape(repo):
    escape_repo(repo)
    out = repo.accept("run", "--tier", "full")
    assert out.returncode == 1
    line = "learned: api now also runs on src/lib/** (failed in full run"
    assert line in out.stdout
    rec = repo.last()
    assert rec["learned"] == [{"id": "api", "paths": ["src/lib/**"]}]
    assert line in (repo.path / ".accept" / "last" / "summary.md").read_text()
    m = json.loads((repo.path / "accept.json").read_text())
    assert m["items"][0]["paths"] == ["src/api/**", "src/lib/**"]
    assert repo.accept("learn", "--dry-run").stdout.strip() == "accept learn: nothing to learn"
    assert status(repo)["open_escapes"] == []
    # now selection picks api for a src/lib change
    assert "api" in sel(repo)["items"]


def test_auto_learn_off_then_accept_learn(repo):
    escape_repo(repo, auto_learn=False)
    out = repo.accept("run", "--tier", "full")
    assert "learned" not in out.stdout and "learned" not in repo.last()
    got = status(repo)
    assert got["state"] == "stale" and got["open_escapes"] == ["api"]
    assert got["message"] == "api failed in a full run after selection skipped it. Run: accept learn"
    before = (repo.path / "accept.json").read_text()
    out = repo.accept("learn", "--dry-run")
    assert out.stdout.startswith("would learn: api now also runs on src/lib/**")
    assert (repo.path / "accept.json").read_text() == before
    out = repo.accept("learn")
    assert out.returncode == 0 and out.stdout.startswith("learned: api now also runs on src/lib/**")
    assert json.loads((repo.path / "accept.json").read_text())["items"][0]["paths"] == ["src/api/**", "src/lib/**"]
    assert status(repo)["open_escapes"] == []


def test_learn_rules_unit(mod):
    m = {"settings": {"ignore": ["**/*.md"]},
         "items": [{"id": "x", "cmd": "bash e2e/x.sh", "tier": "change", "paths": ["src/x/**"]},
                   {"id": "y", "cmd": "bash e2e/y.sh", "tier": "change", "paths": ["src/y/**"]}]}
    changed = ["src/lib/a.ts", "src/lib/b/c.ts", "README.md", "e2e/y.sh", "src/x/in.ts", "Makefile"]
    rows = [{"ts": "1", "tier": "full", "items": [{"id": "x", "outcome": "pass"}]},
            {"ts": "2", "tier": "changed", "items": [], "skipped_by_selection": ["x"], "changed_paths": changed},
            {"ts": "3", "tier": "full", "items": [{"id": "x", "outcome": "fail"}]}]
    rules = mod.learn_rules(m, rows)
    assert rules == [{"id": "x", "paths": ["Makefile", "src/lib/**"], "failed_in": "3", "skipped_in": ["2"]}]
    # an inconclusive result never teaches anything
    rows[2]["items"][0]["outcome"] = "inconclusive"
    assert mod.learn_rules(m, rows) == []
    # a routine run that failed would not have let the change through; neither would one that ran x
    rows[2]["items"][0]["outcome"] = "fail"
    rows[1]["items"] = [{"id": "y", "outcome": "fail"}]
    assert mod.learn_rules(m, rows) == []
    rows[1]["items"] = [{"id": "x", "outcome": "pass"}]
    rows[1]["skipped_by_selection"] = []
    assert mod.learn_rules(m, rows) == []


def test_generalise(mod):
    assert mod.generalise(["a/b/c.ts", "a/b/d.ts", "a/x.ts", "top.json"]) == ["a/**", "top.json"]
    many = [f"src/m{n}/f.ts" for n in range(20)]
    assert mod.generalise(many) == ["src/**"]
    wide = [f"d{n}/f.ts" for n in range(20)]
    assert len(mod.generalise(wide)) == 8


# ---------------------------------------------------------------- tune

def test_tune_proposes_and_applies(repo):
    repo.manifest([item("fast", "true", tier="smoke"), item("slow", "sleep 0.2", tier="change", budget_s=500),
                   item("odd", "true", tier="change", review=["check me"])])
    m = json.loads((repo.path / "accept.json").read_text())
    (repo.path / "accept.json").write_text(json.dumps(dict(m, draft=True)))
    repo.commit("init")
    assert repo.accept("tune").stdout.strip() == "accept tune: no run history yet. Run: accept run --tier full"
    for _ in range(3):
        repo.accept("run", "--tier", "full")
        repo.write("src/x.ts", str(time.time()))
        repo.accept("run")
    out = repo.accept("tune")
    assert out.returncode == 0
    lines = out.stdout.splitlines()
    assert any(x.startswith("budget_s fast: none -> 5 (1.5x median") for x in lines)
    assert any(x.startswith("budget_s slow: 500 -> 5") for x in lines)
    assert any(x.startswith("budgets.routine_s: 300 -> 5") for x in lines)
    assert any(x.startswith("budgets.full_s: 900 -> 5") for x in lines)
    assert not any("full_usd" in x for x in lines)  # no spend measured: leave the cost budget alone
    assert "review odd: check me" in lines
    assert lines[-1] == "accept tune: 5 change(s) proposed, 1 item(s) need review. Apply with: accept tune --apply"
    assert json.loads((repo.path / "accept.json").read_text())["items"][0].get("budget_s") is None
    out = repo.accept("tune", "--apply")
    assert out.stdout.splitlines()[-1] == "accept tune: applied 5 change(s); draft kept: 1 item(s) need review"
    m = json.loads((repo.path / "accept.json").read_text())
    assert m["draft"] is True and m["items"][0]["budget_s"] == 5 and m["budgets"]["routine_s"] == 5
    m["items"][2].pop("review")
    (repo.path / "accept.json").write_text(json.dumps(m))
    out = repo.accept("tune", "--apply")
    assert out.stdout.splitlines()[-1] == "accept tune: applied 0 change(s); draft cleared"
    assert "draft" not in json.loads((repo.path / "accept.json").read_text())
    assert repo.accept("tune").stdout.strip() == "accept tune: 0 change(s) proposed, 0 item(s) need review"


def test_tune_flags_flaky(repo):
    repo.manifest([item("f", "true", budget_s=5)])
    repo.commit("init")
    add_rows(repo, row(stamp(), "full", [res("f", "pass")], git_head="abc"),
             row(stamp(), "full", [res("f", "fail")], git_head="abc"))
    out = repo.accept("tune")
    assert "flaky f: passed and failed at the same commit" in out.stdout


# ---------------------------------------------------------------- gate

def test_gate(repo):
    repo.manifest([item("g", "true", tier="gate"), item("c", "test ! -e fail.flag", paths=["src/**"])])
    repo.write("src/a.ts", "a")
    repo.write(".gitignore", ".accept/\n")
    repo.commit("init")
    out = repo.accept("gate")
    assert out.returncode == 1 and out.stdout.strip() == \
        "accept gate: no run recorded in this checkout (.accept/ is local to each clone). Run: accept run"
    assert repo.accept("run", "--tier", "gate").returncode == 0
    assert repo.accept("gate").returncode == 1        # a gate run is not enough for the default tier
    assert repo.accept("gate", "--tier", "gate").returncode == 0
    assert repo.accept("run").returncode == 0
    out = repo.accept("gate")
    assert out.returncode == 0 and out.stdout.startswith("accept gate: ok (changed run ")
    assert repo.accept("gate", "--tier", "full").stdout.strip() == \
        "accept gate: no full run for this tree. Run: accept run --tier full"
    # a change after the run invalidates it; committing exactly what was tested does not
    repo.write("src/a.ts", "b")
    assert repo.accept("gate").returncode == 1
    assert repo.accept("run").returncode == 0
    assert repo.accept("gate").returncode == 0
    repo.commit("tested")
    assert repo.accept("gate").returncode == 0
    # a failing run for this tree is not a pass
    repo.write("fail.flag", "x")
    assert repo.accept("run").returncode == 1
    out = repo.accept("gate")
    assert out.returncode == 1 and "did not pass (fail)" in out.stdout and out.stdout.count("\n") == 1


def test_gate_max_age_inconclusive_and_no_gate(repo):
    repo.manifest([item("g", "true", tier="gate"), item("e", "echo 'usage limit'; exit 1", kind="eval", paths=["src/**"])])
    repo.write("src/a.ts", "a")
    repo.commit("init")
    repo.write("src/a.ts", "b")
    assert repo.accept("run").returncode == 3
    out = repo.accept("gate")
    assert out.returncode == 1 and "inconclusive" in out.stdout
    # rewrite: a passing run two hours ago
    rows = repo.history()
    rows[-1]["items"] = [res("g"), res("e")]
    rows[-1]["ts"] = stamp(2 / 24)
    (repo.path / ".accept/history.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    assert repo.accept("gate").returncode == 0
    out = repo.accept("gate", "--max-age-min", "60")
    assert out.returncode == 1 and "in the last 60.0 min" in out.stdout
    assert repo.accept("gate", "--max-age-min", "180").returncode == 0
    # --no-gate run counts only with a passing gate run for the same tree
    rows[-1]["no_gate"] = True
    rows[-1]["items"] = [res("e")]
    (repo.path / ".accept/history.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    assert repo.accept("gate").returncode == 1
    assert repo.accept("run", "--tier", "gate").returncode == 0
    assert repo.accept("gate").returncode == 0


def test_gate_without_manifest(repo):
    repo.commit("init")
    out = repo.accept("gate")
    assert out.returncode == 1 and "no accept.json" in out.stdout


def test_gate_with_run_history_committed(repo):
    repo.manifest([item("c", "true", paths=["src/**"])])
    repo.write("src/a.ts", "a")
    repo.commit("init")
    repo.write("src/a.ts", "b")
    assert repo.accept("run").returncode == 0
    repo.commit("tested, history included")   # commits .accept/ as well
    assert repo.accept("gate").returncode == 0


# ---------------------------------------------------------------- fresh clones

@pytest.mark.parametrize("how", ["wired", "declined", "neither"])
def test_status_fresh_clone_of_an_adopted_project(repo, how):
    """.accept/ is gitignored, so a teammate's clone has no history. Adopted (wired or declined): ok and silent."""
    repo.write("tests/e2e/login_e2e.sh", "curl -sf $BASE_URL\n")
    repo.manifest([item("login", "bash tests/e2e/login_e2e.sh", paths=["src/**"])],
                  **({"wire": "declined"} if how == "declined" else {}))
    if how == "wired":
        repo.write("deploy.sh", "#!/bin/sh\nscripts/accept run\nrsync -a dist/ host:\n")
    repo.commit("init")
    got = status(repo)
    assert got["local_history"] is False and got["wire_declined"] is (how == "declined")
    if how == "neither":
        assert got["state"] == "stale" and got["fix"] == "accept run --tier full"
        return
    assert got["state"] == "ok" and got["message"] == "" and plain_status(repo) == ""
    # once this checkout has history, staleness applies again
    add_rows(repo, row(stamp(), "changed"))
    got = status(repo)
    assert got["local_history"] is True and got["state"] == "stale" and got["summary"] == "No full run recorded yet."


# ---------------------------------------------------------------- evaluator notice

HEAD = {"score": 8.0, "provisional": False, "top_action": None, "top_gain": None, "unresolved_escapes": []}


def test_decide_notice_score_drop_ratchet_and_recovery(mod):
    st = {}
    n, st = mod.decide_notice(dict(HEAD, score=8.0), st)
    assert n is None and st["ref_score"] == 8.0
    n, st = mod.decide_notice(dict(HEAD, score=8.6), st)            # improvements raise the reference
    assert n is None and st["ref_score"] == 8.6
    n, st = mod.decide_notice(dict(HEAD, score=7.7), st)            # 0.9 below: not worth a line
    assert n is None
    n, st = mod.decide_notice(dict(HEAD, score=7.5, provisional=True), st)   # provisional scores never count
    assert n is None and st["ref_score"] == 8.6
    n, st = mod.decide_notice(dict(HEAD, score=7.6), st)
    assert n["reason"] == "score_drop" and n["fix"] == "accept eval" and "8.6 to 7.6" in n["summary"]
    key = n["key"]
    n, st = mod.decide_notice(dict(HEAD, score=7.0), st)            # still down: same notice, same key
    assert n["key"] == key and "8.6 to 7.0" in n["summary"]
    n, st = mod.decide_notice(dict(HEAD, score=7.7), st)            # recovered to within 1.0
    assert n is None and st["drop"] is None


def test_decide_notice_escape_first_then_action(mod):
    act = "set budget_s on 2 item(s) (`accept tune --apply` sets them from run history): a, b"
    n, _ = mod.decide_notice(dict(HEAD, top_action=act, top_gain=0.9), {})
    assert n is None
    n, _ = mod.decide_notice(dict(HEAD, top_action=act, top_gain=1.2), {})
    assert n["reason"] == "action" and n["fix"] == "accept tune --apply" and "+1.2" in n["summary"]
    n, _ = mod.decide_notice(dict(HEAD, top_action="x: never produced a verdict. Open its last log", top_gain=1.5), {})
    assert n["fix"] == "accept eval"
    esc = [{"id": "api", "learned": False}]
    n, _ = mod.decide_notice(dict(HEAD, score=4.0, unresolved_escapes=esc, top_action=act, top_gain=3.0), {"ref_score": 8.0})
    assert n["reason"] == "escape" and n["fix"] == "accept learn" and "api" in n["summary"]
    n, _ = mod.decide_notice(dict(HEAD, unresolved_escapes=[{"id": "api", "learned": True}]), {})
    assert n["fix"] == "accept run --tier full"


def notice_repo(repo, **settings):
    """c is mapped to src/a/**; routine runs change src/b only, so selection skips c; then c fails in a full run."""
    repo.manifest([item("g", "true", tier="gate"), item("c", "test ! -e fail.flag", paths=["src/a/**"]),
                   item("d", "true", paths=["src/b/**"])], **settings)
    repo.write("src/a/x.py")
    repo.write("src/b/y.py")
    repo.write(".gitignore", ".accept/\n")
    repo.commit("init")
    assert repo.accept("run", "--tier", "full").returncode == 0
    for n in range(2):
        repo.write("src/b/y.py", f"{n}\n")
        repo.commit(f"b{n}")
        assert repo.accept("run", "--base", "HEAD~1").returncode == 0
    repo.write("fail.flag")


def test_run_prints_the_eval_notice_once_and_status_shows_it(repo):
    notice_repo(repo)
    last = json.loads((repo.path / ".accept" / "eval-last.json").read_text())
    assert last["current"]["score"] is not None and last["notice"] is None and last["previous"]
    assert last["current"]["ms"] < 2000
    out = repo.accept("run", "--tier", "full")
    assert out.returncode == 1
    lines = out.stdout.splitlines()
    assert lines[-1] == ("accept eval: unresolved escape (c failed in a full run after selection skipped it; "
                         "score capped at 4). Run: accept run --tier full")
    assert sum(l.startswith("accept eval:") for l in lines) == 1
    got = status(repo)
    assert got["eval_notice"]["reason"] == "escape" and got["state"] == "ok"   # the rule was learned automatically
    assert plain_status(repo).splitlines() == [lines[-1]]
    out = repo.accept("run", "--tier", "full")                     # still failing: not news, no second line
    assert not any(l.startswith("accept eval:") for l in out.stdout.splitlines())
    (repo.path / "fail.flag").unlink()
    out = repo.accept("run", "--tier", "full")
    assert out.returncode == 0 and not any(l.startswith("accept eval:") for l in out.stdout.splitlines())
    assert status(repo)["eval_notice"] is None and plain_status(repo) == ""


def test_eval_notice_can_be_turned_off(repo):
    notice_repo(repo, eval_notice=False)
    out = repo.accept("run", "--tier", "full")
    assert not any(l.startswith("accept eval:") for l in out.stdout.splitlines())
    assert not (repo.path / ".accept" / "eval-last.json").exists()
    assert status(repo)["eval_notice"] is None


def test_eval_notice_never_breaks_a_run(repo, tmp_path):
    """A missing or broken accept-eval, or history too large to evaluate quickly: the run is unaffected."""
    bindir = tmp_path / "bin"
    bindir.mkdir()
    shutil.copy(ACCEPT, bindir / "accept")
    (bindir / "accept-eval").write_text("raise RuntimeError('boom')\n")
    repo.manifest([item("g", "true", tier="gate")])
    repo.commit("init")
    out = subprocess.run([sys.executable, str(bindir / "accept"), "run", "--tier", "full"], cwd=repo.path, env=repo.env,
                         capture_output=True, text=True)
    assert out.returncode == 0 and "accept eval" not in out.stdout and out.stderr == ""
    last = json.loads((repo.path / ".accept" / "eval-last.json").read_text())
    assert "boom" in last["skipped"]["why"]
    (bindir / "accept-eval").unlink()
    assert subprocess.run([sys.executable, str(bindir / "accept"), "run", "--tier", "full"], cwd=repo.path,
                          env=repo.env, capture_output=True, text=True).returncode == 0
    with open(repo.path / ".accept" / "history.jsonl", "a") as fh:
        fh.write(" " * 2_100_000 + "\n")
    assert repo.accept("run", "--tier", "full").returncode == 0
    assert "history over" in json.loads((repo.path / ".accept" / "eval-last.json").read_text())["skipped"]["why"]
