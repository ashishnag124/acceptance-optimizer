"""Tests for bin/accept-eval. Offline, synthetic data in tmp_path."""
import importlib.machinery, importlib.util, json, subprocess, sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parent.parent / "bin" / "accept-eval"
_loader = importlib.machinery.SourceFileLoader("accept_eval", str(SCRIPT))
_spec = importlib.util.spec_from_loader("accept_eval", _loader)
ev = importlib.util.module_from_spec(_spec)
_loader.exec_module(ev)

MANIFEST = {
    "version": 1,
    "settings": {"lanes": 4, "eval_lanes": 2},
    "budgets": {"routine_s": 900, "full_s": 1200, "full_usd": 5},
    "baseline": {"wall_s": 2820, "usd": 6.5, "note": "measured before adoption"},
    "items": [
        {"id": "unit", "cmd": "pytest -q", "tier": "gate", "kind": "scripted"},
        {"id": "smoke", "cmd": "bash e2e/smoke.sh", "tier": "smoke", "kind": "scripted", "budget_s": 60},
        {"id": "api", "cmd": "bash e2e/api.sh", "tier": "change", "kind": "scripted", "paths": ["src/api/**"], "budget_s": 300},
        {"id": "ui", "cmd": "npx playwright test e2e/ui.spec.ts", "tier": "change", "kind": "scripted", "paths": ["src/ui/**"], "budget_s": 400},
        {"id": "judge", "cmd": "bash e2e/judge.sh", "tier": "change", "kind": "eval", "paths": ["src/prompts/**"],
         "budget_s": 600, "max_usd": 2},
        {"id": "vendor", "cmd": "bash e2e/vendor.sh", "tier": "scheduled", "kind": "scripted"},
    ],
}


def P(iid, s, outcome="pass", usd=0.0, why="", **kw):
    return {"id": iid, "outcome": outcome, "s": s, "usd": usd, "why": why, **kw}


def full_run(ts, judge_usd=1.5, api="pass", **kw):
    return {"ts": ts, "tier": "full", "wall_s": 560, "usd": judge_usd,
            "items": [P("unit", 20), P("smoke", 40), P("api", 200, api), P("ui", 300), P("judge", 500, usd=judge_usd)], **kw}


C1 = {"ts": "20261202T100000", "tier": "changed", "wall_s": 260, "usd": 0.0, "skipped_by_selection": ["ui", "judge"],
      "items": [P("unit", 20), P("smoke", 40), P("api", 200)]}
C2 = {"ts": "20261203T100000", "tier": "changed", "wall_s": 60, "usd": 0.0, "skipped_by_selection": ["api", "ui", "judge"],
      "items": [P("unit", 20), P("smoke", 40)]}
C3 = {"ts": "20261204T100000", "tier": "changed", "wall_s": 20, "usd": 0.0, "skipped_by_selection": ["ui", "judge"],
      "items": [P("unit", 20, "fail", why="exit 1"), P("smoke", 0, "skipped", why="the gate failed"),
                P("api", 0, "skipped", why="the gate failed")]}
C4 = {"ts": "20261205T100000", "tier": "changed", "wall_s": 560, "usd": 1.5, "skipped_by_selection": ["api"],
      "items": [P("unit", 20), P("smoke", 40), P("ui", 300), P("judge", 500, usd=1.5)]}
KNOWN = [full_run("20261201T100000"), full_run("20261201T120000"), C1, C2, C3, C4]


