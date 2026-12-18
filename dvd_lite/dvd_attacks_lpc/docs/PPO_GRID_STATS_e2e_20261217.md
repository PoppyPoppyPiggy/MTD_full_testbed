# PPO grid statistics (p = 0, cross-fitted, 5 folds pooled)

Breach = share of episodes in which every kill-chain step succeeded. CI: trajectory-cluster bootstrap (B = 10000). PPO arms = selected-median seed per fold; folds without a selected policy are left out (listed in the seed table).

## Arms per cell

Precision (§1.1): a cluster-CI half-width above 0.05 marks the arm 'below precision' (no ranking claim from the arm rates alone; comparisons rest on the paired differences below). §1.1 also asks >= 400 episodes from >= 20 trajectories per main cell; A3 cells (one scenario per policy) fall short of it.

| standing | budget | attacker | arm | breach | 95% CI (cluster) | episodes | trajectories | folds | precision |
|---|---|---|---|---|---|---|---|---|---|
| member | 0.25 | A1 | no MTD | 1.000 | [1.000, 1.000] | 440 | 22 | 2 | ok |
| member | 0.25 | A1 | best static | 0.268 | [0.143, 0.400] | 440 | 22 | 2 | below |
| member | 0.25 | A1 | threshold | 0.211 | [0.095, 0.341] | 440 | 22 | 2 | below |
| member | 0.25 | A1 | PPO (no CTI) | 0.200 | [0.000, 0.455] | 220 | 11 | 1 | below |
| member | 0.25 | A1 | CTI+PPO | 0.168 | [0.052, 0.302] | 440 | 22 | 2 | below |
| member | 0.25 | A2 | no MTD | 1.000 | [1.000, 1.000] | 440 | 22 | 2 | ok |
| member | 0.25 | A2 | best static | 0.761 | [0.586, 0.911] | 440 | 22 | 2 | below |
| member | 0.25 | A2 | threshold | 0.766 | [0.589, 0.916] | 440 | 22 | 2 | below |
| member | 0.25 | A2 | PPO (no CTI) | 0.586 | [0.314, 0.855] | 220 | 11 | 1 | below |
| member | 0.25 | A2 | CTI+PPO | 0.595 | [0.377, 0.777] | 440 | 22 | 2 | below |
| member | 0.25 | A3 | no MTD | 1.000 | [1.000, 1.000] | 40 | 2 | 2 | below |
| member | 0.25 | A3 | best static | 0.525 | [0.050, 1.000] | 40 | 2 | 2 | below |
| member | 0.25 | A3 | threshold | 1.000 | [1.000, 1.000] | 40 | 2 | 2 | below |
| member | 0.25 | A3 | PPO (no CTI) | 1.000 | [1.000, 1.000] | 20 | 1 | 1 | below |
| member | 0.25 | A3 | CTI+PPO | 0.550 | [0.100, 1.000] | 40 | 2 | 2 | below |
| member | 0.5 | A1 | no MTD | 1.000 | [1.000, 1.000] | 1160 | 58 | 5 | ok |
| member | 0.5 | A1 | best static | 0.134 | [0.075, 0.197] | 1160 | 58 | 5 | below |
| member | 0.5 | A1 | threshold | 0.017 | [0.000, 0.041] | 1160 | 58 | 5 | ok |
| member | 0.5 | A1 | PPO (no CTI) | 0.152 | [0.096, 0.214] | 1160 | 58 | 5 | below |
| member | 0.5 | A1 | CTI+PPO | 0.118 | [0.065, 0.179] | 1160 | 58 | 5 | below |
| member | 0.5 | A2 | no MTD | 1.000 | [1.000, 1.000] | 1160 | 58 | 5 | ok |
| member | 0.5 | A2 | best static | 0.713 | [0.594, 0.829] | 1160 | 58 | 5 | below |
| member | 0.5 | A2 | threshold | 1.000 | [1.000, 1.000] | 1160 | 58 | 5 | ok |
| member | 0.5 | A2 | PPO (no CTI) | 0.649 | [0.532, 0.764] | 1160 | 58 | 5 | below |
| member | 0.5 | A2 | CTI+PPO | 0.566 | [0.443, 0.686] | 1160 | 58 | 5 | below |
| member | 0.5 | A3 | no MTD | 1.000 | [1.000, 1.000] | 120 | 6 | 5 | below |
| member | 0.5 | A3 | best static | 0.525 | [0.192, 0.850] | 120 | 6 | 5 | below |
| member | 0.5 | A3 | threshold | 1.000 | [1.000, 1.000] | 120 | 6 | 5 | below |
| member | 0.5 | A3 | PPO (no CTI) | 0.958 | [0.908, 1.000] | 120 | 6 | 5 | below |
| member | 0.5 | A3 | CTI+PPO | 0.758 | [0.425, 1.000] | 120 | 6 | 5 | below |
| member | 0.75 | A1 | no MTD | 1.000 | [1.000, 1.000] | 1160 | 58 | 5 | ok |
| member | 0.75 | A1 | best static | 0.017 | [0.000, 0.041] | 1160 | 58 | 5 | ok |
| member | 0.75 | A1 | threshold | 0.017 | [0.000, 0.041] | 1160 | 58 | 5 | ok |
| member | 0.75 | A1 | PPO (no CTI) | 0.133 | [0.072, 0.199] | 1160 | 58 | 5 | below |
| member | 0.75 | A1 | CTI+PPO | 0.048 | [0.018, 0.084] | 1160 | 58 | 5 | ok |
| member | 0.75 | A2 | no MTD | 1.000 | [1.000, 1.000] | 1160 | 58 | 5 | ok |
| member | 0.75 | A2 | best static | 1.000 | [1.000, 1.000] | 1160 | 58 | 5 | ok |
| member | 0.75 | A2 | threshold | 1.000 | [1.000, 1.000] | 1160 | 58 | 5 | ok |
| member | 0.75 | A2 | PPO (no CTI) | 0.638 | [0.522, 0.753] | 1160 | 58 | 5 | below |
| member | 0.75 | A2 | CTI+PPO | 0.578 | [0.455, 0.699] | 1160 | 58 | 5 | below |
| member | 0.75 | A3 | no MTD | 1.000 | [1.000, 1.000] | 120 | 6 | 5 | below |
| member | 0.75 | A3 | best static | 1.000 | [1.000, 1.000] | 120 | 6 | 5 | below |
| member | 0.75 | A3 | threshold | 1.000 | [1.000, 1.000] | 120 | 6 | 5 | below |
| member | 0.75 | A3 | PPO (no CTI) | 0.767 | [0.475, 0.975] | 120 | 6 | 5 | below |
| member | 0.75 | A3 | CTI+PPO | 0.783 | [0.450, 1.000] | 120 | 6 | 5 | below |
| member | 1.0 | A1 | no MTD | 1.000 | [1.000, 1.000] | 1160 | 58 | 5 | ok |
| member | 1.0 | A1 | best static | 0.017 | [0.000, 0.041] | 1160 | 58 | 5 | ok |
| member | 1.0 | A1 | threshold | 0.017 | [0.000, 0.041] | 1160 | 58 | 5 | ok |
| member | 1.0 | A1 | PPO (no CTI) | 0.094 | [0.041, 0.158] | 1160 | 58 | 5 | below |
| member | 1.0 | A1 | CTI+PPO | 0.048 | [0.018, 0.084] | 1160 | 58 | 5 | ok |
| member | 1.0 | A2 | no MTD | 1.000 | [1.000, 1.000] | 1160 | 58 | 5 | ok |
| member | 1.0 | A2 | best static | 1.000 | [1.000, 1.000] | 1160 | 58 | 5 | ok |
| member | 1.0 | A2 | threshold | 1.000 | [1.000, 1.000] | 1160 | 58 | 5 | ok |
| member | 1.0 | A2 | PPO (no CTI) | 0.584 | [0.462, 0.702] | 1160 | 58 | 5 | below |
| member | 1.0 | A2 | CTI+PPO | 0.556 | [0.432, 0.679] | 1160 | 58 | 5 | below |
| member | 1.0 | A3 | no MTD | 1.000 | [1.000, 1.000] | 120 | 6 | 5 | below |
| member | 1.0 | A3 | best static | 1.000 | [1.000, 1.000] | 120 | 6 | 5 | below |
| member | 1.0 | A3 | threshold | 1.000 | [1.000, 1.000] | 120 | 6 | 5 | below |
| member | 1.0 | A3 | PPO (no CTI) | 0.642 | [0.317, 0.950] | 120 | 6 | 5 | below |
| member | 1.0 | A3 | CTI+PPO | 0.783 | [0.450, 1.000] | 120 | 6 | 5 | below |
| outsider | 0.25 | A1 | no MTD | 1.000 | [1.000, 1.000] | 700 | 35 | 3 | ok |
| outsider | 0.25 | A1 | best static | 0.000 | [0.000, 0.000] | 700 | 35 | 3 | ok |
| outsider | 0.25 | A1 | threshold | 0.000 | [0.000, 0.000] | 700 | 35 | 3 | ok |
| outsider | 0.25 | A1 | PPO (no CTI) | 0.020 | [0.007, 0.036] | 980 | 49 | 4 | ok |
| outsider | 0.25 | A1 | CTI+PPO | 0.023 | [0.006, 0.047] | 700 | 35 | 3 | ok |
| outsider | 0.25 | A2 | no MTD | 1.000 | [1.000, 1.000] | 700 | 35 | 3 | ok |
| outsider | 0.25 | A2 | best static | 0.053 | [0.013, 0.101] | 700 | 35 | 3 | ok |
| outsider | 0.25 | A2 | threshold | 0.053 | [0.013, 0.103] | 700 | 35 | 3 | ok |
| outsider | 0.25 | A2 | PPO (no CTI) | 0.148 | [0.090, 0.211] | 980 | 49 | 4 | below |
| outsider | 0.25 | A2 | CTI+PPO | 0.223 | [0.153, 0.297] | 700 | 35 | 3 | below |
| outsider | 0.25 | A3 | no MTD | 1.000 | [1.000, 1.000] | 60 | 3 | 3 | below |
| outsider | 0.25 | A3 | best static | 0.350 | [0.250, 0.450] | 80 | 4 | 3 | below |
| outsider | 0.25 | A3 | threshold | 0.350 | [0.250, 0.450] | 80 | 4 | 3 | below |
| outsider | 0.25 | A3 | PPO (no CTI) | 0.380 | [0.180, 0.600] | 100 | 5 | 4 | below |
| outsider | 0.25 | A3 | CTI+PPO | 0.467 | [0.200, 0.700] | 60 | 3 | 3 | below |
| outsider | 0.5 | A1 | no MTD | 1.000 | [1.000, 1.000] | 980 | 49 | 4 | ok |
| outsider | 0.5 | A1 | best static | 0.000 | [0.000, 0.000] | 980 | 49 | 4 | ok |
| outsider | 0.5 | A1 | threshold | 0.000 | [0.000, 0.000] | 980 | 49 | 4 | ok |
| outsider | 0.5 | A1 | PPO (no CTI) | 0.016 | [0.002, 0.041] | 920 | 46 | 4 | ok |
| outsider | 0.5 | A1 | CTI+PPO | 0.004 | [0.000, 0.011] | 980 | 49 | 4 | ok |
| outsider | 0.5 | A2 | no MTD | 1.000 | [1.000, 1.000] | 980 | 49 | 4 | ok |
| outsider | 0.5 | A2 | best static | 0.041 | [0.009, 0.078] | 980 | 49 | 4 | ok |
| outsider | 0.5 | A2 | threshold | 0.041 | [0.009, 0.078] | 980 | 49 | 4 | ok |
| outsider | 0.5 | A2 | PPO (no CTI) | 0.177 | [0.109, 0.248] | 920 | 46 | 4 | below |
| outsider | 0.5 | A2 | CTI+PPO | 0.076 | [0.033, 0.123] | 980 | 49 | 4 | ok |
| outsider | 0.5 | A3 | no MTD | 1.000 | [1.000, 1.000] | 100 | 5 | 4 | below |
| outsider | 0.5 | A3 | best static | 0.258 | [0.108, 0.408] | 120 | 6 | 4 | below |
| outsider | 0.5 | A3 | threshold | 0.258 | [0.108, 0.400] | 120 | 6 | 4 | below |
| outsider | 0.5 | A3 | PPO (no CTI) | 0.487 | [0.163, 0.675] | 80 | 4 | 4 | below |
| outsider | 0.5 | A3 | CTI+PPO | 0.217 | [0.042, 0.425] | 120 | 6 | 4 | below |
| outsider | 0.75 | A1 | no MTD | 1.000 | [1.000, 1.000] | 1160 | 58 | 5 | ok |
| outsider | 0.75 | A1 | best static | 0.000 | [0.000, 0.000] | 1160 | 58 | 5 | ok |
| outsider | 0.75 | A1 | threshold | 0.000 | [0.000, 0.000] | 1160 | 58 | 5 | ok |
| outsider | 0.75 | A1 | PPO (no CTI) | 0.008 | [0.000, 0.018] | 1160 | 58 | 5 | ok |
| outsider | 0.75 | A1 | CTI+PPO | 0.002 | [0.000, 0.005] | 1160 | 58 | 5 | ok |
| outsider | 0.75 | A2 | no MTD | 1.000 | [1.000, 1.000] | 1160 | 58 | 5 | ok |
| outsider | 0.75 | A2 | best static | 0.038 | [0.011, 0.071] | 1160 | 58 | 5 | ok |
| outsider | 0.75 | A2 | threshold | 0.038 | [0.011, 0.070] | 1160 | 58 | 5 | ok |
| outsider | 0.75 | A2 | PPO (no CTI) | 0.083 | [0.041, 0.133] | 1160 | 58 | 5 | ok |
| outsider | 0.75 | A2 | CTI+PPO | 0.080 | [0.041, 0.128] | 1160 | 58 | 5 | ok |
| outsider | 0.75 | A3 | no MTD | 1.000 | [1.000, 1.000] | 120 | 6 | 5 | below |
| outsider | 0.75 | A3 | best static | 0.250 | [0.114, 0.379] | 140 | 7 | 5 | below |
| outsider | 0.75 | A3 | threshold | 0.250 | [0.114, 0.371] | 140 | 7 | 5 | below |
| outsider | 0.75 | A3 | PPO (no CTI) | 0.164 | [0.021, 0.357] | 140 | 7 | 5 | below |
| outsider | 0.75 | A3 | CTI+PPO | 0.225 | [0.033, 0.458] | 120 | 6 | 5 | below |
| outsider | 1.0 | A1 | no MTD | 1.000 | [1.000, 1.000] | 1160 | 58 | 5 | ok |
| outsider | 1.0 | A1 | best static | 0.000 | [0.000, 0.000] | 1160 | 58 | 5 | ok |
| outsider | 1.0 | A1 | threshold | 0.000 | [0.000, 0.000] | 1160 | 58 | 5 | ok |
| outsider | 1.0 | A1 | PPO (no CTI) | 0.005 | [0.000, 0.014] | 1160 | 58 | 5 | ok |
| outsider | 1.0 | A1 | CTI+PPO | 0.005 | [0.000, 0.015] | 1160 | 58 | 5 | ok |
| outsider | 1.0 | A2 | no MTD | 1.000 | [1.000, 1.000] | 1160 | 58 | 5 | ok |
| outsider | 1.0 | A2 | best static | 0.038 | [0.011, 0.070] | 1160 | 58 | 5 | ok |
| outsider | 1.0 | A2 | threshold | 0.038 | [0.011, 0.071] | 1160 | 58 | 5 | ok |
| outsider | 1.0 | A2 | PPO (no CTI) | 0.149 | [0.091, 0.212] | 1160 | 58 | 5 | below |
| outsider | 1.0 | A2 | CTI+PPO | 0.057 | [0.016, 0.105] | 1160 | 58 | 5 | ok |
| outsider | 1.0 | A3 | no MTD | 1.000 | [1.000, 1.000] | 120 | 6 | 5 | below |
| outsider | 1.0 | A3 | best static | 0.250 | [0.114, 0.371] | 140 | 7 | 5 | below |
| outsider | 1.0 | A3 | threshold | 0.250 | [0.114, 0.379] | 140 | 7 | 5 | below |
| outsider | 1.0 | A3 | PPO (no CTI) | 0.108 | [0.008, 0.267] | 120 | 6 | 5 | below |
| outsider | 1.0 | A3 | CTI+PPO | 0.117 | [0.008, 0.258] | 120 | 6 | 5 | below |

