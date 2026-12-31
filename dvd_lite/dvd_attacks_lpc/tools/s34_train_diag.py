#!/usr/bin/env python3
"""
§34 training diagnostics (EVAL_CRITERIA §34): run the trainer's own seed process (--seed-list s --skip-baselines)
with rate_policy.train_rate replaced by an instrumented copy of PR 4 8120aca0's train_rate.  The math is the same
line for line; the copy only records, per PPO iteration:
  - per attacker type (env.atype): episodes, breach, mean realised z of every action dimension
  - per type, over the decision samples: mean normalised advantage, split exactly into its reward part Ar and its
    cost part Ac (A = Ar + Ac, with A = (adv - mean) / std as the trainer uses it)
  - per type, the gradient of the PPO surrogate at ratio 1 (mean A * log pi) with respect to the mean-head bias of
    every continuous dimension (movers' z = rho / rho_max, then continuous statics), for Ar and Ac separately:
    the direction and size of the push that each part of the signal gives each dimension
  - the multipliers lambda (as hist)
The extra forward passes use no random numbers, so the trained network and hist are those of the plain trainer;
check it with --ref-hist (the stored hist of the same seed process): max |difference| must be < 1e-6.

usage: s34_train_diag.py CODE_DIR OUT_DIR [--ref-hist CSV] -- <the seed process's multi_mtd_ppo.py arguments>
"""
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

code, out = Path(sys.argv[1]), Path(sys.argv[2])
ref = Path(sys.argv[sys.argv.index("--ref-hist") + 1]) if "--ref-hist" in sys.argv[:sys.argv.index("--")] else None
argv = sys.argv[sys.argv.index("--") + 1:]
sys.path[:0] = [str(code / "mtd"), str(code)]
import torch  # noqa: E402
from torch import nn  # noqa: E402
import multi_mtd_ppo as mm  # noqa: E402
import rate_policy as rp  # noqa: E402

frac = argv[argv.index("--budgets") + 1]
seed = int(argv[argv.index("--seed-list") + 1])
DIAG = []


