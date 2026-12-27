"""§29 E-D metrics (tools/ed_eval.py) on small synthetic per-window tables."""
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import ed_eval as ed  # noqa: E402

TECHS = ["benign", "recon_scan", "mavlink_fingerprint", "param_extract"]


def onehot(t, eps=0.0):
    p = np.full(len(TECHS), eps)
    p[TECHS.index(t)] = 1.0 - eps * (len(TECHS) - 1)
    return p


def cell(cid, spec, labels, preds, attack="param_extract", probs=None):
    rows = []
    for w, (y, h) in enumerate(zip(labels, preds)):
        p = probs[w] if probs is not None else onehot(h)
        r = {"cell_id": cid, "spec": spec, "w": w, "label": y, "stage": ed.stage_of()[y], "attack": attack,
             "run_id": f"eb_s1_{cid}", "kind": "eb_cell", "br_pkts": 10 + w, "u_rate_limit": 0.5}
        r.update({f"pt_{t}": p[i] for i, t in enumerate(TECHS)})
        rows.append(r)
    return pd.DataFrame(rows)


def test_argmax_and_tech_block():
    d = cell("none__param_extract__r0", "none", ["benign", "recon_scan", "param_extract", "param_extract"],
             ["benign", "recon_scan", "recon_scan", "param_extract"])
    b = ed.tech_block(d)
    assert b["tech_acc"] == pytest.approx(0.75)
    # labels benign, recon, param; F1: benign 1, recon 2/3, param 2/3
    assert b["tech_macro_f1"] == pytest.approx((1 + 2 / 3 + 2 / 3) / 3)
    # stage: param_extract predicted recon_scan -> COLLECT vs RECON wrong
    assert b["stage_acc"] == pytest.approx(0.75)
    assert b["tech_acc_attack_windows"] == pytest.approx(2 / 3)


def test_macro_f1_counts_predicted_only_labels_and_benign():
    y = ["benign", "benign", "recon_scan"]
    h = ["benign", "param_extract", "recon_scan"]       # param_extract never true: F1 0, still in the macro mean
    assert ed.macro_f1(y, h) == pytest.approx((2 / 3 + 1 + 0) / 3)


def test_stage_accuracy_counts_same_stage_confusion_as_correct():
    d = cell("c", "none", ["param_extract", "param_extract"], ["benign", "param_extract"])
    d["pt_mission_extract"] = 0.0
    d.loc[0, ["pt_benign", "pt_mission_extract"]] = [0.0, 1.0]   # mission_extract: same stage (COLLECT)
    b = ed.tech_block(d)
    assert b["tech_acc"] == 0.5 and b["stage_acc"] == 1.0


def test_groups_none_mtd_mech_and_supplementary():
    a = cell("none__param_extract__r0", "none", ["param_extract"] * 2, ["param_extract"] * 2)
    b = cell("rate_limit_0.5__param_extract__r0", "rate_limit@0.5", ["param_extract"] * 2, ["benign"] * 2)
    c = cell("fs_none__param_extract__r0", "fs/none", ["param_extract"] * 2, ["param_extract"] * 2)
    r = ed.eval1(pd.concat([a, b, c], ignore_index=True), ci_reps=50)
    p = r["groups"][ed.PRIMARY]
    assert p["all"]["n_cells"] == 2 and p["all"]["tech_acc"] == 0.5
    assert p["by_mtd"]["none"]["tech_acc"] == 1.0 and p["by_mtd"]["mtd"]["tech_acc"] == 0.0
    assert set(p["by_mech"]) == {"none", "rate_limit"}
    assert r["groups"][ed.SUPP]["all"]["n_cells"] == 1          # fs/ cells kept apart
    assert ed.mech_of("fs/ip_shuffle_move@1.0") == "ip_shuffle_move"
    lo, hi = p["all"]["ci95_cells"]["tech_acc"]
    assert 0.0 <= lo <= 0.5 <= hi <= 1.0


def test_passive_listen_share_and_first_detection():
    a = cell("none__mavlink_fingerprint__r0", "none",
             ["recon_scan", "mavlink_fingerprint", "mavlink_fingerprint", "mavlink_fingerprint"],
             ["recon_scan", "benign", "mavlink_fingerprint", "benign"], attack="mavlink_fingerprint")
    b = cell("none__mavlink_fingerprint__r1", "none", ["mavlink_fingerprint"] * 2, ["benign"] * 2,
             attack="mavlink_fingerprint")
    r = ed.passive_listen(pd.concat([a, b], ignore_index=True))
    assert r["n_windows"] == 5 and r["detect_share"] == pytest.approx(1 / 5)
    assert r["windows_to_first_detection"] == [2]                  # second fingerprint window of cell r0
    assert r["n_cells_never_detected"] == 1 and r["never_detected_cells"] == ["none__mavlink_fingerprint__r1"]
    assert ed.passive_listen(a.iloc[:1])["n_windows"] == 0


