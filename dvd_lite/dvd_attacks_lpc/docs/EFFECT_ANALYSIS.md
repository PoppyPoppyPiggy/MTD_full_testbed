# Effect analysis of the 5-repetition MTD effect matrix

Tool: `tools/effect_analysis.py`. It reads result files only and sends nothing to the testbed.
Driver: `infra_wsl/effect_analysis_watch.sh` (nice 19). It re-runs the analysis after every finished repetition (interim) and once more when the matrix is final.
Output: `results/effect_analysis/effect_analysis.json`. Each stage also keeps a snapshot, `effect_analysis_interim_rK.json` or `effect_analysis_final.json`.
Figures: `fig_eff_*` in the figure gallery (600 dpi PNG + PDF) and screen-resolution copies in live.html.

## Data

| Input | Content |
|---|---|
| `results/mtd_effect_matrix_r5.json` | 12 mechanism specs (none, 9 mechanisms at intensity 1.0, rate_limit at 0.5 / 0.75) × 10 techniques × 5 repetitions. Cell order is shuffled per repetition (seed 2026). Environment failures are re-measured at the end. |
| `results/mtd_effect_matrix.json` | Earlier single-repetition matrix: the reference for the consistency check |
| `results/mtd_resource_costs.json` | Resource use per mechanism and level (flight; Wi-Fi mechanisms on the ground) |
| `data/mtd_closed_loop/*/meta.json` | Closed-loop runs. Repetition 0 comes from MTD pipeline 5; repetitions 1–4 come from the follow-up pipeline. They show which mechanisms were in force during each attack step. |
| `data/cti_flows40/*/meta.json` | Measured re-discovery time h (recon steps of the 40-flow collection) |

**Interim vs final.** While the matrix is being measured, only complete repetitions enter the analysis. Rows that the measurement will re-measure at its end are left out. These are rows with an environment failure, a vehicle that was not ready (no heartbeat), or a failed no-MTD reference, using the same predicate as `measure_mtd_effect.py`. Every interim figure states how many repetitions it contains.

## Methods

1. **Blocking probability per cell.**
   - Inputs: n valid repetitions and k achieved, per (mechanism spec, technique).
   - P(achieve) = k/n, with a Wilson 95 % interval. The blocking probability is B = 1 − P(achieve).
   - Stop probability: S = clip(1 − P(achieve | spec) / P(achieve | none), 0, 1). This is the input of the PPO environment (`multi_mtd_ppo.py load_effect`).
   - The interval of S comes from the Wilson bounds of P(achieve | spec) at the reference estimate. The reference's own interval is reported next to it.
   - If a technique never achieves its effect without MTD, S is undefined for that technique ("ref 0").
2. **Repeatability.**
   - Per cell: the outcome of each repetition, unanimous vs mixed, and the variance p(1 − p).
   - Across repetitions: Fleiss' κ, with repetitions as raters and cells as items.
   - Drift between repetitions: Cochran's Q, with cells as blocks.
   - Comparison with the single-repetition matrix: a cell flips when its old 0/1 outcome differs from the 5-repetition majority. A flip is "outside CI" when the old value lies outside the Wilson interval; this is reported only for n ≥ 3.
   - Each repetition's leave-one-out agreement with the majority of the others.
3. **Independent blocking (noisy-OR).**
   - The PPO environment assumes that mechanisms block a technique independently: P(achieve | set) = P(achieve | none) · Π_i (1 − S_i).
   - The matrix measures single mechanisms only, so this assumption is checked out of sample on the closed-loop runs.
   - For every attack step of a valid run, the mechanisms in force are the decision before the step started plus all decisions up to its end, each at its highest level. This uses the decision time t_capture_start + t_rel + 0.4 s.
   - A level that was not measured uses level 1.0, as the PPO environment does. Moving mechanisms use the scripted attacker's h = ∞.
   - Steps are grouped by (technique, active set). Observed and predicted counts are compared with the exact binomial test, Holm-adjusted over the combinations of two or more mechanisms.
   - Observed below predicted means synergy (more blocking than independent). Observed above predicted means interference (less blocking).
   - Overall statistics: O/E and z = (O − E) / sqrt(Σ p(1 − p)), separately for 0, 1 and ≥ 2 active mechanisms.
   - Limitation: in closed loop a step depends on the outcome of the previous steps (for example, endpoints that were discovered). Deviations measure whether the matrix transfers to the campaign as well as whether blocking is independent.
4. **Effect vs intensity.**
   - Measured: rate_limit at 0.5 / 0.75 / 1.0, plus 0 for off.
   - Model for moving mechanisms: S(l) = S(1) · (1 − exp(−h / T(l))), with T(l) = 220 − 200 l s and the measured median h. This is a model, not a measurement at each level.
   - ★ marks the knee (Kneedle: largest distance to the chord), following docs/FIGURE_RULES.md.
