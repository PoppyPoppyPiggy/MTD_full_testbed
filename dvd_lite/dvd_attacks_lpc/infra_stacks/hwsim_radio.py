#!/usr/bin/env python3
"""Add, remove and list mac80211_hwsim radios at run time over generic netlink (no module reload, no extra tool).

    hwsim_radio.py list                 every hwsim radio: id and wiphy name
    hwsim_radio.py new NAME [NAME ...]  one radio per name (the wiphy is called NAME)
    hwsim_radio.py del NAME [NAME ...]  remove radios by name (only the ones this project made: names tifs-s*)

Radios made by `modprobe mac80211_hwsim radios=N` (the original DVD stack) are listed but never removed here.
Needs root (CAP_NET_ADMIN). Uses only the kernel's MAC80211_HWSIM generic netlink family.
"""
import os
import socket
import struct
import sys

NETLINK_GENERIC, GENL_ID_CTRL = 16, 0x10
NLM_F_REQUEST, NLM_F_ACK, NLM_F_DUMP = 0x1, 0x4, 0x300
NLMSG_ERROR, NLMSG_DONE = 2, 3
CTRL_CMD_GETFAMILY, CTRL_ATTR_FAMILY_ID, CTRL_ATTR_FAMILY_NAME = 3, 1, 2
HWSIM_CMD_NEW_RADIO, HWSIM_CMD_DEL_RADIO, HWSIM_CMD_GET_RADIO = 4, 5, 6
HWSIM_ATTR_RADIO_ID, HWSIM_ATTR_RADIO_NAME = 10, 17


def _attr(t, payload):
    n = 4 + len(payload)
    return struct.pack("HH", n, t) + payload + b"\0" * ((4 - n % 4) % 4)


def _attrs(buf):
    out, i = {}, 0
    while i + 4 <= len(buf):
        n, t = struct.unpack_from("HH", buf, i)
        if n < 4:
            break
        out[t & 0x7FFF] = buf[i + 4:i + n]
        i += (n + 3) & ~3
    return out


class Genl:
    def __init__(self):
        self.s = socket.socket(socket.AF_NETLINK, socket.SOCK_RAW, NETLINK_GENERIC)
        self.s.bind((0, 0))
        self.seq = 0

    def req(self, family, cmd, payload=b"", flags=NLM_F_REQUEST | NLM_F_ACK):
        self.seq += 1
        body = struct.pack("BBH", cmd, 1, 0) + payload
        self.s.send(struct.pack("IHHII", 16 + len(body), family, flags, self.seq, 0) + body)
        msgs = []
        while True:
            data = self.s.recv(65536)
            i = 0
            while i < len(data):
                n, typ, fl, seq, pid = struct.unpack_from("IHHII", data, i)
                if typ == NLMSG_ERROR:
                    err = struct.unpack_from("i", data, i + 16)[0]
                    if err < 0:
                        raise OSError(-err, os.strerror(-err))
                    return msgs, err
                if typ == NLMSG_DONE:
                    return msgs, 0
                msgs.append(_attrs(data[i + 20:i + n]))
                i += (n + 3) & ~3
            if not flags & NLM_F_DUMP and msgs and not flags & NLM_F_ACK:
                return msgs, 0

    def family(self, name):
        msgs, _ = self.req(GENL_ID_CTRL, CTRL_CMD_GETFAMILY, _attr(CTRL_ATTR_FAMILY_NAME, name.encode() + b"\0"))
        return struct.unpack("H", msgs[0][CTRL_ATTR_FAMILY_ID][:2])[0]


def radios(g, fam):
    msgs, _ = g.req(fam, HWSIM_CMD_GET_RADIO, flags=NLM_F_REQUEST | NLM_F_DUMP)
    return [(struct.unpack("I", m[HWSIM_ATTR_RADIO_ID][:4])[0],
             m.get(HWSIM_ATTR_RADIO_NAME, b"").rstrip(b"\0").decode()) for m in msgs]


def main():
    if len(sys.argv) < 2 or sys.argv[1] not in ("list", "new", "del"):
        sys.exit(__doc__)
    g = Genl()
    fam = g.family("MAC80211_HWSIM")
    if sys.argv[1] == "list":
        for rid, name in radios(g, fam):
            print(rid, name)
        return
    have = {n for _, n in radios(g, fam)}
    for name in sys.argv[2:]:
        if not name.startswith("tifs-s"):
            sys.exit(f"refusing {name}: only tifs-s* radios are managed here")
        if sys.argv[1] == "new":
            if name in have:
                print(f"{name} exists")
                continue
            _, rid = g.req(fam, HWSIM_CMD_NEW_RADIO, _attr(HWSIM_ATTR_RADIO_NAME, name.encode()))
            print(f"new {name} id={rid}")
        else:
            if name not in have:
                print(f"{name} absent")
                continue
            g.req(fam, HWSIM_CMD_DEL_RADIO, _attr(HWSIM_ATTR_RADIO_NAME, name.encode()))
            print(f"del {name}")


if __name__ == "__main__":
    main()