def train_rate_diag(env, budgets, iters=300, eps_per_iter=16, seed=0, lr=3e-4, eta=2.0, avg_last=50, use_price=0.0,
                    gamma=0.995, lam_gae=0.95, clip=0.2, ent=0.01, init=None, logprob="gaussian", init_std=None):
    RESOURCES, M, MECHS = rp.RESOURCES, rp.M, rp.MECHS
    torch.manual_seed(seed)
    K = len(RESOURCES)
    net = rp.RateNet(env.obs_dim, K, len(env.cat), len(env.mov) + len(env.cont))
    if init_std is not None:
        with torch.no_grad():
            net.log_std.fill_(float(np.log(init_std)))
    if init is not None:
        rp.init_at(net, env, *init)
    if logprob not in ("gaussian", "clipped"):
        raise SystemExit(f"unknown rate log-prob {logprob}")
    names = [MECHS[i] for i in env.mov] + [MECHS[i] for i in env.cont]
    opt = torch.optim.Adam(net.parameters(), lr=lr)
    lam, hist, lam_hist = np.zeros(K), [], []
    for it in range(iters):
        O, AS, Z, MS, LP = [], [], [], [], []
        R, C, D, TAU, br, use_ep, n_dec, n_mov, rho_ep = [], [], [], [], [], [], [], [], []
        TY, ep_ty = [], []                                                    # diag
        for _ in range(eps_per_iter):
            o, done, u_sum, n, rs = env.reset(), False, np.zeros(K), 0, np.zeros(M)
            ty = str(getattr(env, "atype", None))                             # diag
            while not done:
                if env.decision_due(o):
                    ms = torch.as_tensor(env._mk[env.cat])
                    with torch.no_grad():
                        ds, dc, _, _ = rp._dists(net, torch.as_tensor(o), ms)
                        a_s, z = ds.sample(), dc.sample()
                        if logprob == "clipped":
                            z = z.clamp(0.0, 1.0)
                        lp = float(ds.log_prob(a_s).sum() + rp._lp_z(dc, z, logprob).sum())
                    O.append(o); AS.append(a_s.numpy()); Z.append(z.numpy()); MS.append(ms.numpy()); LP.append(lp)
                    R.append(0.0); C.append(np.zeros(K)); D.append(False); TAU.append(0)
                    TY.append(ty)                                             # diag
                    act = rp._act(env, a_s.numpy(), z.numpy())
                else:
                    act = env.hold()
                o2, r, u, done, info = env.step(act)
                g = gamma ** TAU[-1]
                R[-1] += g * r
                C[-1] = C[-1] + g * u / env.horizon
                TAU[-1] += 1
                D[-1] = done
                u_sum += u; n += 1; rs += env.rho
                o = o2
            br.append(info["breach"]); use_ep.append(u_sum / n)
            n_dec.append(env.n_decisions); n_mov.append(env.n_moves); rho_ep.append(rs / n)
            ep_ty.append(ty)                                                  # diag
        O, AS, Z = torch.as_tensor(np.array(O)), torch.as_tensor(np.array(AS)), torch.as_tensor(np.array(Z))
        MS, LP = torch.as_tensor(np.array(MS)), torch.as_tensor(LP)
        R, C, D, TAU = np.array(R, dtype=np.float32), np.array(C, dtype=np.float32), np.array(D), np.array(TAU)
        with torch.no_grad():
            *_, V, VC = net(O)
        V = np.append(V.numpy(), 0)
        VC = np.vstack([VC.numpy(), np.zeros(K)])
        adv_r, ret_r = rp.gae_smdp(R, V, D, TAU, gamma, lam_gae)
        adv_c, ret_c = rp.gae_smdp(C, VC, D, TAU, gamma, lam_gae)
        use = np.mean(use_ep, 0)
        lam = np.maximum(0.0, lam + eta * (use - budgets))
        lam_hist.append(lam.copy())
        lam_eff = lam + use_price
        adv = (adv_r - (adv_c * lam_eff).sum(1)) / (1.0 + lam_eff.sum())
        # ---- diag: exact split of the normalised advantage, gradients at the pre-update parameters
        m_, s_ = float(adv.mean()), float(adv.std() + 1e-8)
        Ar = (adv_r / (1.0 + lam_eff.sum()) - m_) / s_
        Ac = (-(adv_c * lam_eff).sum(1) / (1.0 + lam_eff.sum())) / s_
        TYa, br_a, ep_a = np.array(TY), np.array(br), np.array(ep_ty)
        row = {"it": it, "eps": len(ep_a)}
        for t in sorted(set(ep_ty)):
            row[f"{t}_eps"] = int((ep_a == t).sum())
            row[f"{t}_breach"] = float(br_a[ep_a == t].mean())
            sel = np.where(TYa == t)[0]
            row[f"{t}_n_dec"] = int(len(sel))
            if not len(sel):
                continue
            row[f"{t}_A_r"], row[f"{t}_A_c"] = float(Ar[sel].mean()), float(Ac[sel].mean())
            zt = Z[sel].numpy()
            for j, nm in enumerate(names):
                row[f"{t}_z_{nm}"] = float(np.clip(zt[:, j], 0, 1).mean())
            st = torch.as_tensor(sel)
            for part, A_ in (("r", Ar), ("c", Ac)):
                _, dc_, _, _ = rp._dists(net, O[st], MS[st])
                lpz = rp._lp_z(dc_, Z[st], logprob).sum(-1)
                sur = (lpz * torch.as_tensor(A_[sel], dtype=torch.float32)).mean()
                gb = torch.autograd.grad(sur, net.mu.bias)[0].numpy()
                for j, nm in enumerate(names):
                    row[f"{t}_g{part}_{nm}"] = float(gb[j])
        row.update({f"lambda_{k}": float(x) for k, x in zip(RESOURCES, lam)})
        DIAG.append(row)
        # ---- end diag
        adv = torch.as_tensor((adv - adv.mean()) / (adv.std() + 1e-8), dtype=torch.float32)
        ret_r, ret_c = torch.as_tensor(ret_r), torch.as_tensor(ret_c)
        for _ in range(4):
            for idx in torch.randperm(len(O)).split(512):
                ds, dc, v, vc = rp._dists(net, O[idx], MS[idx])
                lp = ds.log_prob(AS[idx]).sum(-1) + rp._lp_z(dc, Z[idx], logprob).sum(-1)
                ratio = torch.exp(lp - LP[idx])
                l_pi = -torch.min(ratio * adv[idx], ratio.clamp(1 - clip, 1 + clip) * adv[idx]).mean()
                l_v = ((v - ret_r[idx]) ** 2).mean() + ((vc - ret_c[idx]) ** 2).mean()
                h_ = ds.entropy().sum(-1).mean() + 0.1 * dc.entropy().sum(-1).mean()
                opt.zero_grad()
                (l_pi + 0.5 * l_v - ent * h_).backward()
                nn.utils.clip_grad_norm_(net.parameters(), 0.5)
                opt.step()
        mr = np.mean(rho_ep, 0)
        hist.append({"it": it, "breach": float(np.mean(br)), "decisions_per_ep": float(np.mean(n_dec)),
                     "moves_per_ep": float(np.mean(n_mov)),
                     **{f"rho_{MECHS[i]}": float(mr[i]) for i in env.mov},
                     **{f"use_{k}": float(x) for k, x in zip(RESOURCES, use)},
                     **{f"lambda_{k}": float(x) for k, x in zip(RESOURCES, lam)}})
        if it % 25 == 0:
            pd.DataFrame(DIAG).to_csv(out / f"diag_f{frac}_s{seed}.csv", index=False)
    return net, hist, np.mean(lam_hist[-avg_last:], 0)


out.mkdir(parents=True, exist_ok=True)
rp.train_rate = train_rate_diag
argv[argv.index("--out") + 1] = str(out)
sys.argv = ["multi_mtd_ppo.py"] + argv
mm.main()
pd.DataFrame(DIAG).to_csv(out / f"diag_f{frac}_s{seed}.csv", index=False)
res = {"seed": seed, "iters": len(DIAG)}
if ref is not None:
    a, b = pd.read_csv(out / f"hist_f{frac}_s{seed}.csv"), pd.read_csv(ref)
    cols = [c for c in b.columns if c in a.columns]
    d = float(np.nanmax(np.abs(a[cols].to_numpy(float) - b[cols].to_numpy(float)))) if len(a) == len(b) else None
    res.update({"ref_hist": str(ref), "max_abs_diff": d, "same": d is not None and d < 1e-6})
(out / "diag_check.json").write_text(json.dumps(res, indent=1))
print(json.dumps(res))
