"""Mixed attacker population (--attack-surface-mix, MTD_MECHANISM_REDESIGN §9 (d)) on the synthetic CLI fixture:
each type uses the effect rows of its own standing, its own timing fields, and is reported per type."""
import json
import subprocess
import sys
from pathlib import Path

import pandas as pd
import pytest

pytest.importorskip("torch")
ROOT = Path(__file__).resolve().parents[1]
FX = ROOT / "tests" / "fixtures" / "cli_smoke"


def inputs(tmp):
    eff = json.loads((FX / "eff.json").read_text())
    rows = [r for r in eff["rows"] if not r["mech"].startswith("src_quarantine")]
    q = [r for r in eff["rows"] if r["mech"].startswith("src_quarantine")]
    # the source ACL stops every outsider step and no member step (the member is allow-listed)
    rows += [dict(r, achieved=False, standing="outsider") for r in q] + [dict(r, achieved=True, standing="member")
                                                                         for r in q]
    (tmp / "eff.json").write_text(json.dumps({**eff, "rows": rows}))
    tm = json.loads((FX / "tm2.json").read_text())
    tm["recon_s_wifi_member"] = {"samples": [36.0, 38.0]}
    tm["p_learn"]["fullscan_wifi"] = {m: {"p": 0.5} for m in tm["p_learn"]["fullscan"]}
    tm["relearn_s_member"] = {"ip_shuffle": {"samples": [30.3, 39.5]}}
    tm["recon"].update({k + "_m": v for k, v in list(tm["recon"].items())})     # typed copies of the runs
    (tmp / "tm.json").write_text(json.dumps(tm))
    return tmp / "eff.json", tmp / "tm.json"


def cli(tmp, pred, *args):
    eff, tm = inputs(tmp)
    cmd = [sys.executable, str(ROOT / "mtd" / "multi_mtd_ppo.py"), "--pred", str(pred), "--effect", str(eff),
           "--resources", str(FX / "res.json"), "--timing-model", str(tm), "--stop-rule", "first_contact",
           "--budgets", "0.5", "--seeds", "1", "--iters", "1", "--eval-reps", "4", "--action-space", "rate",
           "--exclude", "fc_stream_div", "--effect-capability", "fullscan", "--force-on", "src_quarantine@1.0",
           "--out", str(tmp / "o"), *args]
    return subprocess.run(cmd, capture_output=True, text=True)


def test_mix_uses_each_standings_rows_and_reports_per_type(tmp_path):
    r = cli(tmp_path, FX / "pred.csv", "--attack-surface-mix", "outsider_active:0.5,member_active:0.5")
    assert r.returncode == 0, r.stderr[-2000:]
    rep = json.loads((tmp_path / "o" / "multi_mtd_ppo_report.json").read_text())
    bt = rep["baselines"]["no_mtd"]["by_type"]
    assert set(bt) == {"outsider_active", "member_active"}
    assert bt["outsider_active"]["breach"] < bt["member_active"]["breach"]     # the forced ACL stops only outsiders
    txt = json.dumps(rep)
    assert "measured recon_s_wifi_member" in txt and "relearn_s_member" in txt


def test_mix_refusals(tmp_path):
    r = cli(tmp_path, FX / "pred.csv", "--attack-surface-mix", "outsider_active:0.5,member_active:0.4")
    assert r.returncode != 0 and "summing to 1" in r.stderr
    r = cli(tmp_path, FX / "pred.csv", "--attack-surface-mix", "outsider_active:0.5,member_active:0.5",
            "--effect-standing", "member")
    assert r.returncode != 0 and "sets the profiles" in r.stderr


def test_typed_traces_weight_types_by_replays(tmp_path):
    d = pd.read_csv(FX / "pred.csv")
    m = d.copy()
    m["run_id"] = m["run_id"].astype(str) + "_m"
    d["attacker_type"], m["attacker_type"] = "outsider_active", "member_active"
    pd.concat([d, m]).to_csv(tmp_path / "pred.csv", index=False)
    r = cli(tmp_path, tmp_path / "pred.csv", "--attack-surface-mix", "outsider_active:0.25,member_active:0.75")
    if r.returncode != 0 and "no held-out run of type" in r.stderr:
        pytest.skip("the fixture's split left one type without a held-out run")
    assert r.returncode == 0, r.stderr[-2000:]
    rep = json.loads((tmp_path / "o" / "multi_mtd_ppo_report.json").read_text())
    bt = rep["baselines"]["no_mtd"]["by_type"]
    share = bt["member_active"]["n"] / (bt["member_active"]["n"] + bt["outsider_active"]["n"])
    assert abs(share - 0.75) < 0.15


def test_each_type_is_checked_only_on_its_own_techniques(tmp_path):
    # member traces without mode_inject, and no member-standing reference for mode_inject: the member type must not
    # be refused for cells it never meets (PC dry run: member traces have no link_flood)
    d = pd.read_csv(FX / "pred.csv")
    m = d.copy()
    m["run_id"] = m["run_id"].astype(str) + "_m"
    m = m[m["label"] != "mode_inject"]
    m["path"] = "recon_scan>mavlink_fingerprint"
    d["attacker_type"], m["attacker_type"] = "outsider_active", "member_active"
    pd.concat([d, m]).to_csv(tmp_path / "pred.csv", index=False)
    eff, tm = inputs(tmp_path)
    e = json.loads(eff.read_text())
    e["rows"] = [dict(r, standing="outsider") if r["tech"] == "mode_inject" and "standing" not in r else r
                 for r in e["rows"]]
    e["rows"] = [r for r in e["rows"] if not (r["tech"] == "mode_inject" and r.get("standing") == "member")]
    eff2 = tmp_path / "eff2.json"
    eff2.write_text(json.dumps(e))
    r = cli(tmp_path, tmp_path / "pred.csv", "--attack-surface-mix", "outsider_active:0.5,member_active:0.5",
            "--effect", str(eff2))
    if r.returncode != 0 and "no held-out run of type" in r.stderr:
        pytest.skip("the fixture's split left one type without a held-out run")
    assert r.returncode == 0, r.stderr[-2000:]