5. **Effect vs resource cost (Pareto).**
   - Effect: mean S over techniques, with a bootstrap 95 % interval over repetitions (2000 resamples; reference fixed).
   - Cost: extra use of each resource over the no-MTD reference in the same context, from medians of the resource measurement.
   - A spec is non-dominated if no other spec is both cheaper and more effective. The front is computed per resource.

## Results

Each stage updates this section. Numbers are from `results/effect_analysis/effect_analysis.json`.

### Interim 1 of 5 (repetition 1 complete 16:35 KST, 2026-12-16)

One outcome per cell, so every cell's Wilson interval is wide (one success: [0.21, 1.00]). Read as a reproduction check
of the earlier single-repetition matrix, not as estimates.

- Cells: 120 (11 specs × 10 techniques, plus rate_limit levels). S is defined in 110 cells (the no-MTD reference
  achieved). 37 cells S = 1, 73 cells S = 0, none in between yet.
- Single mechanisms at full strength, techniques stopped (of 10): ip_shuffle 9, mav_port_hop 8, mav_decoy 7;
  fc_stream_div 0; rate_limit 0 at every level (0.5, 0.75, 1.0).
- Against the earlier single-repetition matrix: 1 of 120 cells changed (wifi_chan_hop × waypoint_inject, blocked →
  achieved); with one outcome per cell it cannot lie outside a CI. κ and Cochran's Q need ≥ 2 repetitions.
- Pareto front (every resource: CC CPU, C2 bytes, legitimate unavailability, FC parameter writes): src_quarantine.
- Noisy-OR on the 28 closed-loop runs of repetition 0 (96 attack steps):
  - no mechanism active: 25 steps, observed 25, expected 25.0;
  - ≥ 2 mechanisms active: 71 steps, observed 20 achieved, expected 0.0;
  - 5 of 21 (technique, active set) combinations differ after Holm correction, all with 5–7 mechanisms active:
    recon_scan with 7 (13/14 achieved), recon_scan with 5 under PPO (4/4 and 1/3), battery_spoof with 7 (1/2),
    mission_extract with 7 (1/4). Every combination with 4 mechanisms was blocked as predicted.
  - These are not yet attributed to interaction between mechanisms: the closed loop and the controlled matrix differ
    in timing (mechanisms applied after a step began), setup and possibly path. See "Confounds of the noisy-OR test".

### Confounds of the noisy-OR test

Full step-by-step check: `docs/NOISY_OR_CONFOUNDS.md` (pcaps, `mtd_actions` timestamps, controller code).

| Cause | Achieved steps (of 20) |
|---|---|
| Timing: the blocking mechanism came into force after the attacker's first contact | 20 (18 pure, 1 in an off-gap of the threshold policy, 1 with the weak battery_spoof criterion) |
| Rule conflict between mechanisms | 0 (no ACCEPT in any chain; no packet past an active quarantine) |
| Path (Wi-Fi vs wired) | 0 (all steps on the wired bridge) |
| Re-discovery after a move | 0 |
| Definition / setup mismatch as the main cause | 0 (same success definition; the reactive setup is what produces the timing) |
| Unexplained (interaction) | 0 |

- The steps were decided 0.1–2.4 s after they began; src_quarantine (the only mechanism with S = 1 for recon_scan)
  came into force 2.7–6.7 s after. The analysis counted a mechanism as active for the whole step if it was applied at
  any decision before the step ended.
- Fix in `tools/effect_analysis.py`: a decision is in force once its application has finished (decision time +
  `mtd_step_ms`), and a step's active set is what is in force at `t_start` + 1 s. With this rule: ≥ 2 mechanisms in
  force at first contact, 39 steps, 0 achieved, 0.0 expected; no combination differs (Holm). The earlier rule is kept as
  `sensitivity_any_during` (62 steps, 20 achieved, 0.0 expected, 5 flagged).
- No controlled combination measurement is needed to explain the data.
- Harness findings that affect the coming closed-loop repetitions (not changed yet, decision pending):
  `mtd/closed_loop.py` takes no decision during the 20 s benign period, so even `static_all` is applied only after the
  attack starts; `mtd_internal/multi_mtd.py` applies mechanisms one after another in a fixed order with src_quarantine
  6th of 7, behind a decoy start that blocks for about 1.4 s.

## Implications for the PPO / static-policy conclusions

Interim (1 of 5; revised with the final results):
1. Single-mechanism effects reproduce: 1 of 120 cells changed against the earlier matrix.
2. src_quarantine is the only spec on the cost Pareto front; rate_limit stops nothing at any level.
3. Single-mechanism effects combine as independent blocking predicts once only the mechanisms in force at the
   attacker's first contact are counted. The apparent interference came from timing, so it is not an argument for or
   against PPO. What decides closed-loop outcomes is how fast a mechanism is in force relative to the attacker's first
   contact.
