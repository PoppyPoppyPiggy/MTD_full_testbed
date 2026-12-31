"""infra_stacks/mtd_guard.sh with docker / nsenter shims: leftover TM_* rules are flushed (chains kept), a clean
namespace is left alone, stack 0 uses the plain container name (regression: stack 4, 27 Dec 2026)."""
import os
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

DOCKER = """#!/bin/bash
echo "docker $*" >> "$CALLS"
[ "$1" = inspect ] && { echo 4242; exit 0; }
exit 0
"""
NSENTER = """#!/bin/bash
echo "nsenter $*" >> "$CALLS"
shift 3            # -t PID -n
if [ "$1" = iptables-save ]; then cat "$RULES"; exit 0; fi
if [ "$1" = iptables ] && [ "$4" = -S ]; then
  grep -q '^-A TM_' "$RULES" && { echo "-N TM_MAV_PORT_HOP"; echo "-N TM_WEB_PORT_HOP"; echo "-N OTHER"; }
  exit 0
fi
exit 0
"""


def run_guard(tmp, rules, k=4):
    b = tmp / "bin"
    b.mkdir(exist_ok=True)
    for n, s in (("docker", DOCKER), ("nsenter", NSENTER)):
        (b / n).write_text(s)
        (b / n).chmod(0o755)
    (tmp / "rules").write_text(rules)
    calls = tmp / "calls"
    calls.write_text("")
    env = {**os.environ, "PATH": f"{b}:{os.environ['PATH']}", "RULES": str(tmp / "rules"), "CALLS": str(calls)}
    r = subprocess.run(["bash", "-c", f"source {ROOT}/infra_stacks/mtd_guard.sh; mtd_guard {k} test"],
                       env=env, capture_output=True, text=True)
    return r, calls.read_text()


def test_leftover_rules_are_flushed(tmp_path):
    rules = "*filter\n-A TM_MAV_PORT_HOP ! -i lo -p tcp --dport 5760 -j REJECT\n-A INPUT -j TM_MAV_PORT_HOP\nCOMMIT\n"
    r, calls = run_guard(tmp_path, rules)
    assert r.returncode == 0
    assert "1 leftover TM_* rules in tifs-s4-companion-computer-lite" in r.stdout
    assert "-F TM_MAV_PORT_HOP" in calls and "-F TM_WEB_PORT_HOP" in calls
    assert "-F OTHER" not in calls and "-X" not in calls          # only TM_ chains, flushed not deleted


def test_clean_namespace_untouched(tmp_path):
    r, calls = run_guard(tmp_path, "*filter\n-A INPUT -j TM_MAV_PORT_HOP\nCOMMIT\n")
    assert r.returncode == 0 and r.stdout == ""
    assert " -F " not in calls


def test_stack0_plain_name(tmp_path):
    r, calls = run_guard(tmp_path, "", k=0)
    assert "inspect -f {{.State.Pid}} companion-computer-lite" in calls
