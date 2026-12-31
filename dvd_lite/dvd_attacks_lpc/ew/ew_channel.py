#!/usr/bin/env python3
"""
EW / cyber-EW channel model for the DVD C2 link (GCS <-> UAV companion Wi-Fi).

Why this exists
---------------
In the DVD Wi-Fi testbed the C2 MAVLink stream runs CC 192.168.13.1 -> GCS
192.168.13.14:14550 over 802.11 (hostapd, ch 6, WPA2-PSK, no 802.11w), while the
MTD actions (iptables DNAT) act on the wired bridge 10.13.0.0/24. The RL
environment had no link layer at all, so jamming, deauthentication and GNSS
interference could not be expressed. This module gives one physical model that
is used in two places:

* the RL simulator (``rl_ew_wrapper.EWMTDEnvironment``) reads the link state, and
* the live testbed (``ew_testbed.py``) turns the same state into ``tc netem``
  impairments on the hwsim Wi-Fi interfaces and real 802.11 deauth frames, so
  the simulator and the testbed can be checked against each other.

Model chain (per direction, per decision step)
----------------------------------------------
geometry -> path loss (log-distance + log-normal shadowing)
         -> P_rx, jammer power at the receiver J_rx (in-band fraction, duty)
         -> SINR = P_rx - (N + J_rx)                          [dB]
         -> 802.11n 20 MHz 1SS PER(SINR, MCS) (logistic waterfall)
         -> rate adaptation (argmax goodput, Minstrel-like)
         -> MAC: retry limit, binary exponential backoff -> residual loss, delay
         -> beacon loss -> disassociation (outage + re-association time)
         -> application: MAVLink GCS-failsafe probability (FS_GCS_TIMEOUT)
GNSS: J/S at L1 against acquisition / tracking thresholds; spoofing capture.

Parameters are textbook values (IEEE 802.11-2020 timing, ITU-R P.525 free-space
reference, typical C/A-code J/S tolerances). They are defaults to be calibrated,
not measurements; ``ew_testbed.py validate`` reports model vs. emulation.
"""
from __future__ import annotations

import argparse
import json
import math
from dataclasses import asdict, dataclass, field, replace
from typing import Dict, List, Optional

import numpy as np

C = 299_792_458.0

# ----------------------------------------------------------------------------
# Radio constants
# ----------------------------------------------------------------------------
WIFI_FREQ_HZ = 2.437e9          # channel 6 (hostapd.conf in the CC container)
WIFI_BW_HZ = 20e6
GNSS_L1_HZ = 1575.42e6
THERMAL_DBM_HZ = -174.0

# 802.11n, 20 MHz, 1 spatial stream, 800 ns GI: (data rate Mbps, SINR at PER=10% for 1000 B)
MCS_TABLE = [
    (6.5, 5.0), (13.0, 8.0), (19.5, 11.0), (26.0, 14.0),
    (39.0, 18.0), (52.0, 22.0), (58.5, 24.0), (65.0, 26.0),
]
PER_SLOPE_PER_DB = 1.6          # steepness of the coded-OFDM waterfall
BEACON_SINR_10 = 2.0            # beacons go at the lowest basic rate (1 Mb/s DSSS / 6 Mb/s OFDM)

# 802.11 MAC timing (OFDM PHY, 2.4 GHz)
SLOT_US, SIFS_US, DIFS_US = 9.0, 10.0, 28.0
PREAMBLE_US, ACK_US = 20.0, 44.0
CW_MIN, CW_MAX = 15, 1023
RETRY_LIMIT = 7                 # Linux mac80211 default short retry limit

