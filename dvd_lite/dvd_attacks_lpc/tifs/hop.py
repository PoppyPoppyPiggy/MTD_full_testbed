"""Member-synchronised port hopping (2026-12-17).

The hop schedule is derived from a key shared by the defender and the legitimate members (GCS, operator tools):
    slot = floor(t / P)                         P = hop period in force (multi_mtd.period(intensity))
    port = 20000 + HMAC-SHA256(key, "mech|P|slot")[:4] mod 40000
A member that knows the key and P computes the current port from its own clock (time-synchronised hopping); the
defender keeps the previous slot's port mapped for HOP_OVERLAP_S after each boundary.  P is the one value members
are told over the control channel when the intensity changes (recorded as param "<mech>_period").

Enabled per process with TIFS_HOP_SCHEDULE=1 (never for a whole queue), so runs in progress keep their behaviour.
The key file is created once (32 random bytes) and is readable by the members, not by the attacker.
"""
import hashlib
import os
import secrets
from pathlib import Path

HOP_SCHEDULE = os.environ.get("TIFS_HOP_SCHEDULE") == "1"
# 3.0 s for every run before 2026-12-23.  From then (EVAL_CRITERIA §16 d): >= the largest measured member reconnect
# after a hop (results/mtd_observe/observe_delay.json: 74 slot hops, median 1.92 s, p95 3.00 s, max 3.11 s, set by the
# member's 3 s probe period) + clock skew (0: all containers share the host clock), rounded up.  Finished results keep 3.0.
HOP_OVERLAP_S = 3.2
KEY_FILE = Path("/home/user/tifs/hop_key.hex")

# the same source runs in the member's process (tifs.probes, inside the GCS container)
HOP_PORT_SRC = r'''
import hashlib, hmac
def hop_port(key_hex, mech, period_s, slot):
    d = hmac.new(bytes.fromhex(key_hex), f"{mech}|{float(period_s):.3f}|{int(slot)}".encode(), hashlib.sha256).digest()
    return 20000 + int.from_bytes(d[:4], "big") % 40000
def ip_alias(key_hex, seg, period_s, slot, prefix, lo, n):
    d = hmac.new(bytes.fromhex(key_hex), f"ip_shuffle|{seg}|{float(period_s):.3f}|{int(slot)}".encode(),
                 hashlib.sha256).digest()
    return f"{prefix}.{lo + int.from_bytes(d[:4], 'big') % n}"
'''
exec(HOP_PORT_SRC)

# keyed ip_shuffle (TIFS_IPS_MODE=move, 2026-12-25, docs/MTD_MECHANISM_REDESIGN.md D2): the service alias of slot
# floor(t / P) on each segment is ip_alias(key, seg, P, slot, prefix, lo, n); the same key file as the port hops.
# Alias ranges: the ones the registered ip_shuffle already used (wired .100-.199, Wi-Fi .150-.199).
IPS_RANGES = {"wired": (100, 100), "wifi": (150, 50)}


def run_key(seed: int) -> str:
    """A key of its own for every block.  With event moves the slot counter starts at 0 in every run, so one key for all
    runs would put the services and decoys on the same ports in every block."""
    return hashlib.sha256(f"tifs run {int(seed)}".encode()).hexdigest()


def load_key() -> str:
    if os.environ.get("TIFS_HOP_KEY"):              # set by the runner of one experiment (run_key)
        return os.environ["TIFS_HOP_KEY"]
    if not KEY_FILE.exists():
        KEY_FILE.write_text(secrets.token_hex(32))
    return KEY_FILE.read_text().strip()


HOP_KEY = load_key() if HOP_SCHEDULE else ""
