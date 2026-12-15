"""Fig. 6 (Phase 4: MTD Deploying) — edit the original PNG in place."""
import sys
sys.path.insert(0, sys.path[0])
from figedit import Fig, retext, FB, FR

src, out, outm = sys.argv[1:4]
F = Fig(src)
W = (255, 255, 255, 255)
bb = F.ink_bbox((140, 900, 1790, 985)); BODY = Fig.fit_size('Run MTD-based defense and measure performance', bb[2] - bb[0], FR)
bb = F.ink_bbox((90, 155, 1850, 235)); TITLE = Fig.fit_size('Step 1. Deploying Enhanced MTD Policy', bb[2] - bb[0], FB)

# 1 deployment = CTI agent + policy running the 1-s online loop
retext(F, (80, 150, 1852, 238), 'Step 1. Deploying CTI Agent and MTD Policy', TITLE, FB, bg=W)
retext(F, (128, 279, 1792, 380), 'Online Loop (1 s): Features → CTI Inference → PPO → Multi-MTD', BODY, bg=W)
F.mark((72, 143, 1860, 388), 1)

# 2 evaluation on the fixed DVD scenarios; feedback names its quantities
retext(F, (80, 518, 1852, 606), 'Step 2. Evaluating MTD and Making Feedback', TITLE, FB, bg=W)
retext(F, (135, 759, 1798, 861), 'Execute DVD attack scenarios (SC1–SC7, L0–L4)', BODY, bg=W)
retext(F, (131, 1007, 1805, 1110), 'Feedback for RL-MTD Training (BR, RMST, Measured Cost)', BODY, bg=W)
F.mark((72, 510, 1860, 1118), 2)

# 3 assessment uses the revised metrics
retext(F, (95, 1230, 1870, 1320), 'Step 3. Security Impact Assessment of MTD', TITLE, FB, bg=W)
retext(F, (143, 1345, 1798, 1447), 'Sensitivity analysis of model, budget and cost parameters', BODY, bg=W)
retext(F, (148, 1478, 1803, 1580), 'Breach rate (BR) and RMST per scenario and attacker level', BODY, bg=W)
retext(F, (148, 1610, 1803, 1712), 'Resource trade-off (C2 gap, CC CPU, link bandwidth, energy)', BODY, bg=W)
F.mark((88, 1222, 1878, 1720), 3)

F.save(out, outm)
print('ok', BODY, TITLE)