def test_flatness_tv_and_stage_change():
    P = [onehot("benign"), onehot("recon_scan"), 0.5 * onehot("recon_scan") + 0.5 * onehot("param_extract"),
         onehot("recon_scan"), onehot("param_extract")]
    labels = ["benign", "recon_scan", "recon_scan", "param_extract", "param_extract"]
    d = cell("c0", "none", labels, [None] * 5, probs=P)
    r = ed.flatness(d)
    # attack pairs (1,2): TV 0.5; (2,3): 0.5; (3,4): 1.0  -> median 0.5; benign->recon pair excluded
    assert r["n_pairs"] == 3 and r["tv_median"] == pytest.approx(0.5)
    # recon (w2) -> param (w3): argmax at w2 is recon (tie broken to the first column) and at w3 recon: no change
    assert r["n_stage_changes"] == 1 and r["argmax_change_share"] == 0.0


def test_flatness_skips_gaps_and_counts_transitions_across_benign():
    labels = ["recon_scan", "benign", "param_extract"]
    d = cell("c0", "none", labels, ["recon_scan", "benign", "param_extract"])
    r = ed.flatness(d)
    assert r["n_pairs"] == 0                       # no adjacent attack-window pair
    assert r["n_stage_changes"] == 1 and r["argmax_change_share"] == 1.0


def test_flat_belief_has_zero_tv():
    d = cell("c0", "ip_shuffle_move@1.0", ["param_extract"] * 4, ["benign"] * 4)
    assert ed.flatness(d)["tv_median"] == 0.0


def test_folds_deterministic_and_balanced():
    cells = [f"c{i}" for i in range(11)]
    f1, f2 = ed.make_folds(cells), ed.make_folds(list(reversed(cells)))
    assert f1 == f2 and sorted(f1) == sorted(cells)
    assert abs(sum(f1.values()) - 11 / 2) <= 0.5


def test_as_singles_keeps_base_columns_only():
    eb = cell("c0", "none", ["recon_scan", "param_extract"], ["recon_scan", "param_extract"])
    base_cols = ["run_id", "attack", "kind", "w", "label", "stage", "br_pkts", "br_mav_cmd"]
    s = ed.as_singles(eb, base_cols)
    assert list(s.columns) == base_cols
    assert (s["kind"] == "single").all() and (s["br_mav_cmd"] == 0).all()
    assert not any(c.startswith(("pt_", "u_")) for c in s.columns)


def test_cell_frame_refuses_other_stack(tmp_path):
    import ed_windows as ml
    from tifs.config import STACK
    (tmp_path / "meta.json").write_text(json.dumps({"stack": STACK + 1}))
    with pytest.raises(ValueError, match="TIFS_STACK"):
        ml.cell_frame("c", {"run_dir": str(tmp_path), "stack": STACK + 1}, cti=None)


def test_paired_bootstrap_sign_and_interval():
    rows = []
    for i in range(20):
        d = cell(f"c{i}", "rate_limit@0.5", ["param_extract", "benign"], ["benign", "benign"])
        for t in TECHS:
            d[f"rt_{t}"] = 0.0
        d.loc[d.label == "param_extract", "rt_param_extract"] = 1.0
        d.loc[d.label == "benign", "rt_benign"] = 1.0
        rows.append(d)
    r = ed.paired_bootstrap(pd.concat(rows, ignore_index=True), reps=200)
    assert r["macro_f1_retrained"] == 1.0 and r["diff"] > 0 and r["ci95"][0] > 0
    assert r["acc_batch"] == 0.5 and r["n_cells"] == 20


def test_paired_bootstrap_identical_models_zero():
    d = pd.concat([cell(f"c{i}", "none", ["param_extract", "benign"], ["param_extract", "recon_scan"])
                   for i in range(5)], ignore_index=True)
    for t in TECHS:
        d[f"rt_{t}"] = d[f"pt_{t}"]
    r = ed.paired_bootstrap(d, reps=100)
    assert r["diff"] == 0.0 and r["ci95"] == [0.0, 0.0]


def test_eval2_verdict_end_to_end(tmp_path):
    cells = [cell(f"rate_limit_0.5__param_extract__r{i}", "rate_limit@0.5", ["param_extract", "benign"],
                  ["benign", "benign"]) for i in range(8)]
    win = pd.concat(cells, ignore_index=True)
    win.to_csv(tmp_path / "w.csv", index=False)
    folds = ed.make_folds(win.cell_id.unique())
    (tmp_path / "f.json").write_text(json.dumps({"fold": folds}))
    preds = []
    for k in (0, 1):
        p = win[win.cell_id.map(folds) == k][["cell_id", "w", "label"]].copy()
        for t in TECHS:
            p[f"rt_{t}"] = (p["label"] == t).astype(float)
        p["fold"] = k
        p.drop(columns="label").to_csv(tmp_path / f"p{k}.csv", index=False)
        preds.append(str(tmp_path / f"p{k}.csv"))

    class A:
        windows, folds, pred, control, reps, out = (str(tmp_path / "w.csv"), str(tmp_path / "f.json"),
                                                    ",".join(preds), "", 200, str(tmp_path / "o.json"))
    ed.cmd_eval2(A)
    r = json.loads((tmp_path / "o.json").read_text())
    assert r["verdict"] == ed.VERDICT_YES and set(r["per_fold"]) == {"0", "1"}
