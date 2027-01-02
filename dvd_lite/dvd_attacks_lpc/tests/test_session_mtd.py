"""mtd_internal/session_mtd.py and mission_restore.py, against a real kernel (own network namespace) and the decoy autopilot."""
import json
import os
import shutil
import socket
import subprocess
import sys
import threading
import time
import types
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "mtd_internal"), str(ROOT)]
import session_mtd as sm  # noqa: E402

SERVER = '''
import socket,subprocess,sys,time
sys.path[:0]=[%r]
import session_mtd as sm
import fcntl,struct
q=socket.socket(); fcntl.ioctl(q,0x8914,struct.pack("16sh",b"lo",1|64))          # loopback up
def run(c,check=True):
    r=subprocess.run(c,shell=True,capture_output=True,text=True)
    assert not (check and r.returncode), r.stderr
    return r
s=socket.socket(); s.bind(("127.0.0.1",5760)); s.listen(9)
def alive(c):
    try:
        c.sendall(b"x"); time.sleep(.1); c.sendall(b"x"); return True
    except OSError: return False
def connect(): c=socket.create_connection(("127.0.0.1",5760)); s.accept(); return c
import builtins; keep=[]; acc=s.accept
def connect():
    c=socket.create_connection(("127.0.0.1",5760),timeout=3); keep.append(acc()); return c
before=connect()
# this test lives on the loopback, so the rule's loopback exemption is off and the connections are marked one way
r=sm.SessionReset(run=run,port=5760,skip="")
a=connect(); out=[alive(before),alive(a)]
r.reset(); b=connect(); out+=[alive(before),alive(a),alive(b)]
r.reset(last_move=time.time()-1); out+=[alive(b)]                 # the move's overlap still runs
time.sleep(2.5); r.due(); out+=[alive(b),alive(connect())]
r.revert(); out+=[run("iptables-save | grep -c TM_SESSION",check=False).stdout.strip()]
print(out)
'''


@pytest.mark.skipif(os.geteuid() != 0 or not shutil.which("iptables") or
                    subprocess.run(["unshare", "-n", "true"]).returncode != 0, reason="needs root and a network namespace")
def test_reset_ends_open_connections_and_lets_new_ones_in():
    r = subprocess.run(["unshare", "-n", sys.executable, "-c", SERVER % str(ROOT / "mtd_internal")], capture_output=True, text=True, timeout=60)
    assert r.stdout.strip() == str([True, True, False, False, True, True, False, True, "0"]), r.stdout + r.stderr


def test_mission_is_repaired_only_when_it_differs(tmp_path):
    import mavlink_decoy_twin as twin
    v = twin.Vehicle(5760, {})
    srv = socket.socket()
    srv.bind(("127.0.0.1", 0)), srv.listen(5)

    def loop():
        while True:
            conn, addr = srv.accept()
            threading.Thread(target=twin.Session(conn, addr, 5760, v, {}, open(os.devnull, "w"), False).serve, daemon=True).start()
    threading.Thread(target=loop, daemon=True).start()
    f = tmp_path / "kept.json"

    def run(cmd):
        r = subprocess.run([sys.executable, str(ROOT / "mtd_internal/mission_restore.py"), cmd, str(f),
                            f"tcp:127.0.0.1:{srv.getsockname()[1]}"], capture_output=True, text=True, timeout=60)
        assert r.returncode == 0, r.stderr
        return json.loads(r.stdout.splitlines()[-1])
    own = list(v.mission)
    assert run("save") == {"items": len(own)}
    out = run("restore")
    assert not out["mission_changed"] and "restored" not in out
    v.mission = [(1, 2, 3.0)] * 4                                     # the attacker's route and mode
    v.set_mode(5)
    out = run("restore")
    assert out["mission_changed"] and out["restored"] and v.mode == 3 and v.mission[1:] == own[1:]
    v.mission = [(1, 2, 3.0)] * 4
    v.disarm()
    out = run("restore")
    assert not out["armed"] and "restored" not in out and v.mission[0] == (1, 2, 3.0)


class Shell:
    def __init__(self, comes_back=True):
        self.cmds, self.ok = [], comes_back

    def __call__(self, cmd, check=False, **_):
        self.cmds.append(cmd)
        out = "OK" if "reload" in cmd else f"wpa_state={'COMPLETED' if self.ok else 'SCANNING'}" if cmd.endswith("status") else ""
        return types.SimpleNamespace(stdout=out, returncode=0)

    def keys(self):
        return [c.count("00:00:00:00:00:00") for c in self.cmds if "printf" in c]


def test_old_key_goes_only_after_every_member_has_the_new_one(monkeypatch):
    s = Shell()
    k = sm.WifiKeyRotation(run=s)
    k.prepare()
    assert k.rotate()["what"] == "move" and s.keys() == [1, 2, 1] and k.key != "1234567890" and k.key in s.cmds[-2]
    s = Shell(comes_back=False)
    k = sm.WifiKeyRotation(run=s)
    k.prepare()
    monkeypatch.setattr(k, "_associated", lambda *a: False)
    assert k.rotate()["what"] == "refused" and k.key == "1234567890" and k.key in s.cmds[-2]
