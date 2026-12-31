# Changes - 40-flow scenario identification and measurement fixes (2026-12-16)

Branch `claude/project-thread-f69faa` (commits 277faf8, 0de623f, ad0ca08), worktree branch `cti-flow39-gpu`.

## Measurement bugs fixed (P0)
| Bug | Effect | Fix |
|---|---|---|
| Attack-tool timeout crashed the effect matrix (row 82) but the pipeline logged rc=0 | 4 MTD mechanisms missing from the PPO input | timeout caught; per-row `status` (ok / attack_timeout / tool_error / env_error) and `elapsed_s`; `tools/check_stage.py` + `set -euo pipefail` stop a pipeline on a failed step |
| `battery_spoof` always scored "not achieved" (its tool writes only `msgs`) | 5 effect rows wrong | one success definition in `tifs/attacks/success.py`; a log without the key its tool writes raises KeyError instead of a silent default; `--rescore` recomputes stored rows (old value kept in `achieved_recorded`) |
| `build_report_html` read a removed key | report step crashed | reads `time_to_identify_s.median` |
| No record of which code produced a result | results not reproducible | `tifs/provenance.py`: commit, dirty flag, config hash, seed, args in result JSON and every run's meta.json |
| Causal TCN normalised over the whole time axis | 100 % accuracy at step 1 (future leak) | per-step LayerNorm; `tests/test_causal.py` checks every sequence model |

Tests: `tests/test_p0.py` (13), `tests/test_causal.py` (3) - all pass.

## 40 attack flows
`tifs/flow_graph.py` restores the technique graph of the earlier version (39 paths, length 2-5) and adds SC7,
which the graph lacks: 40 flows, the 7 fixed scenarios among them. 20 prefixes are branch points.
The prefix bound (1 / number of flows consistent with the techniques seen so far) is the best accuracy that
the technique sequence alone allows.

Until now only the 7 fixed scenarios were measured (28 runs). `cti/collect_flows.py` measures all 40 flows,
3 repetitions each (flight, flight, ground), round-robin, failed runs moved aside and collected again.
It starts automatically after the current MTD pipeline (`infra_wsl/flows40_pipeline.sh`).

## Models compared (`cti/flow39_eval.py`)
- RF two-stage (the current model), XGBoost on the same features (GPU), MiniRocket
- GRU, causal TCN (InceptionTime / TCN family), causal Transformer - PyTorch on the GPU
- per window P(flow | windows so far); temperature scaling fitted on validation runs from the training side
- protocol `real`: test = measured runs, run-level GroupKFold(5); protocol `aug`: test = flows stitched from
  held-out single-attack runs (all 40 flows); augmentation only from training-side runs
- 5 seeds (RF 2), accuracy / macro-F1 / top-3 / NLL / ECE before and after T, per steps seen, vs the bound

## Files in this folder
`flow40_report.html` (open in a browser, no server), `fig_flow_tree.png`, `fig_flow_graph.png`,
`fig_acc_vs_bound_*.png`, `fig_confusion_*.png`, `fig_reliability_*.png`.
