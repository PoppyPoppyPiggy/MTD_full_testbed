#!/bin/bash
# End-to-end run library (sourced by pipeline/00_run_all.sh).
#   step NAME "description" CMD...   run CMD once, recorded:
#     console/NAME.log + console/NAME.timing   terminal transcript with timing (util-linux script -T; replay with
#                                              scriptreplay -t NAME.timing NAME.log)
#     steps/NAME.json                          provenance: git hash, command, inputs (sha256), start/end, rc
#     steps/NAME.done                          resume marker: a rerun of 00_run_all.sh skips the step
#   status.json                                current step + state, read by tools/live_dashboard.py
# A failing step stops the run (rc != 0); fix and rerun 00_run_all.sh with the same RUN_ID to resume.

E2E_ROOT=${E2E_ROOT:-/home/user/tifs/e2e}
RUN_ID=${RUN_ID:-e2e_$(date +%Y%m%dT%H%M)}
RUN=$E2E_ROOT/$RUN_ID
L=/home/user/tifs/wt_flow39/dvd_lite/dvd_attacks_lpc
mkdir -p "$RUN/steps" "$RUN/console" "$RUN/logs"
STEPS_PLANNED=()

_json_str() { python3 -c 'import json,sys; print(json.dumps(sys.argv[1]))' "$1"; }

CHAIN=${CHAIN:-main}         # main (testbed, in order) | cti | ppo (offline chains run beside it)

status() {   # status STATE STEP DESC
  python3 - "$RUN" "$1" "$2" "$3" "$CHAIN" <<'EOF'
import json, sys, time, pathlib
run, state, step, desc, chain = sys.argv[1:6]
p = pathlib.Path(run) / f"status_{chain}.json"
s = json.loads(p.read_text()) if p.exists() else {"run": pathlib.Path(run).name, "chain": chain, "history": []}
now = time.strftime("%Y-%m-%dT%H:%M:%S%z")
s.update(state=state, step=step, desc=desc, updated=now, console=f"console/{step}.log")
if state == "running":
    s["history"].append({"step": step, "desc": desc, "start": now})
elif s["history"] and s["history"][-1]["step"] == step:
    s["history"][-1].update(end=now, result=state)
p.write_text(json.dumps(s, indent=1, ensure_ascii=False))
EOF
}

step() {
  local name=$1 desc=$2; shift 2
  if [ -f "$RUN/steps/$name.done" ]; then
    echo "[$(date +%T)] skip $name (done)"; return 0
  fi
  echo "[$(date +%T)] >>> $name: $desc"
  status running "$name" "$desc"
  local t0; t0=$(date +%s)
  # the command runs under `script` so its terminal output (colours, progress) is kept with timing
  script -q -f -e -T "$RUN/console/$name.timing" -O "$RUN/console/$name.log" -c "$*"
  local rc=$?
  python3 - "$RUN" "$name" "$desc" "$rc" "$t0" "$L" "$*" "${INPUTS:-}" <<'EOF'
import hashlib, json, subprocess, sys, time, pathlib
run, name, desc, rc, t0, L, cmd, inputs = sys.argv[1:9]
def sha(p):
    p = pathlib.Path(p)
    if p.is_file():
        return hashlib.sha256(p.read_bytes()).hexdigest()[:16]
    return "dir" if p.is_dir() else "missing"
G = ["git", "-c", "safe.directory=*", "-C", L]
git = subprocess.run(G + ["rev-parse", "--short", "HEAD"], capture_output=True, text=True).stdout.strip()
dirty = bool(subprocess.run(G + ["status", "--porcelain", "--untracked-files=no"],
                            capture_output=True, text=True).stdout.strip())
pathlib.Path(run, "steps", f"{name}.json").write_text(json.dumps({
    "step": name, "desc": desc, "cmd": cmd, "rc": int(rc), "git": git, "git_dirty": dirty,
    "start": time.strftime("%Y-%m-%dT%H:%M:%S%z", time.localtime(int(t0))),
    "end": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "seconds": int(time.time()) - int(t0),
    "inputs": {p: sha(p) for p in inputs.split() if p}}, indent=1, ensure_ascii=False))
EOF
  if [ $rc -ne 0 ]; then
    status failed "$name" "$desc"
    echo "[$(date +%T)] !!! $name failed rc=$rc (console/$name.log)"; exit $rc
  fi
  touch "$RUN/steps/$name.done"
  status ok "$name" "$desc"
  echo "[$(date +%T)] <<< $name ok ($(( $(date +%s) - t0 )) s)"
}

as_user() { runuser -u user -- env HOME=/home/user "$@"; }

wait_for() {   # wait_for STEP: block until another chain has finished STEP (fails if it failed)
  local s=$1
  echo "[$(date +%T)] waiting for $s"
  until [ -f "$RUN/steps/$s.done" ]; do
    if [ -f "$RUN/steps/$s.json" ] && grep -q '"rc": [1-9]' "$RUN/steps/$s.json"; then
      echo "dependency $s failed"; exit 1
    fi
    sleep 60
  done
}
