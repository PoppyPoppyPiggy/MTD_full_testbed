# Superseded CTI code (kept for traceability of the first-round submission)

| file | replaced by | why |
|---|---|---|
| campaign_graph.py | tifs/taxonomy.py (STAGE) + tifs/scenarios.py | transition probabilities of the graph were assumed, not measured; the revision uses fixed scenarios |
| attacker_model.py | tifs/scenarios.py | probabilistic attacker replaced by fixed scenarios with a final objective |
| eval_reasoning.py | cti/train_eval_scenario.py | Bayesian belief over graph paths replaced by the CTI classifier's own inference |
| train_eval_flow.py, train_eval_cti.py | cti/train_eval_scenario.py | two-stage classifier with scenario / next-technique heads, GroupKFold by run |

Old pipelines (infra_wsl/cti_pipeline.sh, cti_pipeline2.sh) reference these paths; run them from this folder if needed.
