"""The hypotheses of the stage experiment as data: claim, runs, measure, decision rule, and the code behind each one.

docs/EXPERIMENT_DESIGN.md is generated from this file (tools/stage_report.py --design), tools/stage_report.py decides the
hypotheses from it, and tests/test_hypotheses.py fails when a function, log field or test named here does not exist.
So the text, the rule and the code cannot drift apart.

A contrast is a paired difference per block, "A - B", of one measure between two arms, with a bootstrap interval over
blocks (tools/stage_metrics.py block_bootstrap_diff).  The five primary hypotheses share a 5 % error rate (Bonferroni:
99 % intervals); a hypothesis with two contrasts needs both, which costs no extra correction.  A hypothesis is
  confirmed       when every contrast has its whole interval above `margin`
  reversed        when one contrast has its whole interval below -margin (margin 0: below 0)
  not confirmed   otherwise.  This never means "equal": the interval is reported
  void            when a floor or limit that belongs to the claim is broken in the arm that is defended
A verdict needs MIN_SHARE of the planned blocks complete; the planned number is fixed before the campaign and may be
raised once from the spread alone (docs/EXPERIMENT_DESIGN.md section 4).
Main attacker: level 4 (the strongest one we have), with the same time in every arm.
"""
from dataclasses import dataclass, field
from typing import Tuple

RUNNER, POLICY_RUNNER = "mtd/stage_run.py:run", "mtd/closed_loop_rate.py:run"


MIN_SHARE = 0.9


@dataclass(frozen=True)
class Hypothesis:
    id: str
    rank: int
    claim: str
    why: str                                  # expectation and its source
    reviewer: str
    contrasts: Tuple[Tuple[str, str], ...]    # (A, B): A - B is expected to be positive
    measure: str                              # column of tools/stage_report.py run_row
    fields: Tuple[str, ...]                   # meta.json fields the measure is computed from
    producer: str
    analysis: str
    guards: Tuple[str, ...]                   # tests
    if_not: str                               # what the paper says when it is not confirmed
    blocks: int = 30
    margin: float = 0.0
    primary: bool = True
    defended: str = ""                            # arm the floors and limits apply to; "" = the second of the first pair
    floors: Tuple[Tuple[str, float], ...] = ()    # (measure, minimum of its mean in the defended arm)
    within_budget: bool = False                   # the defended arm must keep the limits of docs/s40_phys_budget.json
    missing: Tuple[str, ...] = field(default=())

    @property
    def defended_arm(self):
        return self.defended or self.contrasts[0][1]

    @property
    def ci_level(self):
        return 1 - 0.05 / sum(h.primary for h in HYPOTHESES) if self.primary else 0.95

    @property
    def arms(self):
        return tuple(dict.fromkeys(a for c in self.contrasts for a in c))


