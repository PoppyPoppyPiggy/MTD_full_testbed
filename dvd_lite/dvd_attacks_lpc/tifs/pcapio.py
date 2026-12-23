"""Open a capture whether it is stored as X.pcap or, after tools/pcap_zstd.sh, as X.pcap.zst (lossless; the
original's sha256 is in results/pcap_zstd/originals.sha256).  Readers pass the .pcap path they always used.

  resolve(p)     the file that exists: p, else p + '.zst' (else p)
  exists(p)      either form exists
  reader(p)      context manager -> scapy PcapReader (a .zst is decompressed as a stream by `zstd -dc`)
  packets(p)     iterator over the packets (same as iterating reader(p))
  as_file(p)     context manager -> path of a plain .pcap (a temporary decompressed copy for a .zst), for tools that
                 need a file, e.g. tcpdump -r
"""
from __future__ import annotations

import contextlib
import os
import subprocess
import tempfile
from pathlib import Path


def resolve(p) -> Path:
    p = Path(p)
    if p.exists() or p.suffix == ".zst":
        return p
    z = p.with_name(p.name + ".zst")
    return z if z.exists() else p


def exists(p) -> bool:
    return resolve(p).exists()


def stored_size(p) -> int:
    q = resolve(p)
    return q.stat().st_size if q.exists() else 0


@contextlib.contextmanager
def reader(p):
    from scapy.all import PcapReader
    q = resolve(p)
    if q.suffix != ".zst":
        with PcapReader(str(q)) as rd:
            yield rd
        return
    proc = subprocess.Popen(["zstd", "-dcq", str(q)], stdout=subprocess.PIPE)
    try:
        rd = PcapReader(proc.stdout)
        yield rd
        if not proc.stdout.read(1) and proc.wait() != 0:      # read to the end, but zstd stopped early: damaged file
            raise OSError(f"{q}: zstd -d failed with code {proc.returncode}; the packets read are incomplete")
    finally:
        try:
            proc.stdout.close()
        finally:
            proc.kill()
            proc.wait()


def packets(p):
    with reader(p) as rd:
        yield from rd


@contextlib.contextmanager
def as_file(p):
    q = resolve(p)
    if q.suffix != ".zst":
        yield q
        return
    fd, tmp = tempfile.mkstemp(suffix=".pcap")
    os.close(fd)
    try:
        subprocess.run(["zstd", "-dcqf", str(q), "-o", tmp], check=True)
        yield Path(tmp)
    finally:
        Path(tmp).unlink(missing_ok=True)