BEACON_INTERVAL_S = 0.1024
BEACON_LOSS_COUNT = 7           # mac80211 IEEE80211_BEACON_LOSS_COUNT
REASSOC_S = 2.7                 # scan+auth+assoc+4-way; measured 2.58 s / 2.74 s on the hwsim testbed (2026-12-15)
# aireplay-ng --deauth 0 sends bursts; wpa_supplicant re-associates between them, so the link
# flickers instead of staying down. Calibrated on the testbed (2 runs, 8 s flood, 2026-12-15):
DEAUTH_DOWN_FRACTION = 0.68     # share of flood time with no C2 delivery (54.5 % ICMP loss over 8/10 s)
DEAUTH_GCS_FS_P = 0.5           # longest MAVLink gap was 8.2 s in one run and 4.8 s in the other (FS at 5 s)

FS_GCS_TIMEOUT_S = 5.0          # ArduCopter FS_GCS_TIMEOUT default
# DVD's drone.parm ships FS_GCS_ENABLE 0: the GCS failsafe never fires, so the failsafe
# probability only applies when an experiment sets FS_GCS_ENABLE=1 on purpose.
FS_GCS_ENABLE = False
MAVLINK_HZ = 4.0                # GCS heartbeat + stream: packets/s the failsafe can see

GNSS_SIGNAL_DBM = -130.0        # GPS L1 C/A at the antenna (IS-GPS-200 minimum ~ -128.5 dBm)
GNSS_JS_ACQ_DB = 30.0           # J/S that prevents acquisition (unaided C/A receiver)
GNSS_JS_TRACK_DB = 37.0         # J/S that breaks tracking


def fspl_db(d_m: float, f_hz: float) -> float:
    d_m = max(d_m, 1.0)
    return 20 * math.log10(4 * math.pi * d_m * f_hz / C)


def log_distance_pl_db(d_m: float, f_hz: float, n: float, d0: float = 1.0) -> float:
    return fspl_db(d0, f_hz) + 10 * n * math.log10(max(d_m, d0) / d0)


def dbm_sum(*dbm: float) -> float:
    return 10 * math.log10(sum(10 ** (x / 10) for x in dbm if x is not None and x > -300))


def per_from_sinr(sinr_db: float, sinr10_db: float, k: float = PER_SLOPE_PER_DB) -> float:
    """Packet error rate; equals 0.10 at ``sinr10_db``."""
    z = k * (sinr_db - sinr10_db) + math.log(9.0)
    return 1.0 / (1.0 + math.exp(min(60.0, max(-60.0, z))))


# ----------------------------------------------------------------------------
# Scenario description
# ----------------------------------------------------------------------------
@dataclass
class Jammer:
    kind: str = "none"            # none | barrage | spot | sweep | reactive | pulsed
    power_dbm: float = 30.0       # conducted power (30 dBm = 1 W handheld, 47 dBm = 50 W vehicle)
    gain_dbi: float = 6.0
    distance_to_uav_m: float = 800.0
    distance_to_gcs_m: float = 1500.0
    band_hz: float = 80e6         # barrage: whole 2.4 GHz ISM band; spot: one channel
    sweep_hz: float = 80e6        # sweep: band swept per period
    duty: float = 1.0             # pulsed: on-time fraction
    react_prob: float = 0.9       # reactive: share of frames hit after detection latency
    channel: int = 6              # spot/reactive jammer follows this channel


@dataclass
class EWScenario:
    name: str = "clean"
    uav_gcs_distance_m: float = 500.0
    tx_power_dbm: float = 20.0
    tx_gain_dbi: float = 2.0
    rx_gain_dbi: float = 2.0
    noise_figure_db: float = 7.0
    pl_exponent: float = 2.2      # air-to-ground, mostly LoS
    shadow_sigma_db: float = 4.0
    jammer: Jammer = field(default_factory=Jammer)
    deauth_flood: bool = False    # aireplay-ng --deauth against the drone AP
    pmf_required: bool = False    # 802.11w; hostapd.conf in DVD has no ieee80211w -> False
    gnss_jam_dbm: Optional[float] = None    # EIRP of an L1 jammer (dBm), None = off
    gnss_jam_distance_m: float = 1000.0
    gnss_spoof: bool = False
    wifi_channel: int = 6


