"""Fig. 3 (Phase 2: CTI Agent Training) — edit the original PNG in place."""
import sys
sys.path.insert(0, sys.path[0])
from figedit import Fig, retext, FB, FR

src, out, outm = sys.argv[1:4]
F = Fig(src)
W = (255, 255, 255, 255)
bb = F.ink_bbox((140, 1350, 1785, 1440))
BODY = Fig.fit_size('Model Ensemble', bb[2] - bb[0], FR)
bb = F.ink_bbox((90, 160, 1850, 235))
TITLE = Fig.fit_size('Step 1. Aggregating CTI Logs', bb[2] - bb[0], FB)

# 1 labels come from the attacker log and the flight controller's real state
retext(F, (1018, 273, 1800, 428), '', BODY, bg=W)
F.text((1409, 318), 'Timestamped Stage Labels', BODY - 4, FR, anchor='mm', maxw=740)
F.text((1409, 388), '(Attacker Log, FC State)', BODY - 4, FR, anchor='mm', maxw=740)
F.mark((1010, 266, 1808, 436), 1)

# 2 preprocessing: windows, run-level split, augmentation on training folds only
retext(F, (135, 641, 1800, 745), 'Build 1-s Window Features with Ground-truth Labels', BODY, bg=W)
retext(F, (135, 764, 1800, 867), 'Run-level Train/Test Split (GroupKFold)', BODY, bg=W)
retext(F, (135, 890, 1800, 995), 'Augment Training Folds Only', BODY, bg=W)
F.mark((128, 634, 1808, 1002), 2)

# 3 classifier: two stages + calibration; output is probability + confidence
retext(F, (82, 1097, 1852, 1185), 'Step 3. Training & Calibrating CTI Classifier', TITLE, FB, bg=W)
retext(F, (133, 1210, 1790, 1313), 'Stage 1: Attack-technique Classifier (RF, XGBoost, LightGBM)', BODY, bg=W)
retext(F, (133, 1343, 1790, 1447), 'Stage 2: Scenario and Next-stage Classifier', BODY, bg=W)
retext(F, (133, 1476, 1790, 1580), 'Calibration (Temperature Scaling), macro-F1, ECE', BODY, bg=W)
F.mark((76, 1090, 1860, 1588), 3)

# 4 decision rule: the unmet "F1 >= 0.7" rule is replaced by held-out selection
retext(F, (740, 1688, 1200, 1748), 'Best on Held-out Runs?', 52, FB, inset=0, pad=2, maxw=640)
F.text((1700, 1690), 'No', 44, FB, anchor='mm')
F.mark((290, 1648, 1750, 1785), 4)

F.save(out, outm)
print('ok', BODY, TITLE)
