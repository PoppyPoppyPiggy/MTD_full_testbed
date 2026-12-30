#!/usr/bin/env python3
"""Independent recomputation of the comparisons of docs/CTI_COMPARISON.md from raw/*.pkl.  Shares no code with
cti/compare_classifiers.py: own temperature, own top-label recalibration, own pairing, own bootstrap stream.

    tools/audit_cti_compare.py DIR [--cells 15]      writes DIR/audit.json, exit 1 when something does not agree

Beside the registered accuracy (class after recalibration) it gives the accuracy of the class with the highest model
output: recalibrating only the top class can move the maximum to another class, so the two can differ.
"""
import argparse
import json
import pickle
import sys
from collections import defaultdict
from pathlib import Path

import numpy as np
from scipy.optimize import minimize_scalar
from scipy.special import log_softmax
from sklearn.isotonic import IsotonicRegression

TOL = 0.005                                                        # of an accuracy or a difference


def recalibrated_class(cal, test):
    z, y = np.vstack([r["lp"] for r in cal]).astype(float), np.concatenate([r["y"] for r in cal])
    loss = lambda lt: -log_softmax(z / np.exp(lt), axis=1)[np.arange(len(y)), y].mean()  # noqa: E731
    t = np.exp(minimize_scalar(loss, bounds=(np.log(.05), np.log(20)), method="bounded").x)
    p = np.exp(log_softmax(z / t, axis=1))
    g = IsotonicRegression(y_min=1e-4, y_max=1 - 1e-4, out_of_bounds="clip").fit(p.max(1), p.argmax(1) == y)
    out = []
    for r in test:
        q = np.exp(log_softmax(r["lp"].astype(float) / t, axis=1))
        i, top = np.arange(len(q)), q.argmax(1)
        conf = np.maximum(g.predict(q[i, top]), 1 / q.shape[1])
        rest = q * ((1 - conf) / np.maximum(1 - q[i, top], 1e-9))[:, None]
        rest[i, top] = conf
        out.append(rest.argmax(1))
    return out


def holm(p):
    order, out, top = sorted(range(len(p)), key=lambda i: p[i]), [0.] * len(p), 0.
    for k, i in enumerate(order):
        top = max(top, min(1., p[i] * (len(p) - k)))
        out[i] = top
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("dir")
    ap.add_argument("--cells", type=int, default=15)
    a = ap.parse_args()
    acc, raw, cells, tested, fails = defaultdict(lambda: defaultdict(list)), defaultdict(lambda: defaultdict(list)), \
        defaultdict(set), {}, []
    for f in sorted(Path(a.dir, "raw").glob("*.pkl")):
        x = pickle.loads(f.read_bytes())
        m, c = x["model"], (x["fold"], x["seed"])
        cells[m].add(c)
        seen = {r["run_id"]: r["y"].tolist() for r in x["test"]}
        if tested.setdefault(c, seen) != seen:
            fails.append(f"{f.name}: other test runs or labels than the first model of the cell")
        if set(seen) & {r["run_id"] for r in x["cal"]}:
            fails.append(f"{f.name}: a run is in both calibration and test")
        for r, k in zip(x["test"], recalibrated_class(x["cal"], x["test"])):
            acc[m][r["run_id"]].append(float((k == r["y"]).mean()))
            raw[m][r["run_id"]].append(float((r["lp"].argmax(1) == r["y"]).mean()))
    for m, c in cells.items():
        if len(c) != a.cells:
            fails.append(f"{m}: {len(c)} of {a.cells} cells")
    folds = defaultdict(set)
    for (fold, _), s in tested.items():
        for r in s:
            folds[r].add(fold)
    if any(len(v) != 1 for v in folds.values()):
        fails.append("a run was tested in more than one fold")
    rep = json.loads(Path(a.dir, "report.json").read_text())
    mean = {m: {r: np.mean(v) for r, v in d.items()} for m, d in acc.items()}
    mraw = {m: {r: np.mean(v) for r, v in d.items()} for m, d in raw.items()}
    models = {m: {"accuracy": round(float(np.mean(list(d.values()))), 4),
                  "accuracy_before_recalibration": round(float(np.mean(list(mraw[m].values()))), 4)} for m, d in mean.items()}
    if set(models) != set(rep["models"]):
        fails.append("the report has other models than raw/")
    for m in set(models) & set(rep["models"]):
        if abs(models[m]["accuracy"] - rep["models"][m]["all"]) > TOL:
            fails.append(f"{m}: accuracy {models[m]['accuracy']} against {rep['models'][m]['all']:.4f} in the report")
    out, rng = {}, np.random.default_rng(77)
    for title, rows in rep["contrasts"].items():
        res = []
        for r in rows:
            x, y = r["pair"].split(" - ")
            row = {"pair": r["pair"]}
            for tag, src in (("", mean), ("_before_recalibration", mraw)):
                d = np.array([src[x][k] - src[y][k] for k in src[x]])
                b = np.array([d[rng.integers(0, len(d), len(d))].mean() for _ in range(20000)])
                row |= {"diff" + tag: float(d.mean()), "ci" + tag: np.percentile(b, [2.5, 97.5]).tolist(),
                        "p" + tag: float(min(1, 2 * (min((b <= 0).sum(), (b >= 0).sum()) + 1) / (len(b) + 1)))}
            res.append(row)
        for tag in ("", "_before_recalibration"):
            for row, p in zip(res, holm([w["p" + tag] for w in res])):
                row["p_holm" + tag] = p
                row["better" + tag] = bool(p < .05 and row["diff" + tag] > 0)
        for row, r in zip(res, rows):
            if abs(row["diff"] - r["diff"]) > TOL or max(abs(u - v) for u, v in zip(row["ci"], r["ci"])) > 2 * TOL:
                fails.append(f"{r['pair']}: {row['diff']:+.4f} {row['ci']} against {r['diff']:+.4f} {r['ci']}")
            if row["better"] != (r["p_holm"] < .05 and r["diff"] > 0):
                fails.append(f"{r['pair']}: the verdict differs, Holm p {row['p_holm']:.4f} against {r['p_holm']:.4f}")
        out[title] = res
    res = {"verdict": "FAIL" if fails else "PASS", "fails": fails, "runs": len(folds), "models": models, "contrasts": out}
    Path(a.dir, "audit.json").write_text(json.dumps(res, indent=1))
    print(json.dumps(res, indent=1))
    sys.exit(bool(fails))


if __name__ == "__main__":
    main()
