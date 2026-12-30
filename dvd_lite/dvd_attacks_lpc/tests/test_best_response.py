"""tifs/attacker/best_response.py: the two choices of the L4 seeker."""
import math

from tifs.attacker.best_response import BestResponse


def test_looks_first_only_when_it_pays():
    b = BestResponse()
    assert not b.look_first(1000)                          # nothing measured yet: behaves like L3
    b.saw_endpoint(50, alive=True)
    b.saw_endpoint(50, alive=False)
    assert b.rate() == 0.01
    b.failed_attempt(30.0)
    b.looked(3.0)
    # s * 30 > 3  <=>  1 - exp(-0.01 t) > 0.1
    t = -math.log(0.9) / 0.01
    assert not b.look_first(t - 0.1) and b.look_first(t + 0.1)


def test_a_defence_that_never_moves_is_not_checked():
    b = BestResponse()
    b.failed_attempt(30.0)
    b.looked(3.0)
    b.saw_endpoint(500, alive=True)
    assert not b.look_first(10_000)


def test_scan_order_is_success_per_second():
    b = BestResponse()
    assert b.scan_order() == ["ports", "address"]
    b.scanned("ports", False, 30)
    b.scanned("address", True, 10)
    assert b.scan_order() == ["address", "ports"]


def test_scan_order_is_cheapest_in_expectation():
    """the q / c rule against brute force on the expected time of both orders"""
    for q1, c1, q2, c2 in ((.9, 30, .2, 5), (.3, 10, .6, 40), (.5, 20, .5, 10)):
        ports_first = c1 + (1 - q1) * c2
        address_first = c2 + (1 - q2) * c1
        assert (q1 / c1 > q2 / c2) == (ports_first < address_first)