## Comparisons (CTI+PPO minus reference; negative = CTI+PPO breached less)

| standing | budget | attacker | reference | diff | 95% CI (cluster) | test | p | p (Holm, main family) | discordant (CTI+PPO only / ref only) | trajectory Wilcoxon p | folds |
|---|---|---|---|---|---|---|---|---|---|---|---|
| member | 0.25 | A1 | best static | -0.100 | [-0.191, -0.027] | exact McNemar | 1.1e-13 | - | 0 / 44 | 0.031 | 2 |
| member | 0.25 | A1 | threshold | -0.043 | [-0.093, -0.009] | exact McNemar | 3.8e-06 | - | 0 / 19 | 0.12 | 2 |
| member | 0.25 | A2 | best static | -0.166 | [-0.325, -0.039] | exact McNemar | 4.0e-21 | - | 1 / 74 | 0.062 | 2 |
| member | 0.25 | A2 | threshold | -0.170 | [-0.330, -0.043] | exact McNemar | 1.0e-21 | - | 1 / 76 | 0.031 | 2 |
| member | 0.25 | A3 | best static | +0.025 | [-0.900, 0.950] | Fisher exact | 1 | - | - | - | 2 |
| member | 0.25 | A3 | threshold | -0.450 | [-0.900, 0.000] | Fisher exact | 6.4e-07 | - | - | - | 2 |
| member | 0.5 | A1 | best static | -0.016 | [-0.060, 0.023] | exact McNemar | 0.036 | 0.036 | 24 / 42 | 0.5 | 5 |
| member | 0.5 | A1 | threshold | +0.101 | [0.050, 0.155] | exact McNemar | 4.7e-31 | 3.8e-30 | 121 / 4 | 0.00079 | 5 |
| member | 0.5 | A1 | PPO (no CTI) | -0.034 | [-0.080, 0.009] | exact McNemar | 2.8e-05 | 8.3e-05 | 23 / 62 | 0.21 | 5 |
| member | 0.5 | A2 | best static | -0.147 | [-0.270, -0.028] | exact McNemar | 2.7e-23 | 1.9e-22 | 69 / 240 | 0.0082 | 5 |
| member | 0.5 | A2 | threshold | -0.434 | [-0.558, -0.317] | exact McNemar | 3.8e-152 | 3.4e-151 | 0 / 504 | 9.7e-07 | 5 |
| member | 0.5 | A2 | PPO (no CTI) | -0.084 | [-0.163, -0.009] | exact McNemar | 7.8e-16 | 4.7e-15 | 28 / 125 | 0.03 | 5 |
| member | 0.5 | A3 | best static | +0.233 | [-0.258, 0.708] | Fisher exact | 0.00026 | 0.00051 | - | - | 5 |
| member | 0.5 | A3 | threshold | -0.242 | [-0.575, 0.000] | Fisher exact | 5.4e-10 | 2.7e-09 | - | - | 5 |
| member | 0.5 | A3 | PPO (no CTI) | -0.200 | [-0.550, 0.050] | Fisher exact | 9.9e-06 | 4.0e-05 | - | - | 5 |
| member | 0.75 | A1 | best static | +0.031 | [0.006, 0.060] | exact McNemar | 5.6e-09 | - | 39 / 3 | 0.062 | 5 |
| member | 0.75 | A1 | threshold | +0.031 | [0.007, 0.060] | exact McNemar | 5.6e-09 | - | 39 / 3 | 0.062 | 5 |
| member | 0.75 | A1 | PPO (no CTI) | -0.084 | [-0.150, -0.025] | exact McNemar | 4.2e-18 | - | 20 / 118 | 0.011 | 5 |
| member | 0.75 | A2 | best static | -0.422 | [-0.546, -0.303] | exact McNemar | 6.3e-148 | - | 0 / 490 | 8.2e-07 | 5 |
| member | 0.75 | A2 | threshold | -0.422 | [-0.544, -0.304] | exact McNemar | 6.3e-148 | - | 0 / 490 | 8.2e-07 | 5 |
| member | 0.75 | A2 | PPO (no CTI) | -0.060 | [-0.139, 0.010] | exact McNemar | 3.8e-10 | - | 29 / 99 | 0.11 | 5 |
| member | 0.75 | A3 | best static | -0.217 | [-0.550, 0.000] | Fisher exact | 6.5e-09 | - | - | - | 5 |
| member | 0.75 | A3 | threshold | -0.217 | [-0.550, 0.000] | Fisher exact | 6.5e-09 | - | - | - | 5 |
| member | 0.75 | A3 | PPO (no CTI) | +0.017 | [-0.392, 0.400] | Fisher exact | 0.88 | - | - | - | 5 |
| member | 1.0 | A1 | best static | +0.031 | [0.007, 0.061] | exact McNemar | 5.6e-09 | - | 39 / 3 | 0.062 | 5 |
| member | 1.0 | A1 | threshold | +0.031 | [0.007, 0.061] | exact McNemar | 5.6e-09 | - | 39 / 3 | 0.062 | 5 |
| member | 1.0 | A1 | PPO (no CTI) | -0.046 | [-0.112, 0.015] | exact McNemar | 5.0e-06 | - | 40 / 93 | 0.15 | 5 |
| member | 1.0 | A2 | best static | -0.444 | [-0.567, -0.322] | exact McNemar | 1.9e-155 | - | 0 / 515 | 8.2e-07 | 5 |
| member | 1.0 | A2 | threshold | -0.444 | [-0.570, -0.324] | exact McNemar | 1.9e-155 | - | 0 / 515 | 8.2e-07 | 5 |
| member | 1.0 | A2 | PPO (no CTI) | -0.028 | [-0.102, 0.041] | exact McNemar | 0.0076 | - | 52 / 84 | 0.41 | 5 |
| member | 1.0 | A3 | best static | -0.217 | [-0.550, 0.000] | Fisher exact | 6.5e-09 | - | - | - | 5 |
| member | 1.0 | A3 | threshold | -0.217 | [-0.550, 0.000] | Fisher exact | 6.5e-09 | - | - | - | 5 |
| member | 1.0 | A3 | PPO (no CTI) | +0.142 | [-0.300, 0.575] | Fisher exact | 0.022 | - | - | - | 5 |
| outsider | 0.25 | A1 | best static | +0.023 | [0.006, 0.047] | exact McNemar | 3.1e-05 | - | 16 / 0 | 0.016 | 3 |
| outsider | 0.25 | A1 | threshold | +0.023 | [0.006, 0.047] | exact McNemar | 3.1e-05 | - | 16 / 0 | 0.016 | 3 |
| outsider | 0.25 | A1 | PPO (no CTI) | +0.015 | [-0.006, 0.035] | exact McNemar | 0.057 | - | 11 / 3 | 0.15 | 2 |
| outsider | 0.25 | A2 | best static | +0.170 | [0.091, 0.251] | exact McNemar | 1.2e-24 | - | 135 / 16 | 0.0004 | 3 |
| outsider | 0.25 | A2 | threshold | +0.170 | [0.090, 0.253] | exact McNemar | 1.2e-24 | - | 135 / 16 | 0.0004 | 3 |
| outsider | 0.25 | A2 | PPO (no CTI) | +0.113 | [0.052, 0.181] | exact McNemar | 1.1e-14 | - | 63 / 4 | 0.0035 | 2 |
| outsider | 0.25 | A3 | best static | +0.117 | [-0.150, 0.350] | Fisher exact | 0.17 | - | - | - | 3 |
| outsider | 0.25 | A3 | threshold | +0.117 | [-0.150, 0.358] | Fisher exact | 0.17 | - | - | - | 3 |
| outsider | 0.25 | A3 | PPO (no CTI) | -0.050 | [-0.500, 0.400] | Fisher exact | 0.82 | - | - | - | 2 |
| outsider | 0.5 | A1 | best static | +0.004 | [0.000, 0.011] | exact McNemar | 0.12 | - | 4 / 0 | 0.5 | 4 |
| outsider | 0.5 | A1 | threshold | +0.004 | [0.000, 0.011] | exact McNemar | 0.12 | - | 4 / 0 | 0.5 | 4 |
| outsider | 0.5 | A1 | PPO (no CTI) | -0.020 | [-0.051, -0.003] | exact McNemar | 6.1e-05 | - | 0 / 15 | 0.062 | 3 |
| outsider | 0.5 | A2 | best static | +0.035 | [-0.020, 0.094] | exact McNemar | 0.00059 | - | 64 / 30 | 0.15 | 4 |
| outsider | 0.5 | A2 | threshold | +0.035 | [-0.020, 0.092] | exact McNemar | 0.00059 | - | 64 / 30 | 0.15 | 4 |
| outsider | 0.5 | A2 | PPO (no CTI) | -0.185 | [-0.266, -0.109] | exact McNemar | 8.1e-37 | - | 4 / 141 | 0.00031 | 3 |
| outsider | 0.5 | A3 | best static | -0.042 | [-0.275, 0.217] | Fisher exact | 0.54 | - | - | - | 4 |
| outsider | 0.5 | A3 | threshold | -0.042 | [-0.275, 0.217] | Fisher exact | 0.54 | - | - | - | 4 |
| outsider | 0.5 | A3 | PPO (no CTI) | -0.488 | [-0.621, -0.288] | Fisher exact | 5.8e-09 | - | - | - | 3 |
| outsider | 0.75 | A1 | best static | +0.002 | [0.000, 0.005] | exact McNemar | 0.5 | - | 2 / 0 | 1 | 5 |
| outsider | 0.75 | A1 | threshold | +0.002 | [0.000, 0.005] | exact McNemar | 0.5 | - | 2 / 0 | 1 | 5 |
| outsider | 0.75 | A1 | PPO (no CTI) | -0.006 | [-0.016, 0.003] | exact McNemar | 0.065 | - | 2 / 9 | 0.38 | 5 |
| outsider | 0.75 | A2 | best static | +0.042 | [-0.001, 0.086] | exact McNemar | 4.8e-07 | - | 72 / 23 | 0.078 | 5 |
| outsider | 0.75 | A2 | threshold | +0.042 | [-0.001, 0.088] | exact McNemar | 4.8e-07 | - | 72 / 23 | 0.078 | 5 |
| outsider | 0.75 | A2 | PPO (no CTI) | -0.003 | [-0.063, 0.061] | exact McNemar | 0.87 | - | 79 / 82 | 0.89 | 5 |
| outsider | 0.75 | A3 | best static | -0.025 | [-0.260, 0.239] | Fisher exact | 0.66 | - | - | - | 5 |
| outsider | 0.75 | A3 | threshold | -0.025 | [-0.264, 0.240] | Fisher exact | 0.66 | - | - | - | 5 |
| outsider | 0.75 | A3 | PPO (no CTI) | +0.061 | [-0.204, 0.331] | Fisher exact | 0.27 | - | - | - | 5 |
| outsider | 1.0 | A1 | best static | +0.005 | [0.000, 0.015] | exact McNemar | 0.031 | - | 6 / 0 | 0.5 | 5 |
| outsider | 1.0 | A1 | threshold | +0.005 | [0.000, 0.015] | exact McNemar | 0.031 | - | 6 / 0 | 0.5 | 5 |
| outsider | 1.0 | A1 | PPO (no CTI) | +0.000 | [-0.009, 0.009] | exact McNemar | 1 | - | 4 / 4 | 1 | 5 |
| outsider | 1.0 | A2 | best static | +0.019 | [-0.029, 0.074] | exact McNemar | 0.02 | - | 52 / 30 | 0.31 | 5 |
| outsider | 1.0 | A2 | threshold | +0.019 | [-0.028, 0.073] | exact McNemar | 0.02 | - | 52 / 30 | 0.31 | 5 |
| outsider | 1.0 | A2 | PPO (no CTI) | -0.092 | [-0.135, -0.054] | exact McNemar | 1.2e-32 | - | 0 / 107 | 3.8e-05 | 5 |
| outsider | 1.0 | A3 | best static | -0.133 | [-0.311, 0.062] | Fisher exact | 0.0068 | - | - | - | 5 |
| outsider | 1.0 | A3 | threshold | -0.133 | [-0.308, 0.061] | Fisher exact | 0.0068 | - | - | - | 5 |
| outsider | 1.0 | A3 | PPO (no CTI) | +0.008 | [-0.192, 0.200] | Fisher exact | 1 | - | - | - | 5 |