@dataclass
class LinkState:
    sinr_db: float
    snr_db: float
    jam_rx_dbm: float
    mcs: int
    phy_rate_mbps: float
    per: float
    residual_loss: float
    app_loss: float               # C2 packet loss seen by MAVLink (MAC residual, outages, deauth)
    goodput_mbps: float
    mean_delay_ms: float
    jitter_ms: float
    beacon_loss_p: float
    disassoc_p: float
    link_up: bool
    outage_s: float
    gcs_failsafe_p: float
    gnss_js_db: Optional[float]
    gnss_ok: bool
    gnss_spoofed: bool

    def to_netem(self) -> Dict[str, float]:
        """Parameters for ``tc qdisc ... netem`` on one direction of the Wi-Fi link."""
        loss = 100.0 * self.app_loss
        return {
            "loss_pct": round(min(100.0, loss), 3),
            "delay_ms": round(self.mean_delay_ms, 2),
            "jitter_ms": round(self.jitter_ms, 2),
            "rate_mbit": round(max(0.05, self.goodput_mbps), 3),
        }


# ----------------------------------------------------------------------------
# Model
# ----------------------------------------------------------------------------
class EWChannelModel:
    def __init__(self, rng: Optional[np.random.Generator] = None, frame_bytes: int = 120):
        self.rng = rng or np.random.default_rng(0)
        self.frame_bytes = frame_bytes   # MAVLink v2 frames are 12..280 B; 120 B is a typical mix

    # --- jamming power seen by a receiver -------------------------------------------------
    def _jam_rx_dbm(self, sc: EWScenario, rx_dist_m: float) -> Dict[str, float]:
        j = sc.jammer
        if j.kind == "none":
            return {"j_dbm": -999.0, "time_fraction": 0.0}
        pl = log_distance_pl_db(rx_dist_m, WIFI_FREQ_HZ, sc.pl_exponent)
        j_rx = j.power_dbm + j.gain_dbi + sc.rx_gain_dbi - pl
        frac_t = 1.0
        if j.kind == "barrage":
            j_rx += 10 * math.log10(min(1.0, WIFI_BW_HZ / j.band_hz))  # power spread over the band
        elif j.kind == "spot":
            if j.channel != sc.wifi_channel:      # channels 1/6/11 do not overlap
                j_rx -= 40.0 if abs(j.channel - sc.wifi_channel) >= 5 else 10.0
        elif j.kind == "sweep":
            frac_t = min(1.0, WIFI_BW_HZ / j.sweep_hz)               # time the sweep sits on our channel
        elif j.kind == "reactive":
            if j.channel != sc.wifi_channel:
                j_rx -= 40.0
            frac_t = j.react_prob
        elif j.kind == "pulsed":
            frac_t = j.duty
        return {"j_dbm": j_rx, "time_fraction": frac_t}

    # --- one direction ---------------------------------------------------------------------
    def link(self, sc: EWScenario, rx: str = "uav", shadow: Optional[float] = None) -> LinkState:
        d = sc.uav_gcs_distance_m
        pl = log_distance_pl_db(d, WIFI_FREQ_HZ, sc.pl_exponent)
        if shadow is None:
            shadow = float(self.rng.normal(0.0, sc.shadow_sigma_db))
        p_rx = sc.tx_power_dbm + sc.tx_gain_dbi + sc.rx_gain_dbi - pl - shadow
        noise = THERMAL_DBM_HZ + 10 * math.log10(WIFI_BW_HZ) + sc.noise_figure_db
        jam_dist = sc.jammer.distance_to_uav_m if rx == "uav" else sc.jammer.distance_to_gcs_m
        jam = self._jam_rx_dbm(sc, jam_dist)
        snr = p_rx - noise
        sinr_j = p_rx - dbm_sum(noise, jam["j_dbm"])
        f = jam["time_fraction"]

        # rate adaptation on the time-averaged PER (Minstrel samples both states)
        best = None
        for i, (rate, s10) in enumerate(MCS_TABLE):
            per = f * per_from_sinr(sinr_j, s10) + (1 - f) * per_from_sinr(snr, s10)
            gp = rate * (1 - per)
            if best is None or gp > best[0]:
                best = (gp, i, rate, per)
        _, mcs, rate, per = best

        # MAC: retries with binary exponential backoff
        frame_us = PREAMBLE_US + (self.frame_bytes * 8) / rate
        p_reach = 1.0
        exp_delay_us, exp_sq = 0.0, 0.0
        cw, t_cum = CW_MIN, 0.0
        for k in range(RETRY_LIMIT + 1):
            t_cum += DIFS_US + (cw / 2) * SLOT_US + frame_us + SIFS_US + ACK_US
            p_succ_here = p_reach * (1 - per)
            exp_delay_us += p_succ_here * t_cum
            exp_sq += p_succ_here * t_cum ** 2
            p_reach *= per
            cw = min(CW_MAX, 2 * cw + 1)
        residual = p_reach
        delivered = max(1e-9, 1 - residual)
        mean_us = exp_delay_us / delivered
        jit_us = math.sqrt(max(0.0, exp_sq / delivered - mean_us ** 2))
        airtime_per_frame = mean_us * 1e-6
        goodput = min(rate * (1 - per), (self.frame_bytes * 8 / airtime_per_frame) / 1e6) if airtime_per_frame > 0 else 0.0

        # beacons are sent once, at the lowest rate, with no retry
        b_per = f * per_from_sinr(sinr_j, BEACON_SINR_10) + (1 - f) * per_from_sinr(snr, BEACON_SINR_10)
        disassoc = b_per ** BEACON_LOSS_COUNT
        # probability of at least one beacon-loss run within 2 s
        n_windows = max(1, int(2.0 / (BEACON_INTERVAL_S * BEACON_LOSS_COUNT)))
        disassoc_p = 1 - (1 - disassoc) ** n_windows

        outage = 0.0
        link_up = True
        if disassoc_p > 0.5:
            link_up, outage = False, REASSOC_S
        loss_app = 1.0 if not link_up else residual
        # P(no MAVLink packet reaches the GCS for FS_GCS_TIMEOUT)
        fs_p = 1.0 if not link_up else loss_app ** (MAVLINK_HZ * FS_GCS_TIMEOUT_S)
        if sc.deauth_flood and not sc.pmf_required and link_up:
            # STA is kicked repeatedly and re-associates between bursts (measured, see constants)
            link_up, outage, disassoc_p = False, REASSOC_S, 1.0
            loss_app = max(residual, DEAUTH_DOWN_FRACTION)
            fs_p = max(fs_p, DEAUTH_GCS_FS_P)
        if not FS_GCS_ENABLE:
            fs_p = 0.0

        js, gnss_ok = None, True
        if sc.gnss_jam_dbm is not None:
            pl_l1 = log_distance_pl_db(sc.gnss_jam_distance_m, GNSS_L1_HZ, 2.0)
            js = sc.gnss_jam_dbm - pl_l1 - GNSS_SIGNAL_DBM
            gnss_ok = js < GNSS_JS_TRACK_DB
        return LinkState(
            sinr_db=round(sinr_j, 2), snr_db=round(snr, 2),   # SINR while the jammer is on the channel
            jam_rx_dbm=round(jam["j_dbm"], 2), mcs=mcs, phy_rate_mbps=rate, per=round(per, 5),
            residual_loss=round(residual, 6), app_loss=round(loss_app, 6), goodput_mbps=round(goodput, 3),
            mean_delay_ms=round(mean_us / 1000, 3), jitter_ms=round(jit_us / 1000, 3),
            beacon_loss_p=round(b_per, 5), disassoc_p=round(disassoc_p, 5), link_up=link_up,
            outage_s=outage, gcs_failsafe_p=round(fs_p, 6), gnss_js_db=None if js is None else round(js, 2),
            gnss_ok=gnss_ok, gnss_spoofed=bool(sc.gnss_spoof and gnss_ok),
        )

    def both(self, sc: EWScenario) -> Dict[str, LinkState]:
        sh = float(self.rng.normal(0.0, sc.shadow_sigma_db))   # reciprocal channel, same shadowing
        return {"uplink_to_uav": self.link(sc, "uav", sh), "downlink_to_gcs": self.link(sc, "gcs", sh)}


