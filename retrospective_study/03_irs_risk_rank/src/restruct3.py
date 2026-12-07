# -*- coding: utf-8 -*-
"""Study 03 restructuring analyses (plan: 00_common/docs/local/SiBC_후향적연구_03_재구성분석계획_20261207.md).

R1  Update-only reclassification on same-input bridge pairs for the IRS, IRS+, MRS, LRS and PRS, before and after the
    cross-fitted crosswalk, in the 5 analysis bands and the 4 display categories of the app (ranks 1-20, 21-50, 51-80,
    81-100), with user-cluster bootstrap intervals conditional on the cross-fitted predictions.
R3  Plasmode sensitivity scenarios for the IRS and IRS+ (supp3.py setup): an engagement effect on both downward and
    upward movement, inflated misclassification, and misclassification concentrated near band boundaries.
R4  Engagement and downward, upward and net movement for the IRS, the IRS+ and the display score (IRS+ for users with
    an IRS+, otherwise the IRS) in the 5 analysis bands and the 4 display categories; bootstrap with the strata and seeds
    of posthoc_irsp.py (crosswalk and reference table rebuilt in every resample).

Run from retrospective_study/:  python3 03_irs_risk_rank/src/restruct3.py [--boot 1000] [--sims 300] [--rboot 2000] [--workers 10]
RESTRUCT_TEST=1 permutes the engagement labels for code checks only and writes *_test files. Writes restruct_03.pkl /
restruct_03.xlsx to 03_irs_risk_rank/01_Results/analysis/. Prints aggregates only.
"""
import os
for _v in ["OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS", "VECLIB_MAXIMUM_THREADS"]:
	os.environ.setdefault(_v, "1")
import argparse
import multiprocessing as mp
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path.cwd()
sys.path.insert(0, str(ROOT / "03_irs_risk_rank/src")); sys.path.insert(0, str(ROOT / "00_common/src"))
_argv = sys.argv; sys.argv = [sys.argv[0]]
import supp3 as SP  # noqa: E402  (imports posthoc_irsp and ana3; adds IRS+ and PRS; cross-fitted bridge pairs for IRS and IRS+)
sys.argv = _argv
PI, A3, X, S = SP.PI, SP.A3, SP.X, SP.S
TEST = os.environ.get("RESTRUCT_TEST") == "1"
TAG = "restruct_03_test" if TEST else "restruct_03"
SEED = 20261207
band20 = PI.band20
if TEST:
	A3.A = np.random.default_rng(SEED + 1).permutation(A3.A)
NU = len(A3.users)
LB = A3.LB
C = PI.C

LOW = np.array([1, 21, 51, 81], float); WID = np.array([20, 30, 30, 20], float)


def cat4(r):
	return np.digitize(np.asarray(r, float), [20.5, 50.5, 80.5]).astype(float) + np.where(np.isfinite(np.asarray(r, float)), 0, np.nan)


def bands_of(r, scheme):
	return band20(r) if scheme == "band5" else cat4(r)


TOP = {"band5": 4, "cat4": 3}


# ---------------------------------------------------------------- R1 update-only reclassification
V = dict(SP.V)
for sc in ["mrs", "lrs", "prs"]:
	V[sc] = SP.oof(sc)


def reclass_s(Vs, scheme, w_user=None):
	v = np.isfinite(Vs.truth.values) & np.isfinite(Vs.pred.values) & np.isfinite(Vs.raw.values)
	w = np.ones(len(Vs)) if w_user is None else Vs.user_id.map(w_user).fillna(0).values.astype(float)
	bt = bands_of(Vs.truth.values, scheme); out = {}
	for when, base in [("before", bands_of(Vs.raw.values, scheme)), ("after", bands_of(Vs.pred.values, scheme))]:
		el = v & (base > 0)
		out[(when, "down")] = 100 * np.sum(w * ((bt < base) & el)) / np.sum(w * el)
		out[(when, "up")] = 100 * np.sum(w * ((bt > base) & v)) / np.sum(w * v)  # plan: upward among all pairs
	return out


