# The attack and defence as a game

Code: `tifs/game.py` (solver), `tifs/attacker/seeker.py` and `tifs/attacker/best_response.py` (attacker), `tools/stage_report.py:game_table` (payoffs from logs). Tests: `tests/test_game.py`, `tests/test_best_response.py`, `tests/test_seeker.py`.

## Players and order of play

| | Defender (leader) | Attacker (follower) |
|---|---|---|
| Who | the MTD controller on the companion computer | a device on the drone's network, on the allow-list (insider) |
| Type | one, known to the attacker | its goal k: one of the DVD scenarios, with probability p_k. The defender knows p, not k |
| Decision before the flight | a policy d, or a mix x over policies. The attacker can watch earlier flights and learn x | the behaviour a: seeker level L0 to L4, chosen as the best answer to x |
| Decisions during the flight | when each mechanism moves (Poisson with rate rho_m(t)) and how strongly it acts (u_m in [0, 1]); a fixed policy keeps them constant, PPO changes them every second | which endpoint to try, whether to look before trying, which scan comes first, when to go back to discovery |
| Sees | traffic in one-second windows (the CTI input). Not the attacker's goal or progress | answers of its own tools. Not the move times, not which endpoint is a decoy |

This is a Bayesian Stackelberg game: the defender commits first, and the types are the attacker's goals. Commitment fits MTD because the defence is configured before the flight and repeated in every flight (the use of leader-follower games for MTD timing: Li and Zheng, MILCOM 2019; for uncertain attacker types: Sengupta and Kambhampati, arXiv 2007.10457).

## Payoff

Every run gives the attacker the same time T. The depth D(t) is the deepest step of its path whose effect was real by time t, divided by the path length. A step on a decoy does not count.

    P = (1/T) * integral of D(t) dt,   0 <= P < 1        attacker's payoff
    1 - P                                                 defender's payoff

P is 0 when nothing worked, and it grows when a stage is reached or is reached earlier, so it separates "stopped at reconnaissance" from "reached manipulation late". R (service kept during the attack) is reported beside it and is not part of the payoff: P describes the attacker, R the drone.

Resources are limits and not prices: a mix must keep sum_d x_d c_dr <= B_r for every resource r (companion CPU, control-link bytes, lost availability; `docs/s40_phys_budget.json`).

## Solution

The payoffs are opposite, so the best commitment is the minimax mix, one linear program:

    minimise    sum_k p_k v_k
    subject to  v_k >= sum_d x_d P[k][d][a]     for every type k and behaviour a
                sum_d x_d c_dr <= B_r           for every resource r
                x >= 0, sum_d x_d = 1

**Proposition.** The optimal value V(x) = sum_k p_k max_a sum_d x_d P[k][d][a] is convex and piecewise linear in x, the feasible set is a polytope, so when it is not empty an optimal mix exists. Proof: each inner sum is linear in x, a maximum of linear functions is convex, a non-negative weighted sum keeps convexity, and a continuous function has a minimum on a compact set. The program has K·A + R inequality constraints (A behaviours, R resources) and is solved in polynomial time.

**Exploitability** of a policy d: eps(d) = sum_k p_k max_a P[k][d][a] - V*. It says how much an attacker who knows the policy gains over the best commitment. For a policy inside the limits eps(d) >= 0. A fixed policy with eps near 0 leaves nothing for a learned policy to gain among the policies in the table.

What the solution does not say: it is optimal only among the policies and behaviours that were measured. A new attacker behaviour can only raise the true value. PPO is one more row d of the table.

## The attacker's best answer during a run

The seeker cannot know rho, so L4 estimates it from its own run: r = moves noticed / time watched. It counts at most one move between two looks, so r is a lower bound when moves are fast.

1. *Look before use.* An endpoint that worked t seconds ago is stale with probability 1 - exp(-r t). Looking costs c_look, a failed attempt c_fail. Look when (1 - exp(-r t)) c_fail > c_look.
2. *Order of scans.* With success probability q and cost c for each scan, the expected time is least when they are ordered by q / c, largest first. (Swapping two neighbours changes the expected time by c_1 q_2 - c_2 q_1.)

All other behaviour is a rule, listed level by level in `docs/MTD_SURFACE.md`. L4 is therefore a best answer in these two choices and not over all possible attacks.

## From logs to payoffs

`mtd/stage_run.py` writes one run; `tools/stage_report.py` averages P per (goal, defence, level), applies the measured CPU and link use as limits, solves the game and gives an interval from a bootstrap over blocks. It refuses a table with a missing cell or with only one attacker level, because then there is no choice to answer.