# ----------------------------------------------------------------------------
# Presets (geometry chosen so each one exercises a different regime)
# ----------------------------------------------------------------------------
def presets() -> Dict[str, EWScenario]:
    base = EWScenario()
    return {
        "clean": base,
        "far_edge": replace(base, name="far_edge", uav_gcs_distance_m=2500.0),
        "barrage_1w": replace(base, name="barrage_1w", jammer=Jammer("barrage", 30.0, 6.0, 800.0, 1500.0)),
        "spot_1w": replace(base, name="spot_1w", jammer=Jammer("spot", 30.0, 6.0, 800.0, 1500.0, band_hz=20e6)),
        "spot_offchannel": replace(base, name="spot_offchannel", jammer=Jammer("spot", 30.0, 6.0, 800.0, 1500.0, band_hz=20e6, channel=11)),
        "sweep_10w": replace(base, name="sweep_10w", jammer=Jammer("sweep", 40.0, 6.0, 600.0, 1200.0, sweep_hz=80e6)),
        "reactive_1w": replace(base, name="reactive_1w", jammer=Jammer("reactive", 30.0, 6.0, 800.0, 1500.0)),
        "deauth": replace(base, name="deauth", deauth_flood=True),
        "deauth_pmf": replace(base, name="deauth_pmf", deauth_flood=True, pmf_required=True),
        "gnss_jam_1w": replace(base, name="gnss_jam_1w", gnss_jam_dbm=30.0, gnss_jam_distance_m=2000.0),
        "gnss_spoof": replace(base, name="gnss_spoof", gnss_spoof=True),
    }