def r1(nboot):
	rows = []
	rng = np.random.default_rng(SEED + 10)
	for sc, Vs in V.items():
		v = np.isfinite(Vs.truth.values) & np.isfinite(Vs.pred.values) & np.isfinite(Vs.raw.values)
		users = np.array(sorted(Vs.user_id[v].unique()))
		draws = [dict(zip(*np.unique(rng.choice(users, len(users), replace=True), return_counts=True))) for _ in range(nboot)]
		for scheme in ["band5", "cat4"]:
			for sex in ["all", "F", "M"]:
				Vx = Vs if sex == "all" else Vs[Vs.sex.values == sex]
				vx = np.isfinite(Vx.truth.values) & np.isfinite(Vx.pred.values) & np.isfinite(Vx.raw.values)
				e0 = reclass_s(Vx, scheme)
				bs = [reclass_s(Vx, scheme, d) for d in draws] if sex == "all" else []
				for key, val in e0.items():
					when, kind = key
					base = bands_of((Vx.raw if when == "before" else Vx.pred).values, scheme)
					el = vx & (base > 0) if kind == "down" else vx
					lo, hi = (np.nanpercentile([b[key] for b in bs], [2.5, 97.5]) if bs else (np.nan, np.nan))
					rows.append(dict(score=sc, scheme=scheme, sex=sex, when=when, kind=kind, pct=val, lo=lo, hi=hi,
					                 pairs=int(el.sum()), users=int(Vx.user_id[el].nunique()), diseases=int(Vx.disease[el].nunique())))
	return pd.DataFrame(rows)


# ---------------------------------------------------------------- R3 plasmode sensitivity scenarios
def setup2(sc):
	st = dict(SP.PS_SETUP[sc])
	rc, rf = SP.OUT0[sc]; ok = st["ok"]; b = band20(rc); f = band20(rf)
	elu = ok & (b < 4)
	pu = {int(k): float(np.mean(f[elu & (b == k)] > k)) for k in range(0, 4)}
	st["pu"] = np.clip(np.array([pu.get(int(x), np.nan) if e else np.nan for x, e in zip(b, elu)]), 1e-4, 1 - 1e-4)
	st["elu"] = elu
	fwd = st["fwd"]; off = fwd - np.diag(np.diag(fwd))
	f15 = off * 1.5; np.fill_diagonal(f15, 0); f15[np.arange(5), np.arange(5)] = 1 - f15.sum(axis=1)
	st["fwd15"] = f15
	m = SP.P1 & ok
	pos = (rc - 1) % 20
	near_lo = m & (pos < 5) & (b > 0); near_hi = m & (pos >= 15) & (b < 4)
	off_rate = float(np.mean(1 - np.diag(fwd)[np.clip(b[m].astype(int), 0, 4)]))
	share = (near_lo.sum() + near_hi.sum()) / max(m.sum(), 1)
	st["qb"] = float(min(off_rate / share, 1.0)) if share > 0 else 0.0
	st["near_lo"], st["near_hi"] = near_lo, near_hi
	return st


PS2 = {sc: setup2(sc) for sc in ["irs", C]}


def calibrate_dir(st, delta, kind):
	"""Log-odds effect so that the crude difference of expected user-level proportions (kind) equals delta."""
	if delta == 0:
		return 0.0
	ui = LB.ui.values; el = st["el"] if kind == "down" else st["elu"]; p0 = st["pb"] if kind == "down" else st["pu"]
	lo, hi = -5.0, 5.0
	for _ in range(60):
		bt = (lo + hi) / 2
		p = S.expit(np.log(p0[el] / (1 - p0[el])) + bt * A3.A[ui[el]])
		n = np.bincount(ui[el], minlength=NU); k = np.bincount(ui[el], weights=p, minlength=NU)
		prop = np.where(n > 0, k / np.maximum(n, 1), np.nan); has = n > 0
		d = np.nanmean(prop[has & (A3.A == 1)]) - np.nanmean(prop[has & (A3.A == 0)])
		lo, hi = (bt, hi) if d < delta else (lo, bt)
	return (lo + hi) / 2


