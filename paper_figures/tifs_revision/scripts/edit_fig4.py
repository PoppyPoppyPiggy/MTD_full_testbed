"""Fig. 4 (Phase 3: RL-MTD Training) — edit the original PNG in place."""
import sys
sys.path.insert(0, sys.path[0])
from figedit import Fig, retext, FB, FR

src, out, outm = sys.argv[1:4]
F = Fig(src)
W = (255, 255, 255, 255)
bb = F.ink_bbox((1180, 740, 1980, 810)); BODY = Fig.fit_size('Target Asset', bb[2] - bb[0], FR)
bb = F.ink_bbox((240, 1757, 2020, 1862)); TITLE = Fig.fit_size('Step 4. Execute Attacks', bb[2] - bb[0], FB)
bb = F.ink_bbox((680, 2156, 1120, 2212)); SMALL = Fig.fit_size('Reward (Rt)', bb[2] - bb[0], FR)
IN = 10

# 1 observation = ops metrics + calibrated CTI output
retext(F, (278, 324, 1096, 416), 'CTI Prob. π_t, Confidence u_t', BODY, inset=IN, bg=W)
retext(F, (1168, 331, 1991, 416), 'Ops (QoS, Link, Battery)', BODY, inset=IN, bg=W)
F.mark((270, 316, 2000, 424), 1)

# 2 environment components
retext(F, (278, 653, 1991, 723), 'Observation Builder o_t', BODY, inset=4)
retext(F, (278, 725, 1096, 818), 'Calibrated CTI Output', BODY, inset=IN, bg=W)
retext(F, (278, 867, 1096, 971), 'Multi-MTD Mechanisms (9)', BODY, inset=IN, bg=W)
retext(F, (1168, 867, 1987, 971), 'DVD Scenarios (L0–L4)', BODY, inset=IN, bg=W)
retext(F, (278, 983, 1987, 1087), 'Measured MTD Effect and Resource Cost', BODY, inset=IN, bg=W)
F.mark((270, 645, 2000, 1095), 2)

# 3 network init
retext(F, (289, 1287, 1987, 1368), 'Initial Observation (o_0)', BODY, inset=IN, bg=W)
F.mark((280, 1280, 1995, 1376), 3)

# 4 attack execution follows the fixed DVD scenarios
retext(F, (228, 1749, 2032, 1871), 'Step 4. Execute DVD Attack Scenarios', TITLE, FB, inset=IN, bg=W)
retext(F, (266, 1890, 1991, 1975), 'Select Attacker Level (L0–L4) and Scenario (SC1–SC7)', BODY, inset=IN, bg=W)
retext(F, (266, 2001, 1991, 2088), 'Run Next Stage over Wi-Fi / MAVLink / Web', BODY, inset=IN, bg=W)
F.mark((220, 1742, 2040, 2096), 4)

# 5 interaction labels: reward + cost, observation, action vector
retext(F, (657, 2146, 1136, 2218), 'Reward r_t, Cost c_t', SMALL, inset=6, bg=W)
retext(F, (1227, 2146, 1703, 2218), 'Observation (o_t)', SMALL, inset=6, bg=W)
retext(F, (925, 2504, 1402, 2576), 'MTD Action Vector (a_t)', SMALL - 6, inset=6, bg=W)
retext(F, (1640, 2300, 2060, 2420), '', SMALL, inset=0, bg=W)
F.text((1848, 2330), 'Actor-Critic', SMALL + 6, FB, anchor='mm')
F.text((1848, 2392), 'PPO-Lagrangian', SMALL + 2, FB, anchor='mm')
F.mark((650, 2138, 2070, 2584), 5)

# 6 policy update learns the constraint multipliers instead of hand-tuned weights
retext(F, (278, 2849, 1987, 2934), 'Update Lagrange Multipliers (λ_k) for Resource Budgets', BODY, inset=IN, bg=W)
F.mark((270, 2842, 1995, 2942), 6)

# 7 outputs
retext(F, (278, 3163, 1987, 3250), 'Compute BR, RMST, Measured Resource Cost', BODY, inset=IN, bg=W)
F.mark((270, 3156, 1995, 3258), 7)

# 8 legend typo
retext(F, (828, 3622, 1132, 3690), 'Initialize Process', 38, inset=0, bg=W)
F.mark((820, 3615, 1140, 3697), 8)

F.save(out, outm)
print('ok', BODY, TITLE, SMALL)
