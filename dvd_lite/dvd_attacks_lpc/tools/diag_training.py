"""Measure training inefficiencies in mtd/rl_train_v10.py + mtd/rl_environment_v10.py.
    python3 tools/diag_training.py          (from dvd_attacks_lpc/; ~1 min on CPU)
See docs/TRAINING_EFFICIENCY_ANALYSIS.md for what each block (D1..D5) shows.
"""
import io, contextlib, time, random, sys
from pathlib import Path
import numpy as np, torch
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "mtd"))

import types  # tensorboard is not installed in this interpreter; the trainer only needs the class name at import
_tb = types.ModuleType("torch.utils.tensorboard"); _tb.SummaryWriter = object
sys.modules["torch.utils.tensorboard"] = _tb

with contextlib.redirect_stdout(io.StringIO()):
    import rl_environment_v10 as E
    import rl_train_v10 as T

print("seeker module:", E.AdvancedSeekerAgent.__module__, "| SEEKER_AGENT_AVAILABLE:", E.SEEKER_AGENT_AVAILABLE)

def run(env, policy, level=2, steps=150):
    env.seeker_level = level
    s, _ = env.reset()
    R, rs, pd = 0.0, [], []
    for t in range(steps):
        a = policy(s, t)
        s, r, term, trunc, info = env.step(a)
        R += r; rs.append(r); pd.append(info["Defense/Probability"])
        if term or trunc: break
    return R, rs, pd, info, t + 1

# ---------- D1: PPO ratio at the first update epoch (should be exactly 1.0)
torch.manual_seed(0)
cfg = T.TrainingConfig()
agent = T.PPOAgent(cfg)
st = torch.rand(512, E.STATE_DIM)
with torch.no_grad():
    a_sq, lp_old = agent.policy.get_action_and_logprob(st)          # what the trainer stores
    _, lp_new = agent.policy.get_action_and_logprob(st, a_sq)       # what update() recomputes
    ratio = torch.exp(lp_new - lp_old)
    kl = (lp_old - lp_new).mean().item()
    mean, std = agent.policy(st)
print(f"\n[D1] ratio at epoch0 (ideal 1.0): mean={ratio.mean():.3f} median={ratio.median():.3f} "
      f"frac outside clip[0.8,1.2]={((ratio<0.8)|(ratio>1.2)).float().mean():.2f}  approxKL={kl:.3f} (target_kl={cfg.target_kl})")
print(f"     action range after double tanh: |a|max={a_sq.abs().max():.3f}; policy mean in [{mean.min():.2f},{mean.max():.2f}] std={std.flatten()[0]:.3f}")

# ---------- D2: episode diversity across resets
env = E.MTDEnvironment(strategy=E.DefenseStrategy.RL_CTI, seed=42, max_steps=150)
const = lambda s, t: np.full(E.ACTION_DIM, 0.2, dtype=np.float32)
outs = [run(env, const) for _ in range(3)]
same = all(np.allclose(outs[0][1], o[1]) for o in outs[1:])
md = []
for _ in range(3):
    env.reset(); md.append(round(env.seeker.mission_duration, 2))
print(f"\n[D2] 3 resets, same actions -> identical reward trajectories: {same}; mission_duration per reset: {md}")
lv = []
for _ in range(5):
    env.reset(); lv.append(random.randint(0, 4))   # the trainer's _evaluate() draws levels this way
print(f"     levels drawn by _evaluate() right after reset (global random reseeded by seeker): {lv}")

# ---------- D3/D4: reward scale, p_def saturation, constant-intensity sweep
print("\n[D3/D4] constant action sweep, 20 episodes x level mix (fresh seeds per episode)")
print("   a_raw  meanR    meanLen  breach  meanCost  pdef@0.8cap  meanStepR")
rng = np.random.default_rng(1)
for a in [-1.0, -0.5, 0.0, 0.5, 1.0]:
    Rs, Ls, Bs, Cs, cap, sr = [], [], [], [], [], []
    for ep in range(20):
        env = E.MTDEnvironment(strategy=E.DefenseStrategy.RL_CTI, seed=int(rng.integers(1e6)), max_steps=150)
        R, rs, pd, info, L = run(env, lambda s, t: np.full(E.ACTION_DIM, a, dtype=np.float32), level=int(rng.integers(0, 5)))
        Rs.append(R); Ls.append(L); Bs.append(info["breach_occurred"]); Cs.append(info["Cost/Total"])
        cap.append(np.mean(np.isclose(pd, 0.8))); sr.extend(rs)
    print(f"   {a:+.1f}  {np.mean(Rs):8.0f} {np.mean(Ls):7.1f}  {np.mean(Bs):.2f}   {np.mean(Cs):7.2f}    {np.mean(cap):.2f}       {np.mean(sr):6.1f}")

# action-independent share of the per-step reward
env = E.MTDEnvironment(strategy=E.DefenseStrategy.RL_CTI, seed=7, max_steps=150)
env.seeker_level = 2; env.reset()
parts = {"base_survival": 0, "time_eff": 0, "scan_supp": 0, "cti": 0, "des": 0, "cost": 0, "n": 0}
for t in range(150):
    s, r, term, trunc, info = env.step(np.zeros(E.ACTION_DIM, dtype=np.float32))
    sk = env.seeker
    parts["base_survival"] += 10
    parts["time_eff"] += (1 - sk.total_time_elapsed / sk.mission_duration) * 10
    if hasattr(sk, "scanner"):
        parts["scan_supp"] += (1 - getattr(sk.scanner, "scanned_targets", 0) / E.ATTACK_SURFACE) * 12
    parts["des"] += 25 * info["MTD/DES"]; parts["cost"] += 4 * info["Cost/Step"]; parts["n"] += 1
    if term or trunc: break
n = parts.pop("n")
print("\n   mean per-step reward terms (a=0, L2):", {k: round(v / n, 2) for k, v in parts.items()}, f"| steps={n}")

# ---------- D5: throughput and samples per update
env = E.MTDEnvironment(strategy=E.DefenseStrategy.RL_CTI, seed=3, max_steps=150)
t0 = time.time(); n = 0
for ep in range(20):
    env.reset()
    for t in range(150):
        _, _, te, tr, _ = env.step(np.random.uniform(-1, 1, E.ACTION_DIM).astype(np.float32)); n += 1
        if te or tr: break
dt = time.time() - t0
print(f"\n[D5] env throughput: {n/dt:.0f} steps/s ({n} steps, mean ep len {n/20:.1f}); "
      f"trainer updates whenever buffer>=batch_size={cfg.batch_size} -> one update per episode (~{n/20:.0f} samples)")
