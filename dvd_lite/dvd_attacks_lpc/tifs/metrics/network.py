"""C2-link network performance from the run captures (offline; scapy + pymavlink).

What is observable.  wifi.pcap is taken on the CC radio interface (wlan1, inside the CC netns), i.e. where the
companion computer's MAVLink router hands the flight-controller stream to the C2 link towards the GCS.  The FC
stamps most telemetry with its own clock (time_boot_ms), so the FC -> C2-egress path can be measured with
unsynchronised clocks exactly the way RTP does it:

  relative transit     T_i = R_i - S_i                    R = capture time, S = FC timestamp (offset unknown)
  IPDV  (RFC 3393)     D_i = T_i - T_{i-1}                (offset cancels)
  jitter (RFC 3550 §6.4.1 / App. A.8)   J_i = J_{i-1} + (|D_i| - J_{i-1}) / 16
  PDV   (RFC 5481)     T_i - min_j T_j                     reported as p50 / p95 / p99 (tail per Dean & Barroso 2013)
  loss  (RFC 7680 concept, counted with MAVLink sequence numbers of the FC stream)
                       lost = sum over consecutive packets of ((seq_i - seq_{i-1}) mod 256) - 1
  heartbeat continuity inter-arrival of FC HEARTBEAT on the C2 link; gaps >= FS_GCS_TIMEOUT trip the GCS failsafe
  throughput           bytes per second on each capture point

The radio hop itself (CC -> GCS) is not in these files; the GCS-side heartbeat gap is measured separately by
tifs/probes.gcs_heartbeat_monitor in the MTD measurement steps (05, 06).
Reference stream for transit: ATTITUDE (one message type, so per-type scheduling offsets do not inflate jitter).
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Dict, Optional

import numpy as np
import pandas as pd
from scapy.all import IP, TCP, UDP, Raw

from ..config import FS_GCS_TIMEOUT_S, GCS_UDP_PORT
from ..features import PROBE_PORTS, FlowParser
from ..run_record import attack_end, attack_start

FC_SRC = (1, 1)
REF_MSG = "ATTITUDE"
QUANTILES = (0.5, 0.95, 0.99)


def read_capture(pcap: Path, cap: str) -> tuple[pd.DataFrame, pd.DataFrame]:
    """-> (packets: t, cap, bytes), (mavlink: t, cap, dport, sys, comp, seq, msg, t_fc)"""
    pk, mv = [], []
    fp = FlowParser()
    from .. import pcapio                           # X.pcap or X.pcap.zst (tools/pcap_zstd.sh)
    q = pcapio.resolve(pcap)
    if not q.exists() or (q.suffix != ".zst" and q.stat().st_size < 30):
        return pd.DataFrame(columns=["t", "cap", "bytes"]), pd.DataFrame(
            columns=["t", "cap", "dport", "sys", "comp", "seq", "msg", "t_fc"])
    for pkt in pcapio.packets(q):
        t = float(pkt.time)
        l4 = pkt[TCP] if TCP in pkt else (pkt[UDP] if UDP in pkt else None)
        if l4 is not None and (l4.sport in PROBE_PORTS or l4.dport in PROBE_PORTS):
            continue                                # latency probe traffic (tifs/netprobe.py) is not link load
        pk.append((t, cap, getattr(pkt, "wirelen", None) or len(pkt)))     # captures are cut at the snap length
        if IP not in pkt or Raw not in pkt:
            continue
        if l4 is None:
            continue
        data = bytes(pkt[Raw].load)
        if data[:1] not in (b"\xfd", b"\xfe"):
            continue
        ip = pkt[IP]
        for m in fp.feed((cap, ip.src, l4.sport, ip.dst, l4.dport), data):
            tb = getattr(m, "time_boot_ms", None)
            mv.append((t, cap, l4.dport, m.get_srcSystem(), m.get_srcComponent(), m.get_seq(), m.get_type(),
                       tb / 1000.0 if tb is not None else np.nan))
    return (pd.DataFrame(pk, columns=["t", "cap", "bytes"]),
            pd.DataFrame(mv, columns=["t", "cap", "dport", "sys", "comp", "seq", "msg", "t_fc"]))


def fc_c2_stream(mav: pd.DataFrame) -> pd.DataFrame:
    """FC messages the router sends to the GCS on the C2 link, in capture order."""
    s = mav[(mav.cap == "wifi") & (mav.sys == FC_SRC[0]) & (mav.comp == FC_SRC[1]) & (mav.dport == GCS_UDP_PORT)]
    return s.sort_values("t", kind="stable").reset_index(drop=True)


CLOCK_STEP_S, STEP_CONFIRM = 0.3, 10


def clock_segments(transit: np.ndarray) -> np.ndarray:
    """Segment id per sample.  The simulated FC clock (SITL time_boot_ms) occasionally steps relative to the
    host clock; a step shows as a persistent level shift of the relative transit time, not as network delay.
    A new segment starts where |D| > 0.3 s and the median of the next 10 samples differs from the median of
    the previous 10 by more than 0.3 s.  Delay variation is only computed inside a segment."""
    seg = np.zeros(len(transit), dtype=int)
    k = 0
    for i in range(1, len(transit)):
        if abs(transit[i] - transit[i - 1]) > CLOCK_STEP_S:
            before = np.median(transit[max(0, i - STEP_CONFIRM):i])
            after = np.median(transit[i:i + STEP_CONFIRM])
            if abs(after - before) > CLOCK_STEP_S:
                k += 1
        seg[i] = k
    return seg


def transit_series(c2: pd.DataFrame, msg: str = REF_MSG) -> pd.DataFrame:
    """t, transit (relative, s), pdv (s, vs. segment minimum), ipdv D_i (s), jitter J_i (s, RFC 3550)"""
    s = c2[(c2.msg == msg) & c2.t_fc.notna()].copy()
    s = s.drop_duplicates("t_fc")                       # a repeated FC sample is not a new packet
    s["transit"] = s.t - s.t_fc
    s["seg"] = clock_segments(s.transit.to_numpy())
    s["pdv"] = s.transit - s.groupby("seg").transit.transform("min")
    s["ipdv"] = s.groupby("seg").transit.diff()          # NaN at a clock step: not a delay sample
    j, js = 0.0, []
    for d in s.ipdv.to_numpy():
        if not np.isnan(d):
            j += (abs(d) - j) / 16.0
        js.append(j)
    s["jitter"] = js
    return s[["t", "transit", "seg", "pdv", "ipdv", "jitter"]]


MAX_GAP, STREAM_IDLE_S = 32, 2.0


def seq_loss(c2: pd.DataFrame) -> pd.DataFrame:
    """per received packet: FC packets missing just before it.

    ArduPilot keeps one MAVLink sequence counter per channel, and the CC router can forward more than one FC
    channel with the same (sys, comp) id, so the received sequence numbers interleave several counters.  Each
    packet is assigned to the tracked counter it continues with the smallest forward step 1..32 (mod 256);
    lost = step - 1.  No counter continues it -> a new counter starts (or, at 4 counters, it is counted as
    reordered).  A counter idle for 2 s is dropped."""
    s = c2[["t", "seq"]].copy()
    streams: list = []                        # [last_seq, last_t, stream id]
    lost, reord, sid = [], [], []
    nxt = 0
    for t, q in zip(s.t.to_numpy(), s.seq.to_numpy()):
        q = int(q)
        streams = [x for x in streams if t - x[1] <= STREAM_IDLE_S]
        best, bd = None, None
        for x in streams:
            d = (q - x[0]) % 256
            if 1 <= d <= MAX_GAP and (bd is None or d < bd):
                best, bd = x, d
        if best is not None:
            lost.append(bd - 1), reord.append(0), sid.append(best[2])
            best[0], best[1] = q, t
            continue
        dup = [x for x in streams if (q - x[0]) % 256 == 0]
        if dup:                               # repeated copy
            lost.append(0), reord.append(0), sid.append(dup[0][2])
        elif len(streams) < 4:
            streams.append([q, t, nxt])
            lost.append(0), reord.append(0), sid.append(nxt)
            nxt += 1
        else:
            lost.append(0), reord.append(1), sid.append(-1)
    s["lost_before"], s["reordered"], s["stream"] = lost, reord, sid
    return s


def stream_rate_change(meta: Dict) -> float:
    """time of the first MTD move that really changed the FC's telemetry rates (inf: none).  From then on fewer packets
    per second are the defence's intention, not a loss, so the run's nominal rate no longer applies."""
    return min([float(e["t"]) for e in meta.get("mtd_actions") or []
                if e.get("mech") == "fc_stream_div" and e.get("what") == "move" and e.get("acked")], default=np.inf)


def nominal_rate(ls: pd.DataFrame, until: float = np.inf) -> Optional[float]:
    """median FC packets per second on the C2 link before `until` (the expected delivery rate)"""
    ls = ls[ls.t < until]
    if ls.empty:
        return None
    per_s = ls.groupby((ls.t // 1).astype(int)).size()
    return float(per_s.median())


def per_second(pk: pd.DataFrame, c2: pd.DataFrame, tr: pd.DataFrame, ls: pd.DataFrame, t0: float, n: int,
               t_rates: float = np.inf) -> pd.DataFrame:
    """1 s series for plotting and for the resilience curve."""
    idx = pd.RangeIndex(n, name="w")
    out = pd.DataFrame(index=idx)
    for cap in ("br", "wifi"):
        p = pk[pk.cap == cap]
        out[f"{cap}_kbps"] = (p.groupby(((p.t - t0) // 1).astype(int)).bytes.sum() * 8 / 1000).reindex(idx).fillna(0)
    hb = c2[c2.msg == "HEARTBEAT"].t.to_numpy()
    out["hb_n"] = pd.Series(((hb - t0) // 1).astype(int)).value_counts().reindex(idx).fillna(0).astype(int)
    # time since the last FC heartbeat on the C2 link, at the end of each second
    ends = t0 + idx.to_numpy() + 1.0
    pos = np.searchsorted(hb, ends, side="right") - 1
    out["hb_age_s"] = np.where(pos >= 0, ends - hb[np.clip(pos, 0, None)], np.nan)
    w = ((tr.t - t0) // 1).astype(int)
    out["pdv_ms_p50"] = (tr.pdv * 1000).groupby(w).median().reindex(idx)
    out["jitter_ms"] = (tr.jitter * 1000).groupby(w).last().reindex(idx).ffill()
    lw = ((ls.t - t0) // 1).astype(int)
    out["fc_rx"] = ls.groupby(lw).size().reindex(idx).fillna(0).astype(int)
    out["fc_lost"] = ls.groupby(lw).lost_before.sum().reindex(idx).fillna(0).astype(int)
    out["fc_nominal"] = np.where(ends <= t_rates, nominal_rate(ls, t_rates) or 0.0, 0.0)     # 0 = no expectation
    out["t_rel"] = idx.to_numpy()
    return out.reset_index(drop=True)


def _q(x, prefix, scale=1.0) -> Dict[str, Optional[float]]:
    x = np.asarray(x, dtype=float)
    x = x[~np.isnan(x)]
    r = {f"{prefix}_n": int(x.size)}
    for q in QUANTILES:
        r[f"{prefix}_p{int(q * 100)}"] = float(np.quantile(x, q) * scale) if x.size else None
    r[f"{prefix}_max"] = float(x.max() * scale) if x.size else None
    return r


def phase_summary(pk, c2, tr, ls, t_a: float, t_b: float, t_rates: float = np.inf) -> Dict:
    """All metrics restricted to capture times in [t_a, t_b)."""
    inw = lambda d: d[(d.t >= t_a) & (d.t < t_b)]  # noqa: E731
    dur = max(1e-9, t_b - t_a)
    r = {"duration_s": round(dur, 1)}
    # heartbeat gaps that overlap the phase: include the last beat before it and the first after it (or the
    # phase end), so a link that is silent for the whole phase shows as one long gap, not as "no data"
    all_hb = c2[c2.msg == "HEARTBEAT"].t.to_numpy()
    inside = all_hb[(all_hb >= t_a) & (all_hb < t_b)]
    prev, nxt = all_hb[all_hb < t_a][-1:], all_hb[all_hb >= t_b][:1]
    hb = np.concatenate([prev, inside, nxt if nxt.size else [t_b]])
    gaps = np.diff(hb)
    r.update(_q(gaps, "hb_gap_s"))
    r["hb_gaps_ge_failsafe"] = int((gaps >= FS_GCS_TIMEOUT_S).sum())
    t = inw(tr)
    r.update(_q(t.ipdv.abs(), "ipdv_ms", 1000))
    r.update(_q(t.jitter, "jitter_ms", 1000))
    r.update(_q(t.pdv, "pdv_ms", 1000))
    r["fc_clock_steps"] = int(t.seg.nunique() - 1) if len(t) else 0
    lo = inw(ls)
    exp = len(lo) + int(lo.lost_before.sum())
    r["fc_expected"], r["fc_lost"], r["fc_reordered"] = exp, int(lo.lost_before.sum()), int(lo.reordered.sum())
    r["loss_pct"] = round(100.0 * r["fc_lost"] / exp, 3) if exp else None
    # sequence gaps cannot see an outage longer than 32 packets (or 2 s): also report the delivery deficit
    # against the run's nominal FC rate (median packets / s over the whole capture)
    nominal = nominal_rate(ls, t_rates) if t_b <= t_rates else None      # None: rates changed within the phase
    r["fc_rate_nominal"] = nominal
    r["fc_delivery_deficit_pct"] = round(100.0 * max(0.0, 1 - len(lo) / (nominal * dur)), 3) if nominal else None
    for cap in ("br", "wifi"):
        p = inw(pk[pk.cap == cap])
        per_s = p.groupby(((p.t - t_a) // 1).astype(int)).bytes.sum().reindex(range(int(dur)), fill_value=0) * 8 / 1000
        r[f"{cap}_kbps_mean"] = float(per_s.mean()) if len(per_s) else 0.0
        r[f"{cap}_kbps_p95"] = float(per_s.quantile(0.95)) if len(per_s) else 0.0
    return r


def phases(meta: Dict) -> Dict[str, tuple]:
    t0, t1 = meta["t_capture_start"], meta["t_capture_end"]
    ta, tb = attack_start(meta), attack_end(meta)
    if ta is None:
        return {"all": (t0, t1)}
    return {"pre": (t0, ta), "attack": (ta, tb), "post": (tb, t1), "all": (t0, t1)}


def analyse_run(run_dir: Path) -> tuple[pd.DataFrame, list]:
    """-> per-second series, [summary row per phase]"""
    meta = json.loads((run_dir / "meta.json").read_text())
    pks, mvs = zip(*(read_capture(run_dir / f"{c}.pcap", c) for c in ("br", "wifi")))
    pk, mav = pd.concat(pks, ignore_index=True), pd.concat(mvs, ignore_index=True)
    c2 = fc_c2_stream(mav)
    ls = seq_loss(c2)
    # delay variation on the dominant FC channel only (another channel's copies have their own send schedule)
    main = ls.stream[ls.stream >= 0].value_counts().idxmax() if len(ls) else 0
    tr = transit_series(c2[ls.stream.to_numpy() == main])
    t0 = meta["t_capture_start"]
    n = int(meta["t_capture_end"] - t0)                  # complete 1 s windows only
    if c2.empty:
        raise ValueError("no FC traffic on the C2 capture (wifi.pcap missing or empty): run not analysable")
    t_rates = stream_rate_change(meta)
    series = per_second(pk, c2, tr, ls, t0, n, t_rates)
    rows = []
    for ph, (a, b) in phases(meta).items():
        r = {"run_id": meta["run_id"], "phase": ph}
        r.update(phase_summary(pk, c2, tr, ls, a, b, t_rates))
        rows.append(r)
    return series, rows
