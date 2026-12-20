# Disk and capture guards for the closed-loop runners (sourced; added 20 Dec 2026 after the WSL disk filled to 0 B
# and an orphan tcpdump of a set-aside run kept writing for 36 h, OVERNIGHT_LOG 20 Dec).
#   disk_guard TAG            before a run: wait (re-check every 60 s) while / has < RUN_MIN_FREE_GB free
#   size_watch RUN_GLOB &     during a run: if the run directory grows past RUN_CAP_MB, stop its captures and leave
#                             a marker file SIZE_CAP_EXCEEDED in it (the runner then sets the run aside as a testbed
#                             fault and runs the same arm, same seed, again - never decided on the outcome)
#   kill_stray_captures GLOB  after a run: stop any tcpdump still writing into that run's directory
# RUN_CAP_MB default 1024: the largest of the 341 closed-loop runs on record is 80.5 MB of capture (median 30.3 MB,
# p99 77.3 MB; results/pcap_zstd/sizes.txt), so 1 GB is ~13x the largest real run - only a runaway capture hits it.
RUN_MIN_FREE_GB=${RUN_MIN_FREE_GB:-50}
RUN_CAP_MB=${RUN_CAP_MB:-1024}

free_gb() { df -BG --output=avail / | tail -1 | tr -dc 0-9; }

disk_guard() {
  local f
  while f=$(free_gb); [ "$f" -lt "$RUN_MIN_FREE_GB" ]; do
    echo "$(date +%T) [$1] disk guard: / has ${f} GB free (< ${RUN_MIN_FREE_GB} GB): paused, no run started"
    [ -n "${RUN_GUARD_STOP:-}" ] && [ -f "$RUN_GUARD_STOP" ] && return 1
    sleep 60
  done
}

# tcpdump processes whose -w target lies in a directory matching the glob's last component
_capture_pids() {
  local name; name=$(basename "$1")
  pgrep -af tcpdump | while read -r pid cmd; do
    w=$(sed -n 's/.* -w \([^ ]*\).*/\1/p' <<< "$cmd")
    [ -n "$w" ] || continue
    case "$(basename "$(dirname "$w")")" in $name) echo "$pid" ;; esac
  done
}

kill_stray_captures() {
  local p
  for p in $(_capture_pids "$1"); do
    echo "$(date +%T) stray capture after the run: tcpdump pid $p ($(tr '\0' ' ' < /proc/$p/cmdline 2>/dev/null | cut -c1-160)): stopped"
    kill -INT "$p" 2>/dev/null; sleep 1; kill -KILL "$p" 2>/dev/null
  done
}

size_watch() {
  local d mb
  while sleep 30; do
    d=$(ls -d $1 2>/dev/null | head -1)
    [ -n "$d" ] || continue
    mb=$(du -sm "$d" 2>/dev/null | cut -f1)
    if [ "${mb:-0}" -gt "$RUN_CAP_MB" ]; then
      echo "$(date +%T) size cap: $d is ${mb} MB (> ${RUN_CAP_MB} MB): captures stopped"
      echo "${mb} MB > ${RUN_CAP_MB} MB at $(date -Is)" > "$d/SIZE_CAP_EXCEEDED"
      kill_stray_captures "$1"
      return
    fi
  done
}