PROGRESS = ("steps", "path", "window_s", "attacker")
HYPOTHESES = (
    Hypothesis(
        "H1", 1, "With every MTD mechanism on, the attacker gets less far in the same time than without MTD.",
        "Moving what the attacker has learned sends it back to discovery (Sengupta et al. 2020, attack phases). Earlier "
        "runs showed it only for one attacker that gave up after 3 tries (EVAL_CRITERIA 41b).",
        "R1-5, R1-6", (("none_L4", "all_L4"),), "progress", PROGRESS, RUNNER, "tools/stage_report.py:decide",
        ("tests/test_progress.py::test_progress_is_area_under_depth", "tests/test_seeker.py::test_moved_port_is_found_again"),
        "We report that MTD does not measurably slow an attacker that follows the moves, and give the time to each stage."),
    Hypothesis(
        "H2", 2, "PPO, which changes the intensities during the attack, holds the attacker back more than the best "
        "fixed intensities under the same resource limits.",
        "Expected from adaptive MTD work (Eghtesad et al. 2020), but NOT from our own data: 41b and 42 did not confirm "
        "it, because the fixed setting already stopped the old attacker.",
        "R1-6, R2-7", (("constant_L4", "ppo_L4"),), "progress", PROGRESS + ("resources",), POLICY_RUNNER, "tools/stage_report.py:decide",
        ("tests/test_poisson_moves.py::test_rho_changing_every_window_still_moves_at_rate",
         "tests/test_progress.py::test_progress_is_area_under_depth"),
        "PPO is presented as a way to find a policy that keeps the limits, not as better than a tuned fixed policy.",
        within_budget=True,
        missing=("policy files are only on the PC", "the policies were trained against the older attacker; the run tests "
                 "transfer, retraining on the new payoffs comes after January 3")),
    Hypothesis(
        "H3", 3, "The CTI input helps: PPO with CTI holds the attacker back more than PPO without it.",
        "The paper's central claim. Our own data point the other way or to no difference (41b: R -0.022, interval "
        "touches 0); CTI took an attack for benign traffic and the defence was lowered.",
        "R1-1, R1-3", (("ppo_nocti_L4", "ppo_L4"),), "progress", PROGRESS, POLICY_RUNNER,
        "tools/stage_report.py:decide",
        ("tests/test_poisson_moves.py::test_rho_changing_every_window_still_moves_at_rate",
         "tests/test_live_cti_hier.py::test_incremental_equals_batch"),
        "The title and the CTI claim are narrowed: CTI gives the operator the attack stage; no gain for the defence "
        "decision is claimed.",
        missing=("CTI model and policy files are only on the PC",
                 "no arm with deliberately wrong CTI yet, so the effect of CTI errors (R1-1) is only bounded by "
                 "comparing with and without CTI")),
    Hypothesis(
        "H4", 4, "Decoys and port moves together hold the attacker back more than either alone.",
        "Without port moves an insider finds the real service on the published port, whatever the decoys; port moves "
        "without decoys are found by one scan. Shuffling "
        "with decoys: Ge et al. 2022. Our 39d measured the pair for the older attacker.",
        "R1-4", (("ports_L4", "ports_decoys_L4"), ("decoys_L4", "ports_decoys_L4")), "progress", PROGRESS, RUNNER,
        "tools/stage_report.py:decide",
        ("tests/test_decoy_pool.py::test_count_follows_intensity", "tests/test_decoy_pool.py::test_set_changes_with_slot",
         "tests/test_stage_report.py::test_independence_gap"),
        "The defence model keeps the measured single effects and no gain from combining is claimed. Either way the "
        "gap to the independence formula (eq. 2) is reported."),
    Hypothesis(
        "H5", 5, "Against the full MTD, an attacker that looks only for what changed gets further than one that starts "
        "its reconnaissance again.",
        "Otherwise the defence was tested against an attacker that does not adapt. Levels L0 to L4 come from the "
        "original seeker; what each level does is defined, how much it helps is measured. L0 is no comparison: it "
        "cannot pass a moved port by construction.",
        "R1-2", (("all_L4", "all_L1"),), "progress", PROGRESS + ("endpoint_timeline",), RUNNER,
        "tools/stage_report.py:decide",
        ("tests/test_seeker.py::test_moved_port_is_found_again",
         "tests/test_seeker.py::test_level1_repeats_the_whole_reconnaissance",
         "tests/test_best_response.py::test_looks_first_only_when_it_pays"),
        "The levels are described as behaviours only and the results are given for each of them, without a ranking."),
    Hypothesis(
        "H6", 6, "The full MTD itself, without an attack, makes the drone's heartbeat late in less than 0.2 percentage "
        "points more of the time, and authorised clients keep their service.",
        "Port and address moves keep the old endpoint for 3.2 s, longer than the slowest measured reconnect (3.11 s). "
        "99.8 % is the C2 availability used in ITU-R M.2233, a design value.",
        "R1-7", (("all_idle", "none_idle"),), "c2_on_time", ("t_capture_start", "t_attack_start", "resources"), RUNNER,
        "tools/stage_report.py:decide", ("tests/test_stage_report.py::test_c2_margin",),
        "The measured loss of availability is given as a cost of the defence, and the rate that keeps the limit is "
        "reported.", blocks=10, margin=-0.002, primary=False, defended="all_idle", within_budget=True,
        floors=(("c2_on_time", 0.998), ("member_mav_ok", 0.99), ("member_web_ok", 0.99))),
)


def by_id(hid: str) -> Hypothesis:
    return next(h for h in HYPOTHESES if h.id == hid)
