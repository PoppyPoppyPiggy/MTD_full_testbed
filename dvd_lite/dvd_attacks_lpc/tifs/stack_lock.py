"""One user per stack.  /run/lock/tifs_testbed<k>.lock is held exclusively (stack 0: the lock the queue scripts use) and
/run/lock/hwsim.lock shared, which keeps other projects from reloading the radio module (infra_stacks/hwsim_lock.sh)."""
import fcntl
import os
from pathlib import Path

LOCK_DIR = Path("/run/lock")
_held = []                                    # open files: the locks last until the process ends


def lock_stacks(stacks) -> None:
    """raises SystemExit when a stack is in use; a child process of the holder (TIFS_LOCKED) takes no lock"""
    mine = set(filter(None, os.environ.get("TIFS_LOCKED", "").split(",")))
    for name, mode in [(f"tifs_testbed{k}.lock", fcntl.LOCK_EX) for k in stacks if str(k) not in mine] + \
            ([] if mine else [("hwsim.lock", fcntl.LOCK_SH)]):
        f = open(LOCK_DIR / name, "a")
        try:
            fcntl.flock(f, mode | fcntl.LOCK_NB)
        except OSError:
            raise SystemExit(f"{LOCK_DIR / name} is held by another process: not started") from None
        _held.append(f)
    os.environ["TIFS_LOCKED"] = ",".join(sorted(mine | {str(k) for k in stacks}))
