"""Test helper: an `iptables-restore --noflush <<'TIFS_RULES' ...` transaction (multi_mtd._swap) expanded into the
equivalent one-rule commands, so recorder-based tests can keep matching single iptables commands."""


def expand(cmd):
    if not cmd.startswith("iptables-restore"):
        return [cmd]
    out, table = [], "filter"
    for line in cmd.splitlines()[1:]:
        if line.startswith("*"):
            table = line[1:]
        elif line.startswith(("-A ", "-F ")):
            out.append("iptables " + ("" if table == "filter" else f"-t {table} ") + line)
    return out
