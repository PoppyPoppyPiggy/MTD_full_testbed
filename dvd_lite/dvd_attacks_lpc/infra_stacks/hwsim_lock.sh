# Shared hwsim lock (sourced). mac80211_hwsim is one kernel module for the whole machine: reloading it removes every
# radio, also those of other projects (TIFS lost all its radios this way on 19 Dec 01:41:53, OVERNIGHT_LOG).
# Protocol, a flock(1) on one file:
#   - a user of existing radios (TIFS runners, rewire_wifi.sh) holds a SHARED lock while it needs them;
#   - a script that loads / reloads / unloads the module takes an EXCLUSIVE lock first and waits for it:
#       exec 9>>/run/lock/hwsim.lock; flock -x 9     # then modprobe -r / modprobe mac80211_hwsim ...
#     It gets the lock only when no TIFS runner holds its shared lock, and TIFS waits while it holds it.
# /run/lock is world-writable (1777) and is cleared at boot, so a crashed holder never leaves a stale lock
# (flock locks die with the process anyway).
HWSIM_LOCK=${HWSIM_LOCK:-/run/lock/hwsim.lock}
hwsim_lock_shared() {          # usage: hwsim_lock_shared TAG   (holds fd 8 until the caller exits)
  exec 8>>"$HWSIM_LOCK"
  chmod 666 "$HWSIM_LOCK" 2>/dev/null
  until flock -s -w 60 8; do
    echo "$(date +%T) [$1] $HWSIM_LOCK is held exclusively (another project is reloading hwsim): waiting"
  done
}
