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
import os
import secrets
from pathlib import Path

HOP_SCHEDULE = os.environ.get("TIFS_HOP_SCHEDULE") == "1"
HOP_OVERLAP_S = 3.0
KEY_FILE = Path("/home/user/tifs/hop_key.hex")

# the same source runs in the member's process (tifs.probes, inside the GCS container)
HOP_PORT_SRC = r'''
import hashlib, hmac
def hop_port(key_hex, mech, period_s, slot):
    d = hmac.new(bytes.fromhex(key_hex), f"{mech}|{float(period_s):.3f}|{int(slot)}".encode(), hashlib.sha256).digest()
    return 20000 + int.from_bytes(d[:4], "big") % 40000
'''
exec(HOP_PORT_SRC)


def load_key() -> str:
    if not KEY_FILE.exists():
        KEY_FILE.write_text(secrets.token_hex(32))
    return KEY_FILE.read_text().strip()


HOP_KEY = load_key() if HOP_SCHEDULE else ""