def misclassify(st, rc, rng, mode):
	m = SP.P1 & st["ok"]
	rc_o = rc.copy()
	if mode in ("base", "inflated"):
		fw = st["fwd"] if mode == "base" else st["fwd15"]
		bt = np.clip(st["b"][m].astype(int), 0, 4)
		u = rng.random(m.sum()); cum = np.cumsum(fw[bt], axis=1)
		bo = (u[:, None] > cum).sum(axis=1)
		rc_o[m] = SP.shift_rows(rc[m], bt, bo)
	else:  # boundary: adjacent band, mirrored across the nearest boundary, only within 5 ranks of a boundary
		for sel, sign in [(st["near_lo"], -1), (st["near_hi"], 1)]:
			hit = sel & (rng.random(len(rc)) < st["qb"])
			lb = 20 * band20(rc[hit]) + 1
			rc_o[hit] = np.where(sign < 0, 2 * lb - 1 - rc[hit], 2 * (lb + 19) + 1 - rc[hit])
	return rc_o


def plasmode2(args):
	seed, sc, scen, bd, bu = args
	st = PS2[sc]; rng = np.random.default_rng(seed)
	ui = LB.ui.values; rc = st["rc"]; ok = st["ok"]; b = st["b"]
	pd_ = np.zeros(len(rc)); pu_ = np.zeros(len(rc))
	pd_[st["el"]] = S.expit(np.log(st["pb"][st["el"]] / (1 - st["pb"][st["el"]])) + bd * A3.A[ui[st["el"]]])
	if scen == "bidirectional":
		pu_[st["elu"]] = S.expit(np.log(st["pu"][st["elu"]] / (1 - st["pu"][st["elu"]])) + bu * A3.A[ui[st["elu"]]])
		tot = pd_ + pu_; scale = np.where(tot > 0.95, 0.95 / np.maximum(tot, 1e-9), 1.0); pd_ *= scale; pu_ *= scale
	u = rng.random(len(rc))
	rf_t = np.where(ok, np.where(u < pd_, rc - 20, np.where(u < pd_ + pu_, rc + 20, rc)), np.nan)
	mode = {"bidirectional": "base", "inflated": "inflated", "boundary": "boundary"}[scen]
	rc_o = misclassify(st, rc, rng, mode)
	kinds = ["down", "up", "net"] if scen == "bidirectional" else ["down"]
	out = {}
	for kind in kinds:
		ro = PI.estimate({sc: (rc_o, rf_t)}, A3.CNT1.astype(float), sc, kind); rt = PI.estimate({sc: (rc, rf_t)}, A3.CNT1.astype(float), sc, kind)
		out[kind] = (ro["diff"] if ro.get("conv") else np.nan, rt["diff"] if rt.get("conv") else np.nan)
	return out


# ---------------------------------------------------------------- R4 engagement and movement by score and scheme
def user_outcome_s(kind, rc, rf, rows_mask, scheme):
	if scheme == "band5":
		return PI.user_outcome(kind, rc, rf, rows_mask)
	ok = rows_mask & np.isfinite(rc) & np.isfinite(rf)
	bc, bf = cat4(rc), cat4(rf)
	if kind == "down":
		elig = ok & (bc > 0); num = (bf < bc).astype(float)
	elif kind == "up":
		elig = ok & (bc < 3); num = (bf > bc).astype(float)
	else:
		elig = ok; num = (bf < bc).astype(float) - (bf > bc).astype(float)
	bci = np.clip(np.nan_to_num(bc, nan=0).astype(int), 0, 3)
	pos = (np.asarray(rc, float) - LOW[bci]) / WID[bci]
	ui = LB.ui.values
	n = np.bincount(ui[elig], minlength=NU).astype(float)
	k = np.bincount(ui[elig], weights=num[elig], minlength=NU)
	sb = np.bincount(ui[elig], weights=bc[elig], minlength=NU); sp = np.bincount(ui[elig], weights=pos[elig], minlength=NU)
	with np.errstate(invalid="ignore", divide="ignore"):
		return n, k, sb / n, sp / n


