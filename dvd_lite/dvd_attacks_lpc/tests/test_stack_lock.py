"""tifs/stack_lock.py: two campaigns cannot use one stack."""
import subprocess
import sys
from pathlib import Path

from tifs import stack_lock as sl

ROOT = Path(__file__).resolve().parents[1]


def try_lock(d, stacks, **env):
    code = f"import sys; sys.path.insert(0, {str(ROOT)!r}); from pathlib import Path; from tifs import stack_lock as s; " \
           f"s.LOCK_DIR = Path({str(d)!r}); s.lock_stacks({stacks!r})"
    return subprocess.run([sys.executable, "-c", code], env={"PATH": "/usr/bin", **env}).returncode == 0


def test_second_user_is_refused_and_children_are_not(tmp_path, monkeypatch):
    monkeypatch.setattr(sl, "LOCK_DIR", tmp_path)
    monkeypatch.setattr(sl, "_held", held := [])
    monkeypatch.delenv("TIFS_LOCKED", raising=False)
    monkeypatch.setenv("TIFS_LOCKED", "")
    sl.lock_stacks([0, 2])
    assert not try_lock(tmp_path, [0]) and try_lock(tmp_path, [1])
    assert try_lock(tmp_path, [2], TIFS_LOCKED="0,2")
    for f in held:
        f.close()
    assert try_lock(tmp_path, [0])


def test_radio_reload_blocks_a_start(tmp_path):
    import fcntl
    with open(tmp_path / "hwsim.lock", "a") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        assert not try_lock(tmp_path, [1])
