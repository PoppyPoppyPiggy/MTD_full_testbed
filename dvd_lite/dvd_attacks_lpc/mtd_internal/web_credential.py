"""Rotation of the companion computer's web login password (credential rotation of an internal asset).

What moves: the password of the web user "admin" in the CC's own database, from the published default to 20 characters
of a 32-symbol alphabet (32^20 = 2^100 values), drawn anew at every rotation.  The web application reads the hash at each
login, so a rotation takes effect at the next login and does not touch the C2 link: unlike the Wi-Fi key it can be
rotated in flight.  Sessions that are already logged in stay (the cookie holds only the user id).  The operator is told
the new password on the control channel (`password`).

Scope: against a guessing attacker the first rotation already takes the default out of the word list and later ones add
nothing.  Repeating it matters only for an attacker who has obtained a password.  The mechanism is not one of the nine in
tifs.config.MECHS, so the trained policies do not drive it; mtd/stage_run.py schedules it at a fixed rate.
"""
import json
import secrets
import subprocess
import time
from typing import Dict

from tifs.config import CC

DEFAULT = "cyberdrone"                                   # interface/app.py add_default_user
ALPHABET = "abcdefghjkmnpqrstuvwxyz23456789_"            # 32 symbols, no look-alikes
LENGTH = 20
SET_PASSWORD = r'''
import sqlite3, sys
from werkzeug.security import generate_password_hash
c = sqlite3.connect("/instance/telemetry.db", timeout=5)
n = c.execute("update user set password_hash = ? where username = 'admin'",
              (generate_password_hash(sys.stdin.read()),)).rowcount
c.commit()
print(n)
'''


class WebCredential:
    def __init__(self, log=None, log_path=None):
        self.password, self.log, self.log_path = DEFAULT, [] if log is None else log, log_path

    def _set(self, password: str, what: str) -> Dict:
        t0 = time.time()
        r = subprocess.run(["docker", "exec", "-i", CC, "python3", "-c", SET_PASSWORD], input=password,
                           capture_output=True, text=True, timeout=30)
        if r.stdout.strip() != "1":
            raise RuntimeError(f"web password not changed: {r.stderr[-200:]}")
        self.password = password
        e = {"t": time.time(), "mech": "web_cred_rot", "what": what, "apply_s": round(time.time() - t0, 3)}
        self.log.append(e)
        if self.log_path:
            with open(self.log_path, "a") as f:
                f.write(json.dumps(e) + "\n")
        return e

    def rotate(self) -> Dict:
        return self._set("".join(secrets.choice(ALPHABET) for _ in range(LENGTH)), "move")

    def restore(self) -> Dict:
        return self._set(DEFAULT, "off")
