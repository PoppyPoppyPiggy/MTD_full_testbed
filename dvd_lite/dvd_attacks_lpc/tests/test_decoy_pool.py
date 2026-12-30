"""tifs/decoy_pool.py: number and place of the MAVLink decoys."""
from tifs.decoy_pool import DECOY_MAX, decoy_count, decoy_ports

KEY = "ab" * 32


def test_count_follows_intensity():
    n = [decoy_count(u / 8) for u in range(9)]
    assert n == list(range(DECOY_MAX + 1))
    assert decoy_count(-1) == 0 and decoy_count(2) == DECOY_MAX


def test_more_intensity_only_adds_decoys():
    few, many = decoy_ports(KEY, 7, 2), decoy_ports(KEY, 7, 8)
    assert many[:2] == few and len(set(many)) == 8
    assert all(20000 <= p < 60000 for p in many)


def test_set_changes_with_slot():
    assert not set(decoy_ports(KEY, 7, 8)) & set(decoy_ports(KEY, 8, 8))


def test_never_on_a_port_in_use():
    first = decoy_ports(KEY, 7, 1)[0]
    assert first not in decoy_ports(KEY, 7, 8, taken=[first])
