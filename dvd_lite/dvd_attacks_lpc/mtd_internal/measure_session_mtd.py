#!/usr/bin/env python3
"""The three mechanisms of session_mtd.py on the DVD: do they work, and how long is the flight link gone?  One stack, one flight, about 5 min.

  TIFS_STACK=1 measure_session_mtd.py OUT.json [KEY_CHANGES]          root on the WSL host; no other run on this stack
Key change: longest silence of the flight telemetry at the ground station around every change (wlan2 capture), against the silence
in equally long quiet pieces; is the station with the old key out, does it get in again?
Session reset: seconds until a held attacker connection ends, does a new one work.   Mission restore: seconds, before and after an
injected route.  Nothing is judged here; the numbers replace the assumptions of stage_sim (5 s, no gap).
"""
import json
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent)]
import session_mtd as sm  # noqa: E402
from tifs import wifi_attacker as wa  # noqa: E402
from tifs.config import ATTACKER, CC_WIFI_IP, GCS, GCS_WIFI_IP, MAV_PORT  # noqa: E402
from tifs.pcapio import packets  # noqa: E402
from tifs.testbed import fc_state, pid, prepare, run_attack, sh  # noqa: E402

HOLD = """
import socket,time
s=socket.create_connection((%r,%d),timeout=5); s.settimeout(5); n=0
print("open",flush=True)
try:
    while True:
        b=s.recv(4096)
        if not b: break
        n+=len(b)
except OSError as e: print(type(e).__name__)
print(time.time(),n)
""" % (CC_WIFI_IP, MAV_PORT)


def hold():
    p = subprocess.Popen(["docker", "exec", ATTACKER, "python3", "-c", HOLD], stdout=subprocess.PIPE, text=True)
    return p if p.stdout.readline().strip() == "open" else None


def longest_gap(t, a, b):
    """longest silence inside [a, b]"""
    t = [a, *[x for x in t if a < x < b], b]
    return round(max(y - x for x, y in zip(t, t[1:])), 3)


def main(out, n):
    key, r = sm.WifiKeyRotation(), {"key": [], "mission": {}}
    cap = ses = None
    try:
        key.prepare()
        time.sleep(5)
        r["prepare"] = prepare("flight")
        r["join"] = wa.join()

        mission = sm.MissionRefresh()
        r["mission"]["save"] = mission.save()
        r["mission"]["intact"] = [mission.refresh() for _ in range(3)]
        sh(f"docker cp {HERE.parent / 'cti/attack_lib.py'} {ATTACKER}:/tmp/attack_lib.py", check=True)
        r["before"] = fc_state()
        run_attack("waypoint_inject", 20, 1.0, wa.endpoints())
        r["injected"] = fc_state()
        r["mission"]["after_injection"] = mission.refresh()
        r["restored"] = fc_state()

        ses = sm.SessionReset()
        h = hold()
        t = time.time()
        r["session"] = {"held_opened": h is not None, "reset": ses.reset()}
        if h:
            try:
                r["session"]["held_ended_after_s"] = round(float(h.communicate(timeout=20)[0].split()[-2]) - t, 2)
            except subprocess.TimeoutExpired:
                h.kill()
                r["session"]["held_ended_after_s"] = None
        h = hold()
        r["session"]["new_connection_works"] = h is not None
        if h:
            h.kill()
        ses.revert()                                  # the key change is measured without the session rules

        pcap = Path(out).with_suffix(".pcap")
        cap = subprocess.Popen(["nsenter", "-t", pid(GCS), "-n", "tcpdump", "-i", "wlan2", "-w", str(pcap), f"udp and dst host {GCS_WIFI_IP}"],
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        time.sleep(10)
        for i in range(n):
            was_in = wa.status()["associated"] if i == 0 else None
            e = key.rotate()
            time.sleep(8)
            r["key"].append({**e, "attacker_in_before": was_in, "attacker_in_after": wa.status()["associated"] if i == 0 else None})
        r["old_key_gets_in_again"] = wa.join(timeout=10)["associated"]
        cap.terminate()
        cap.wait(10)
        t = [float(p.time) for p in packets(pcap)]
        for e in r["key"]:
            a = e["t"] + e.get("apply_s", 10) + 1
            e["link_gap_s"], e["quiet_gap_s"] = longest_gap(t, e["t"] - .5, a), longest_gap(t, a + 1, a + 6)
        pcap.unlink()
    finally:
        if cap and cap.poll() is None:
            cap.terminate()
        for undo in (ses and ses.revert, wa.leave, key.restore):      # one that fails must not keep the others from running
            try:
                undo and undo()
            except Exception as e:
                r.setdefault("cleanup_failed", []).append(repr(e)[-300:])
        Path(out).write_text(json.dumps(r, indent=1, default=str))
        if "cleanup_failed" in r:
            print("CLEAN-UP FAILED, look at the stack:", r["cleanup_failed"], file=sys.stderr)
    print(json.dumps({"link_gap_s": [e["link_gap_s"] for e in r["key"]], "quiet_gap_s": [e["quiet_gap_s"] for e in r["key"]],
                      "session": r["session"], "mission": r["mission"], "old_key_gets_in_again": r["old_key_gets_in_again"]}, default=str))


if __name__ == "__main__":
    main(sys.argv[1], int(sys.argv[2]) if len(sys.argv) > 2 else 10)