def _table(model: EWChannelModel, scs: Dict[str, EWScenario]) -> List[Dict]:
    rows = []
    for name, sc in scs.items():
        st = model.link(sc, "uav", shadow=0.0)
        rows.append({"scenario": name, **{k: v for k, v in asdict(st).items()
                     if k in ("sinr_db", "mcs", "per", "residual_loss", "app_loss", "mean_delay_ms", "link_up",
                              "gcs_failsafe_p", "gnss_ok", "gnss_spoofed")}, **st.to_netem()})
    return rows


def main():
    ap = argparse.ArgumentParser(description="EW channel model for the DVD C2 link")
    ap.add_argument("--scenario", default=None, help="one preset name (default: all)")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()
    scs = presets()
    if a.scenario:
        scs = {a.scenario: scs[a.scenario]}
    rows = _table(EWChannelModel(), scs)
    if a.json:
        print(json.dumps(rows, indent=2))
        return
    hdr = f"{'scenario':16s} {'SINR':>6s} {'MCS':>3s} {'PER':>7s} {'resLoss':>8s} {'delay':>7s} {'up':>3s} {'FS_p':>7s} {'GNSS':>5s} | netem loss/delay/rate"
    print(hdr); print("-" * len(hdr))
    for r in rows:
        print(f"{r['scenario']:16s} {r['sinr_db']:6.1f} {r['mcs']:3d} {r['per']:7.4f} {r['residual_loss']:8.5f} "
              f"{r['mean_delay_ms']:7.3f} {str(r['link_up'])[0]:>3s} {r['gcs_failsafe_p']:7.4f} "
              f"{('ok' if r['gnss_ok'] else 'LOST') + ('/S' if r['gnss_spoofed'] else ''):>5s} | "
              f"{r['loss_pct']}% / {r['delay_ms']}ms / {r['rate_mbit']}Mbit")


if __name__ == "__main__":
    main()
