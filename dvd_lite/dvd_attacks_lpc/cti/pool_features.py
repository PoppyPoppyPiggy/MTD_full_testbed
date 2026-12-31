"""Path-pooled window features (2026-12-17).

The per-capture features (br_* = simulator bridge, wifi_* = CC wlan1) tie the CTI to the attacker's entry point:
trained on wired attacks only, it did not see an attacker on the drone Wi-Fi (0 of 76 attack windows, closed loop
r92).  Pooling sums each br_x / wifi_x pair into pool_x, so the same activity counts the same wherever it enters.
Distinct-value counts (*_n) are summed as well (an upper bound of the union).  Other features are kept.

  pool_df(df)    DataFrame with br_/wifi_ columns -> same frame with pool_ columns instead
  pool_row(r)    one Featurizer row (dict) -> pooled dict (live inference)
  python pool_features.py IN.csv OUT.csv
"""
import sys

import pandas as pd

PREFIXES = ("br_", "wifi_")


def _key(c):
    for p in PREFIXES:
        if c.startswith(p):
            return "pool_" + c[len(p):]
    return None


def pool_row(r: dict) -> dict:
    out = {}
    for k, v in r.items():
        pk = _key(k)
        if pk is None:
            out[k] = v
        else:
            out[pk] = out.get(pk, 0) + (v or 0)
    return out


def pool_df(df: pd.DataFrame) -> pd.DataFrame:
    cols = [c for c in df.columns if _key(c)]
    pooled = {}
    for c in cols:
        pk = _key(c)
        x = pd.to_numeric(df[c], errors="coerce").fillna(0.0)
        pooled[pk] = pooled[pk] + x if pk in pooled else x
    return pd.concat([df.drop(columns=cols), pd.DataFrame(pooled, index=df.index)], axis=1)


if __name__ == "__main__":
    src, dst = sys.argv[1], sys.argv[2]
    pool_df(pd.read_csv(src)).to_csv(dst, index=False)