def make(tmp_path, rows, manifest=MANIFEST, profile=None, runs=None):
    (tmp_path / ".accept").mkdir(exist_ok=True)
    if manifest is not None:
        (tmp_path / "accept.json").write_text(json.dumps(manifest))
    (tmp_path / ".accept" / "history.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    if profile is not None:
        (tmp_path / ".accept" / "profile.json").write_text(json.dumps(profile))
    for ts, files in (runs or {}).items():
        d = tmp_path / ".accept" / "runs" / ts
        d.mkdir(parents=True, exist_ok=True)
        for name, size in files.items():
            (d / name).write_text("x" * size)
    return tmp_path


def run_cli(root, *args):
    return subprocess.run([sys.executable, str(SCRIPT), "--root", str(root), *args], capture_output=True, text=True)


# ---------------------------------------------------------------- arithmetic on a known history

def test_known_history_time(tmp_path):
    res = ev.evaluate(make(tmp_path, KNOWN))
    t = res["time"]
    assert t["routine_runs"] == 4
    assert t["baseline_estimated_s"] == 1060.0          # 20+40+200+300+500; vendor (scheduled) excluded
    assert t["baseline_items"] == 5 and t["baseline_items_measured"] == 5 and not t["baseline_is_lower_bound"]
    assert t["actual_median_s"] == 160.0                # median of 260, 60, 20, 560
    e = t["estimated"]
    assert e["total_saved_s"] == 3340.0                 # 4*1060 - 900
    assert e["per_run_median_saved_s"] == 900.0         # median of 800, 1000, 1040, 500
    assert e["pct"] == round(3340 / 4240, 4)
    assert e["sources_s"] == {"selection": 2800.0, "fail_fast": 240.0, "other_not_run": 0.0,
                              "duration_variance": 0.0, "parallelism": 300.0}
    assert sum(e["sources_s"].values()) == e["total_saved_s"]   # sources reconcile, no double counting
    m = t["measured_baseline"]
    assert m["total_saved_s"] == 4 * 2820 - 900
    assert m["pct"] == round(10380 / 11280, 4)


def test_known_history_spend_and_score(tmp_path):
    res = ev.evaluate(make(tmp_path, KNOWN))
    c = res["test_run_spend"]
    assert c["usd_status"] == "measured"
    assert c["baseline_usd_per_run"] == 1.5
    assert c["actual_usd_total"] == 1.5
    assert c["estimated"]["total_saved_usd"] == 4.5 and c["estimated"]["pct"] == 0.75
    assert c["measured_baseline"]["total_saved_usd"] == 24.5
    assert c["tokens_status"] == "not recorded"
    s = res["score"]
    subs = {k: v["score"] for k, v in s["subs"].items()}
    # time uses the smaller (conservative) of the two baselines: 0.7877 -> 10*0.7877/0.9
    assert subs == {"time": 8.8, "cost": 8.3, "quality": 10.0, "reliability": 10.0, "hygiene": 9.6}
    expected = (0.25 * 10 * (3340 / 4240) / 0.9 + 0.20 * 10 * 0.75 / 0.9 + 0.30 * 10 + 0.15 * 10 + 0.10 * 9.6)
    assert s["total"] == round(expected, 1) == 9.3
    assert s["status"] == "final" and not s["provisional_reasons"]
    assert s["binding_cap"] is None


def test_default_report_is_short_and_labelled(tmp_path):
    p = run_cli(make(tmp_path, KNOWN))
    assert p.returncode == 0, p.stderr
    out = p.stdout
    assert len(out.splitlines()) <= 40
    assert "SCORE 9.3/10" in out
    assert "tokens: not recorded" in out
    assert "ESTIMATE" in out and "measured" in out


# ---------------------------------------------------------------- honesty about missing data

def test_missing_token_and_byte_fields_say_not_recorded(tmp_path):
    res = ev.evaluate(make(tmp_path, KNOWN))
    assert res["test_run_spend"]["tokens_status"] == "not recorded"
    assert "estimated_tokens_saved_total" not in res["test_run_spend"]
    assert res["agent_context"]["status"] == "not recorded"
    out = ev.report(res)
    assert "not recorded" in out
    assert "saved ~" not in out          # no agent-context saving invented


def test_missing_usd_is_not_recorded_not_zero(tmp_path):
    rows = json.loads(json.dumps(KNOWN))
    for r in rows:
        r.pop("usd", None)
        for i in r["items"]:
            i.pop("usd", None)
    res = ev.evaluate(make(tmp_path, rows))
    c = res["test_run_spend"]
    assert c["usd_status"] == "not recorded"
    assert "estimated" not in c
    assert res["score"]["subs"]["cost"]["status"] == "insufficient data"
    assert res["score"]["status"] == "provisional"


def test_manifest_baseline_zero_tokens_means_unmeasured(tmp_path):
    rows = json.loads(json.dumps(KNOWN))
    for r in rows:
        r["tokens_in"], r["tokens_out"] = 0, 0
        for i in r["items"]:
            if i["id"] == "judge" and i["outcome"] == "pass":
                i["tokens_in"], i["tokens_out"] = 9000, 1000
                r["tokens_in"], r["tokens_out"] = 9000, 1000
    m = json.loads(json.dumps(MANIFEST))
    m["baseline"]["tokens"] = 0
    res = ev.evaluate(make(tmp_path, rows, manifest=m))
    c = res["test_run_spend"]
    assert c["tokens_status"] == "measured"
    assert c["actual_tokens_total"] == 10000
    assert c["baseline_tokens_per_run"] == 10000
    assert c["estimated_tokens_saved_total"] == 30000
    assert "tokens_per_run" not in c.get("measured_baseline", {})


def test_agent_context_bytes_over_four(tmp_path):
    runs = {C1["ts"]: {"summary.md": 400, "unit.log": 4000, "smoke.log": 8000, "api.log": 20000}}
    for r in KNOWN[:2]:
        runs[r["ts"]] = {"ui.log": 40000, "judge.log": 100000}
    res = ev.evaluate(make(tmp_path, KNOWN, runs=runs))
    x = res["agent_context"]
    assert x["runs_with_data"] == 1                     # only C1 has summary + every executed log
    assert x["saved_tokens_vs_run_logs_est"] == (32000 - 400) // 4
    assert x["saved_tokens_vs_all_logs_est"] == (32000 + 40000 + 100000 - 400) // 4
    assert x["status"].startswith("estimated")


# ---------------------------------------------------------------- quality

def test_escape_is_detected_and_caps_score(tmp_path):
    # api passed in C1, was left out by selection in C2 (which had no failures), then failed in a full run.
    rows = [full_run("20261201T100000"), full_run("20261201T120000"), C1, C2,
            full_run("20261203T200000", api="fail"), C4, C1 | {"ts": "20261206T100000"}]
    res = ev.evaluate(make(tmp_path, rows))
    esc = res["quality"]["escapes"]
    assert [(e["item"], e["last_pass"], e["skipped_in"]) for e in esc] == [("api", C1["ts"], [C2["ts"]])]
    s = res["score"]
    assert s["subs"]["quality"]["score"] == 6.0
    assert s["total"] <= 4.0
    assert s["binding_cap"]["cap"] == 4.0 and "escape" in s["binding_cap"]["why"]
    assert any("api" in a["action"] for a in res["actions"])


ESCAPE_ROWS = [full_run("20261201T100000"), full_run("20261201T120000"), C1,
               C2 | {"changed_paths": ["src/vendor/limits.py", "docs/x.md"]}]


def test_learned_escape_keeps_cap_until_a_full_run_passes(tmp_path):
    # the full run that caught it learned the rule, but no later full run has passed api yet: still capped
    rows = ESCAPE_ROWS + [full_run("20261203T200000", api="fail", learned=[{"id": "api", "paths": ["src/vendor/**"]}]),
                          C4, C1 | {"ts": "20261206T100000"}]
    res = ev.evaluate(make(tmp_path, rows))
    [e] = res["quality"]["escapes"]
    assert e["learned"] and e["learned_from"] == "run record" and not e["resolved"] and e["verified_in"] is None
    assert res["score"]["binding_cap"]["cap"] == 4.0
    assert any("api" in a["action"] and "accept run --tier full" in a["action"] for a in res["actions"])
    assert "rule learned, not yet passed" in ev.report(res)


def test_learned_and_verified_escape_lifts_the_cap(tmp_path):
    rows = ESCAPE_ROWS + [full_run("20261203T200000", api="fail", learned=[{"id": "api", "paths": ["src/vendor/**"]}]),
                          C4, C1 | {"ts": "20261206T100000"}, full_run("20261207T100000")]
    res = ev.evaluate(make(tmp_path, rows))
    [e] = res["quality"]["escapes"]
    assert e["resolved"] and e["verified_in"] == "20261207T100000"
    s = res["score"]
    assert s["subs"]["quality"]["score"] == 6.0  # the escape still counts against quality
    assert all(c["cap"] != 4.0 for c in s["caps"]) and s["total"] > 4.0
    assert s["total"] <= 9.0  # quality + 3
    assert "resolved, rule learned, passed in full 20261207T100000" in ev.report(res)
    assert not [a for a in res["anomalies"] if a["kind"] == "escape"]


def test_escape_rule_found_in_manifest_counts_as_learned(tmp_path):
    # `accept learn` by hand (no `learned` in any run record): the item's paths now cover what the skipping run changed
    m = json.loads(json.dumps(MANIFEST))
    m["items"][2]["paths"] = ["src/api/**", "src/vendor/**"]
    rows = ESCAPE_ROWS + [full_run("20261203T200000", api="fail"), C4, full_run("20261207T100000")]
    [e] = ev.evaluate(make(tmp_path, rows, manifest=m))["quality"]["escapes"]
    assert e["learned"] and e["learned_from"] == "accept.json" and e["resolved"]
    # without the rule, a later passing full run alone does not resolve it
    [e] = ev.evaluate(make(tmp_path, rows))["quality"]["escapes"]
    assert not e["learned"] and not e["resolved"]
    assert ev.evaluate(make(tmp_path, rows))["score"]["binding_cap"]["cap"] == 4.0


def test_no_escape_when_routine_run_ran_the_item(tmp_path):
    # api executed (and passed) in C1 right before the failing full run: nothing skipped it since -> not an escape.
    rows = [full_run("20261201T100000"), C1, full_run("20261202T200000", api="fail"), C2, C4]
    res = ev.evaluate(make(tmp_path, rows))
    assert res["quality"]["escapes"] == []


def test_no_escape_when_skipping_run_failed(tmp_path):
    # C3 left api out but itself failed (so it would not have let the change through) -> conservative: not an escape.
    c3 = C3 | {"skipped_by_selection": ["api", "ui", "judge"], "items": [P("unit", 20, "fail")]}
    rows = [full_run("20261201T100000"), C1, c3, full_run("20261204T200000", api="fail")]
    res = ev.evaluate(make(tmp_path, rows))
    assert res["quality"]["escapes"] == []


def test_no_full_run_caps_score(tmp_path):
    rows = [C1, C2, C4, C1 | {"ts": "20261206T100000"}]
    res = ev.evaluate(make(tmp_path, rows))
    s = res["score"]
    assert res["quality"]["full_runs_total"] == 0
    assert s["subs"]["quality"]["score"] == 2.0
    assert s["total"] <= 5.0


def test_flaky_and_no_verdict(tmp_path):
    rows = json.loads(json.dumps(KNOWN))
    for r in rows:
        r["git_head"] = "abc"
    rows[1]["items"][2]["outcome"] = "fail"   # api fails in one full run, passes in the other, same head -> flaky
    # unit fails in C3 at the same head too, but routine runs are excluded (uncommitted edits)
    for r in rows:
        for i in r["items"]:
            if i["id"] == "judge":
                i["outcome"], i["why"] = "inconclusive", "'usage limit' in output"
    res = ev.evaluate(make(tmp_path, rows))
    q = res["quality"]
    assert q["flaky"] == ["api"]
    assert q["no_verdict"] == ["judge"]
    assert q["inconclusive"] == 3 and q["executions"] == 20
    assert res["score"]["subs"]["reliability"]["score"] == round(10 - 20 * 0.15 - 2 - 2, 1)
    assert any(a["kind"] == "no_verdict" for a in res["anomalies"])


def test_hygiene_eval_in_smoke_and_overrun(tmp_path):
    m = json.loads(json.dumps(MANIFEST))
    m["items"][4]["tier"] = "smoke"
    m["items"][3]["budget_s"] = 100           # ui median 300 > 110
    res = ev.evaluate(make(tmp_path, KNOWN, manifest=m))
    q = res["quality"]
    assert q["evals_in_gate_smoke"] == ["judge"]
    assert {o["item"] for o in q["budget_overruns"]} == {"ui"}


def test_untracked_acceptance_file(tmp_path):
    prof = {"acceptance": [{"file": "e2e/api.sh"}, {"file": "e2e/smoke.sh"}, {"file": "e2e/new.spec.ts"}, {"file": "e2e/ui.spec.ts"}]}
    res = ev.evaluate(make(tmp_path, KNOWN, profile=prof))
    assert res["quality"]["untracked_files"] == ["e2e/new.spec.ts"]
    assert res["quality"]["tracked_share"] == 0.75
    assert res["score"]["subs"]["quality"]["score"] == 9.0


# ---------------------------------------------------------------- insufficient data, old formats, CLI

def test_insufficient_history_is_provisional(tmp_path):
    res = ev.evaluate(make(tmp_path, [full_run("20261201T100000")]))
    s = res["score"]
    assert s["status"] == "provisional"
    assert set(s["provisional_reasons"]) >= {"time", "cost", "quality", "reliability"}
    assert s["subs"]["time"]["status"] == "insufficient data"
    assert s["total"] is not None and s["total"] <= 5.0
    out = ev.report(res)
    assert "PROVISIONAL" in out


def test_empty_history(tmp_path):
    res = ev.evaluate(make(tmp_path, []))
    assert res["score"]["total"] is None
    assert "insufficient data" in ev.report(res)
    p = run_cli(tmp_path, "--min-score", "1")
    assert p.returncode == 1 and "no score" in p.stderr
    p = run_cli(tmp_path)   # a fresh clone: one clear line, not an empty report
    assert p.returncode == 0 and p.stdout.count("\n") == 1 and "local to each clone" in p.stdout
    assert json.loads(run_cli(tmp_path, "--json").stdout)["runs_total"] == 0


def test_old_format_rows_do_not_crash(tmp_path):
    old = [{"ts": "20261101T000000", "tier": "full", "wall_s": 500, "usd": 1.0,
            "items": [{"id": i, "outcome": "pass", "s": 10, "usd": 0, "why": ""} for i in ("unit", "smoke", "api", "ui")]
            + [{"id": "judge", "outcome": "pass", "s": 400, "usd": 1.0, "why": ""}]},
           {"ts": "20261102T000000", "tier": "changed", "wall_s": 30, "usd": 0,
            "items": [{"id": "unit", "outcome": "pass", "s": 10, "usd": 0, "why": ""},
                      {"id": "smoke", "outcome": "pass", "s": 10, "usd": 0, "why": ""}]},
           {"items": [{"id": "unit", "outcome": "pass"}, {"bogus": 1}, "junk"]},   # missing nearly everything
           {"ts": "20261103T000000", "tier": "full", "wall_s": 500, "usd": 1.0,
            "items": [{"id": "api", "outcome": "fail", "s": 10, "usd": 0, "why": "exit 1"}]}]
    root = make(tmp_path, old)
    with open(root / ".accept" / "history.jsonl", "a") as fh:
        fh.write("not json\n[1,2]\n")
    res = ev.evaluate(root)
    assert res["runs_total"] == 4
    # old rows have no skipped_by_selection: api, absent from the changed run, was inferred as left out
    assert [e["item"] for e in res["quality"]["escapes"]] == ["api"]
    assert any("unreadable" in n for n in res["notes"])
    ev.report(res)
    ev.markdown(res)
    p = run_cli(root, "--json")
    assert p.returncode == 0, p.stderr
    json.loads(p.stdout)


def test_no_manifest_falls_back_to_history(tmp_path):
    res = ev.evaluate(make(tmp_path, KNOWN, manifest=None))
    assert res["item_source"] == "history"
    assert res["time"]["baseline_estimated_s"] == 1060.0


def test_since_window(tmp_path):
    root = make(tmp_path, KNOWN)
    res = ev.evaluate(root, "2")
    assert res["runs_in_window"] == 2 and res["time"]["routine_runs"] == 2
    res = ev.evaluate(root, "2026-12-03")
    assert res["runs_in_window"] == 3
    # baseline medians still come from the whole history
    assert res["time"]["baseline_estimated_s"] == 1060.0


def test_cli_min_score_and_md(tmp_path):
    root = make(tmp_path, KNOWN)
    md = tmp_path / "r.md"
    assert run_cli(root, "--min-score", "9", "--md", str(md)).returncode == 0
    assert md.read_text().startswith("# Acceptance evaluation")
    p = run_cli(root, "--min-score", "9.5")
    assert p.returncode == 1 and "below" in p.stderr


def test_actions_name_item_and_gain(tmp_path):
    res = ev.evaluate(make(tmp_path, KNOWN))
    top = res["actions"][0]
    # judge half as often: est 0.75 -> (4.5+0.75)/6 = 0.875, measured (24.5+0.75)/26 = 0.971; min 0.875
    # cost 8.33 -> 9.72, x0.20 -> +0.28; total 9.31 -> 9.59, rounded 9.3 -> 9.6
    assert top["action"].startswith("judge:") and top["gain"] == 0.3


def test_null_tokens_are_not_recorded(tmp_path):
    # Contract with bin/accept: tokens_in/tokens_out are null when an item reported no token counts.
    rows = json.loads(json.dumps(KNOWN))
    for r in rows:
        r["tokens_in"], r["tokens_out"] = None, None
        for i in r["items"]:
            i["tokens_in"], i["tokens_out"] = None, None
    c = ev.evaluate(make(tmp_path, rows))["test_run_spend"]
    assert c["tokens_status"] == "not recorded"          # C4 ran judge, whose tokens are null -> unknown
    assert "estimated_tokens_saved_total" not in c
    rows = [r for r in rows if r["ts"] != C4["ts"]]
    c = ev.evaluate(make(tmp_path, rows))["test_run_spend"]
    assert c["tokens_status"] == "measured" and c["actual_tokens_total"] == 0   # no eval ran: 0 is a measurement
    assert "estimated_tokens_saved_total" not in c       # but the baseline is unknown


def test_recorded_tokens_including_zero_are_measured(tmp_path):
    rows = json.loads(json.dumps(KNOWN))
    for r in rows:
        for i in r["items"]:
            i["tokens_in"], i["tokens_out"] = (9000, 1000) if i["id"] == "judge" else (None, None)
    c = ev.evaluate(make(tmp_path, rows))["test_run_spend"]
    assert c["tokens_status"] == "measured" and c["actual_tokens_total"] == 10000
    assert c["baseline_tokens_per_run"] == 10000 and c["estimated_tokens_saved_total"] == 30000
    # rows written before token recording (no token fields at all) stay "not recorded"
    rows = [r for r in json.loads(json.dumps(KNOWN)) if r["ts"] != C4["ts"]]
    assert ev.evaluate(make(tmp_path, rows))["test_run_spend"]["tokens_status"] == "not recorded"


def test_inconclusive_eval_without_result_counts_zero_tokens(tmp_path):
    rows = json.loads(json.dumps(KNOWN))
    for r in rows:
        r["tokens_in"] = r["tokens_out"] = None
        for i in r["items"]:
            i["tokens_in"], i["tokens_out"] = (9000, 1000) if i["id"] == "judge" else (None, None)
    c4 = rows[-1]
    j = next(i for i in c4["items"] if i["id"] == "judge")
    j.update(outcome="inconclusive", usd=0.0, tokens_in=None, tokens_out=None, why="'usage limit' in output")
    c4["usd"] = 0.0
    c = ev.evaluate(make(tmp_path, rows))["test_run_spend"]
    assert c["tokens_status"] == "measured" and c["actual_tokens_total"] == 0
    assert c["tokens_zero_no_result"] == ["judge@" + C4["ts"]]
    j.update(usd=0.4)   # it cost money, so it did get a result: its tokens are simply not recorded
    c = ev.evaluate(make(tmp_path, rows))["test_run_spend"]
    assert c["tokens_status"] == "not recorded" and c["tokens_unrecorded_runs"] == [C4["ts"]]


def test_min_score_provisional_needs_strict(tmp_path):
    root = make(tmp_path, [full_run("20261201T100000")])   # one run: provisional, capped at 5
    res = ev.evaluate(root)
    assert res["score"]["status"] == "provisional" and res["score"]["total"] < 9
    p = run_cli(root, "--min-score", "9")
    assert p.returncode == 0 and "provisional" in p.stderr and "--strict" in p.stderr
    p = run_cli(root, "--min-score", "9", "--strict")
    assert p.returncode == 1 and "below" in p.stderr
    assert run_cli(root, "--min-score", "1", "--strict").returncode == 0
