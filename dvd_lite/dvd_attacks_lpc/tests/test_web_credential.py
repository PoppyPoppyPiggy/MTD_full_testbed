"""mtd_internal/web_credential.py on a real SQLite file: the statement run inside the companion computer."""
import json
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "mtd_internal"))
import web_credential as wc  # noqa: E402

pytest.importorskip("werkzeug")


@pytest.fixture
def cred(tmp_path, monkeypatch):
    db = tmp_path / "telemetry.db"
    c = sqlite3.connect(db)
    c.execute("create table user (id integer, username text, password_hash text)")
    c.executemany("insert into user values (?, ?, ?)", [(1, "admin", "old"), (2, "guest", "keep")])
    c.commit()
    run, code = subprocess.run, wc.SET_PASSWORD.replace("/instance/telemetry.db", str(db))
    monkeypatch.setattr(wc.subprocess, "run",
                        lambda cmd, **kw: run([sys.executable, "-c", code], **kw))
    x = wc.WebCredential(log_path=tmp_path / "log.jsonl")
    x.hashes = lambda: dict(sqlite3.connect(db).execute("select username, password_hash from user"))
    return x


def test_rotation_replaces_only_the_admin_password(cred):
    from werkzeug.security import check_password_hash
    cred.rotate()
    first = cred.password
    h = cred.hashes()
    assert check_password_hash(h["admin"], first) and not check_password_hash(h["admin"], wc.DEFAULT)
    assert h["guest"] == "keep"
    cred.rotate()
    assert cred.password != first and len(cred.password) == wc.LENGTH and set(cred.password) <= set(wc.ALPHABET)
    cred.restore()
    assert check_password_hash(cred.hashes()["admin"], wc.DEFAULT)


def test_log_has_every_change_and_no_password(cred):
    cred.rotate()
    cred.restore()
    text = cred.log_path.read_text()
    assert [json.loads(x)["what"] for x in text.splitlines()] == ["move", "off"]
    assert wc.DEFAULT not in text and len(wc.ALPHABET) == len(set(wc.ALPHABET)) == 32
