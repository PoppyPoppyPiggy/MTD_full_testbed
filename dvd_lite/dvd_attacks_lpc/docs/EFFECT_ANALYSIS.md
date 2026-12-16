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

### Interim 1 of 5

(pending: repetition 1 ends about 16:15 KST, 2026-12-16)

## Implications for the PPO / static-policy conclusions

(written with the interim and final results)