def estimate_s(out, cnt, score, kind, scheme):
	"""posthoc_irsp.estimate with the band scheme as an argument."""
	rc, rf = out[score]
	n, k, mb, mp_ = user_outcome_s(kind, rc, rf, np.ones(len(LB), bool), scheme)
	sub = (n > 0) & (cnt > 0)
	f = cnt[sub].astype(float); a = A3.A[sub]
	if f.sum() < 30 or f[a == 1].sum() < 10 or f[a == 0].sum() < 10 or len(np.unique(a)) < 2:
		return dict(diff=np.nan, m1=np.nan, m0=np.nan, n=int(f.sum()), conv=False)
	w, _, ps_ok = A3.ps_fit(cnt, sub, (1, 99), A3.A)
	cov = np.column_stack([A3.Dr.loc[sub, A3.PSV].values, mb[sub], mp_[sub]])
	y = k[sub] / n[sub]
	if kind == "net":
		y = (y + 1) / 2
	m1, m0, ok = A3.frac_standardize(y, cov, a, w, f)
	if kind == "net":
		m1, m0 = 2 * m1 - 1, 2 * m0 - 1
	return dict(diff=m1 - m0, m1=m1, m0=m0, n=int(f.sum()), n_hi=int(f[a == 1].sum()), conv=bool(ok and ps_ok))


_ui = LB.ui.values
HAS_P = np.zeros(NU, bool)
HAS_P[np.unique(_ui[np.isfinite(LB[C + "_r_b"].values) | np.isfinite(LB[C + "_r_f"].values)])] = True
USE_P = HAS_P[_ui]


def r4_estimates(cnt, cu):
	A3.SCORES = ["irs", C]
	out = A3.rebuild(cu)
	out["disp"] = (np.where(USE_P, out[C][0], out["irs"][0]), np.where(USE_P, out[C][1], out["irs"][1]))
	e = {}
	for sc in ["irs", C, "disp"]:
		for scheme in ["band5", "cat4"]:
			for kind in ["down", "up", "net"]:
				e[(sc, scheme, kind)] = estimate_s(out, cnt, sc, kind, scheme)
	return e


def r4_boot(seed):
	rng = np.random.default_rng(seed)
	cu = {}
	for st in A3.STRATA:  # same draw as posthoc_irsp.one_boot
		draw = rng.choice(st, len(st), replace=True)
		u, c = np.unique(draw, return_counts=True)
		cu.update(dict(zip(u, c)))
	cnt = np.array([cu.get(u, 0) for u in A3.users])
	try:
		return r4_estimates(cnt, cu)
	except Exception as ex:
		return {"error": repr(ex)}


def summarize(E0, BS):
	ok = [b for b in BS if "error" not in b]
	rows = []
	for key, v in E0.items():
		vals = np.array([b[key]["diff"] for b in ok if key in b and b[key].get("conv", False)], float)
		vals = vals[np.isfinite(vals)]
		show = len(vals) >= 900 and bool(v.get("conv", False)) and np.isfinite(v["diff"])
		se = vals.std(ddof=1) if show else np.nan
		lo, hi = (np.percentile(vals, 2.5), np.percentile(vals, 97.5)) if show else (np.nan, np.nan)
		rows.append(dict(score=key[0], scheme=key[1], kind=key[2], diff=100 * v["diff"], m1=100 * v.get("m1", np.nan), m0=100 * v.get("m0", np.nan),
		                 lo=100 * lo, hi=100 * hi, p=S.wald_p(v["diff"], se) if show else np.nan, n_valid=len(vals), conv_original=bool(v.get("conv", False)),
		                 n=v.get("n"), n_hi=v.get("n_hi")))
	return pd.DataFrame(rows)