## Seeds (held-out greedy breach against A1, all seeds of all folds)

| standing | arm | budget | seeds | median | IQR | feasible (held-out) | feasible (validation) | folds without selected policy |
|---|---|---|---|---|---|---|---|---|
| member | CTI+PPO | 0.25 | 50 | 0.144 | [0.093, 0.202] | 0.16 | 0.08 | f0, f1, f2 |
| member | CTI+PPO | 0.5 | 50 | 0.084 | [0.034, 0.163] | 0.20 | 0.24 | - |
| member | CTI+PPO | 0.75 | 15 | 0.054 | [0.012, 0.098] | 0.73 | 0.80 | - |
| member | CTI+PPO | 1.0 | 15 | 0.054 | [0.012, 0.098] | 1.00 | 1.00 | - |
| member | PPO (no CTI) | 0.25 | 50 | 0.301 | [0.188, 0.400] | 0.06 | 0.02 | f0, f1, f3, f4 |
| member | PPO (no CTI) | 0.5 | 50 | 0.165 | [0.092, 0.206] | 0.36 | 0.36 | - |
| member | PPO (no CTI) | 0.75 | 15 | 0.114 | [0.020, 0.184] | 0.67 | 0.67 | - |
| member | PPO (no CTI) | 1.0 | 15 | 0.114 | [0.020, 0.184] | 1.00 | 1.00 | - |
| outsider | CTI+PPO | 0.25 | 50 | 0.004 | [0.000, 0.023] | 0.18 | 0.12 | f1, f2 |
| outsider | CTI+PPO | 0.5 | 50 | 0.000 | [0.000, 0.011] | 0.12 | 0.10 | f4 |
| outsider | CTI+PPO | 0.75 | 15 | 0.000 | [0.000, 0.000] | 0.80 | 0.80 | - |
| outsider | CTI+PPO | 1.0 | 15 | 0.000 | [0.000, 0.000] | 1.00 | 1.00 | - |
| outsider | PPO (no CTI) | 0.25 | 50 | 0.016 | [0.000, 0.032] | 0.26 | 0.26 | f4 |
| outsider | PPO (no CTI) | 0.5 | 50 | 0.000 | [0.000, 0.011] | 0.28 | 0.26 | f1 |
| outsider | PPO (no CTI) | 0.75 | 15 | 0.000 | [0.000, 0.012] | 0.60 | 0.67 | - |
| outsider | PPO (no CTI) | 1.0 | 15 | 0.000 | [0.000, 0.008] | 1.00 | 1.00 | - |

Main family for Holm: member, budget 0.5, A1/A2/A3 x {static, threshold, PPO without CTI} (9 tests). Holm was added after the registration (more conservative); other cells are secondary and unadjusted. A3 compares each policy against its own best-response scenario, so it is unpaired.