if __name__ == "__main__":
	ap = argparse.ArgumentParser()
	for a_, d_ in [("--boot", 1000), ("--sims", 300), ("--rboot", 2000), ("--workers", 10)]:
		ap.add_argument(a_, type=int, default=d_)
	args = ap.parse_args()
	R1 = r1(args.rboot)
	print("R1 update-only reclassification (all, %):")
	print(R1[R1.sex == "all"][["score", "scheme", "when", "kind", "pct", "lo", "hi", "pairs", "users", "diseases"]].round(2).to_string(index=False))
	E0 = r4_estimates(A3.CNT1, None)
	ref = PI.estimate(SP.OUT0, A3.CNT1.astype(float), "irs", "down")["diff"]
	if not TEST and not np.isclose(E0[("irs", "band5", "down")]["diff"], A3.representative(SP.OUT0, A3.CNT1)["diff"]):
		raise SystemExit("IRS downward estimate does not reproduce the ana3 primary estimate")
	PIK = pd.read_pickle(A3.OUT / "posthoc_irsp.pkl")["point"]
	chk = {k: float(PIK[(sc, k)]["diff"] - E0[(sc, "band5", k)]["diff"]) for sc in ["irs", C] for k in ["down", "up", "net"]} if not TEST else {}
	print("check vs posthoc_irsp point estimates (difference):", {str(k): round(v, 10) for k, v in chk.items()})
	DISP = pd.crosstab(pd.Series(np.where(HAS_P, "IRS+", "IRS"), name="display"), pd.Series(np.where(A3.A == 1, "high", "low"), name="engagement"))
	print("display type by engagement group\n", DISP.to_string())
	BETA = {}
	for sc in ["irs", C]:
		BETA[(sc, "down", 0.05)] = SP.calibrate(SP.PS_SETUP[sc], 0.05)
		BETA[(sc, "up", 0.05)] = calibrate_dir(PS2[sc], 0.05, "up")
	jobs = []
	for sc in ["irs", C]:
		for scen, bd, bu in [("bidirectional", BETA[(sc, "down", 0.05)], BETA[(sc, "up", 0.05)]),
		                     ("inflated", 0.0, 0.0), ("inflated", BETA[(sc, "down", 0.05)], 0.0),
		                     ("boundary", 0.0, 0.0), ("boundary", BETA[(sc, "down", 0.05)], 0.0)]:
			for i in range(args.sims):
				jobs.append((SEED + 100000 + len(jobs), sc, scen, bd, bu))
	with mp.get_context("fork").Pool(args.workers) as pool:
		PL = pool.map(plasmode2, jobs, chunksize=4)
		BS = pool.map(r4_boot, [20261123 + i for i in range(args.boot)], chunksize=5)
	rows = []
	for (seed, sc, scen, bd, bu), res in zip(jobs, PL):
		for kind, (o, t) in res.items():
			rows.append(dict(score=sc, scenario=scen, effect="+5 down & up" if scen == "bidirectional" else ("none" if bd == 0 else "+5 down"), kind=kind, obs=o, oracle=t))
	PLD = pd.DataFrame(rows)
	PLS = (PLD.dropna().assign(err=lambda d: d.obs - d.oracle).groupby(["score", "scenario", "effect", "kind"])
	       .agg(mean_obs=("obs", "mean"), mean_oracle=("oracle", "mean"), bias=("err", "mean"), rmse=("err", lambda e: float(np.sqrt(np.mean(e ** 2)))), n=("err", "size")).reset_index())
	for c_ in ["mean_obs", "mean_oracle", "bias", "rmse"]:
		PLS[c_] = 100 * PLS[c_]
	SUM = summarize(E0, BS)
	print("plasmode sensitivity (percentage points)\n", PLS.round(2).to_string(index=False))
	print("R4 engagement and movement (percentage points)\n", SUM.round(2).to_string(index=False))
	print("bootstrap", len(BS), "errors", sum("error" in b for b in BS), "| boundary misclassification probability", {sc: round(PS2[sc]["qb"], 3) for sc in PS2})
	pd.to_pickle(dict(r1=R1, point=E0, boot=BS, summary=SUM, plasmode=PLD, plasmode_summary=PLS, beta=BETA, display=DISP, check=chk,
	                  qb={sc: PS2[sc]["qb"] for sc in PS2}, test=TEST), A3.OUT / f"{TAG}.pkl")
	with pd.ExcelWriter(A3.OUT / f"{TAG}.xlsx") as xw:
		R1.to_excel(xw, sheet_name="r1_reclass", index=False); SUM.to_excel(xw, sheet_name="r4_movement", index=False)
		PLS.to_excel(xw, sheet_name="r3_plasmode", index=False); DISP.to_excel(xw, sheet_name="display_type")
	print("wrote", TAG)
