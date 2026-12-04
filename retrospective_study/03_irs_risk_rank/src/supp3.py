# -*- coding: utf-8 -*-
"""Study 03 post hoc supplementary analyses (plan: 00_common/docs/local/SiBC_후향적연구_01-03_보완분석계획_20261204.md).

C2  Version-update misclassification: 5x5 band tables (truth band x crosswalk band) from the cross-validated same-input
    bridge pairs (IRS and IRS+); probabilistic bias analysis of the primary estimate (truth band drawn given the observed
    crosswalk band for converted baselines; Dirichlet draws of the table; with and without user resampling; crosswalk of
    the original data kept fixed); plasmode simulation with known effects (0 and +5 percentage points).
C3a PRS band movement on the comparison scale (same crosswalk and reference table), described by model version and
    engagement group, and the primary estimator applied to PRS movement.
C3b Selection check: baseline candidates rebuilt with the 03 rules (x7b.py); qualifying follow-up by engagement group;
    selection weights (inverse fitted probability of a qualifying follow-up) multiplied into the primary weights.

Run from retrospective_study/:  python3 03_irs_risk_rank/src/supp3.py [--boot 1000] [--draws 2000] [--sims 500] [--cov 200] [--workers 10]
SUPP_TEST=1 runs on altered data for code checks only (engagement labels permuted) and writes *_test files.
Writes supp_03.pkl / supp_03.xlsx to 03_irs_risk_rank/01_Results/analysis/. Prints aggregates only.
"""
import os
for _v in ["OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS", "VECLIB_MAXIMUM_THREADS"]:
	os.environ.setdefault(_v, "1")  # single-threaded BLAS: forked bootstrap workers deadlock otherwise
import argparse
import json
import multiprocessing as mp
import os
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path.cwd()
sys.path.insert(0, str(ROOT / "03_irs_risk_rank/src")); sys.path.insert(0, str(ROOT / "00_common/src"))
_argv = sys.argv; sys.argv = [sys.argv[0]]
import posthoc_irsp as PI  # noqa: E402  (imports ana3; adds the IRS+ score to the ana3 structures)
sys.argv = _argv
from common_cohort import load_common_cohort  # noqa: E402
A3, X, S = PI.A3, PI.X, PI.S
TEST = os.environ.get("SUPP_TEST") == "1"
TAG = "supp_03_test" if TEST else "supp_03"
SEED = 20261204
FZ = A3.FZ
band20 = PI.band20
if TEST:
	A3.A = np.random.default_rng(SEED + 11).permutation(A3.A)
NU = len(A3.users)
P1 = A3.P1

# ---------------------------------------------------------------- PRS added to the ana3 structures (as posthoc_irsp does for IRS+)
R, BB, LB = A3.R, A3.BB, A3.LB
T = R[(R.t >= X.TS) & (R.t < X.B1)]
for (d, s), g in T.groupby(["disease", "sex"]):
	k = g.prs_pn.notna() & g.prs_rn.notna()
	A3.REFG[(d, s, "prs")] = (g.loc[k, "prs_pn"].values, g.loc[k, "prs_rn"].values, g.loc[k, "user_id"].values)
for d in A3.DIS:
	xo, xn, ro, m = X.bridge_values(R, BB, d, "prs")
	m = m & BB.mode_o.isin(A3.GENO).values
	for s in X.SEXES:
		A3.BRG[(d, "prs", s)] = (xo, xn, np.where(m & (BB.sex_o.values == s))[0])
for c in ["prs_p_b", "prs_r_b", "prs_p_f", "prs_r_f"]:
	LB[c] = A3.L2[c].values
A3.SCORES = ["irs", PI.C, "prs"]
OUT0 = A3.rebuild(None)
for sc, col_b, col_f in [("irs", "irs_r_c", "irs_r_fs"), ("prs", "prs_r_c", "prs_r_fs")]:
	if not (np.allclose(np.nan_to_num(OUT0[sc][0], nan=-1), np.nan_to_num(A3.L2[col_b].values, nan=-1))
	        and np.allclose(np.nan_to_num(OUT0[sc][1], nan=-1), np.nan_to_num(A3.L2[col_f].values, nan=-1))):
		raise SystemExit(f"{sc} rebuild does not reproduce L2")
REFALL = X.build_ref(R); REFALL.update(PI.REF)


def oof(score):
	"""Cross-validated crosswalk ranks for bridge pairs (posthoc_irsp.oof_pairs generalised to any score)."""
	rows = []
	for d in A3.DIS:
		xo, xn, ro, m = X.bridge_values(R, BB, d, score)
		m = m & BB.mode_o.isin(A3.GENO).values
		idx = np.where(m)[0]
		if len(idx) < 30:
			continue
		fo = A3.FOLD[idx]; sx = BB.sex_o.values[idx]
		pred = np.full(len(idx), np.nan); truth = np.full(len(idx), np.nan)
		for k in range(5):
			for s in X.SEXES:
				trs = np.where((fo != k) & (sx == s))[0]; tes = np.where((fo == k) & (sx == s))[0]
				if not len(tes):
					continue
				pred[tes] = X.to_rank(REFALL, X.CW(xo[idx[trs]], xn[idx[trs]], X.SCALE[score])(xo[idx[tes]]), d, s, score)
				truth[tes] = X.to_rank(REFALL, xn[idx[tes]], d, s, score)
		rows.append(pd.DataFrame(dict(disease=d, sex=sx, user_id=BB.user_id.values[idx], raw=ro[idx], pred=pred, truth=truth)))
	return pd.concat(rows, ignore_index=True)


def table(V):
	v = V[np.isfinite(V.truth) & np.isfinite(V.pred)]
	N = np.zeros((5, 5))
	np.add.at(N, (np.clip(band20(v.truth).astype(int), 0, 4), np.clip(band20(v.pred).astype(int), 0, 4)), 1)
	return N


V = {sc: oof(sc) for sc in ["irs", PI.C]}
NT = {sc: table(V[sc]) for sc in V}
RECLASS = {sc: PI.reclass(V[sc]) for sc in V}


# ---------------------------------------------------------------- C2 probabilistic bias analysis
def shift_rows(rc, bo, bt):
	return np.clip(rc + 20 * (bt - bo), 1, 100)


def pba_draw(seed, sc, resample):
	rng = np.random.default_rng(seed)
	rc, rf = OUT0[sc]
	post = np.array([rng.dirichlet(NT[sc][:, j] + 0.5) for j in range(5)])  # P(truth band | crosswalk band j)
	m = P1 & np.isfinite(rc)
	bo = np.clip(band20(rc[m]).astype(int), 0, 4)
	u = rng.random(m.sum()); cum = np.cumsum(post[bo], axis=1)
	bt = (u[:, None] > cum).sum(axis=1)
	rc2 = rc.copy(); rc2[m] = shift_rows(rc[m], bo, bt)
	cnt = np.bincount(rng.integers(0, NU, NU), minlength=NU).astype(float) if resample else A3.CNT1.astype(float)
	r = PI.estimate({sc: (rc2, rf)}, cnt, sc, "down")
	return r["diff"] if r.get("conv") else np.nan


def _pba(args):
	return pba_draw(*args)


# ---------------------------------------------------------------- C2 plasmode simulation
def plasmode_setup(sc):
	rc, rf = OUT0[sc]
	ok = np.isfinite(rc) & np.isfinite(rf)
	b = band20(rc); f = band20(rf)
	el = ok & (b > 0)
	p0 = {int(k): float(np.mean(f[el & (b == k)] < k)) for k in range(1, 5)}
	pb = np.array([p0.get(int(x), np.nan) if e else np.nan for x, e in zip(b, el)])
	fwd = (NT[sc] + 0.5) / (NT[sc] + 0.5).sum(axis=1, keepdims=True)  # P(crosswalk band | truth band)
	return dict(rc=rc, ok=ok, b=b, el=el, pb=np.clip(pb, 1e-4, 1 - 1e-4), fwd=fwd)


def calibrate(st, delta):
	"""Log-odds effect beta so that the difference of expected user-level downward proportions equals delta."""
	if delta == 0:
		return 0.0
	ui = A3.LB.ui.values; el = st["el"]; lo, hi = -5.0, 5.0
	for _ in range(60):
		bt = (lo + hi) / 2
		p = S.expit(np.log(st["pb"][el] / (1 - st["pb"][el])) + bt * A3.A[ui[el]])
		n = np.bincount(ui[el], minlength=NU); k = np.bincount(ui[el], weights=p, minlength=NU)
		prop = np.where(n > 0, k / np.maximum(n, 1), np.nan); has = n > 0
		d = np.nanmean(prop[has & (A3.A == 1)]) - np.nanmean(prop[has & (A3.A == 0)])
		lo, hi = (bt, hi) if d < delta else (lo, bt)
	return (lo + hi) / 2


def plasmode_one(args):
	seed, sc, beta, delta, nboot = args
	st = PS_SETUP[sc]; rng = np.random.default_rng(seed)
	ui = A3.LB.ui.values; el = st["el"]; rc = st["rc"]
	down = np.zeros(len(rc), bool)
	p = S.expit(np.log(st["pb"][el] / (1 - st["pb"][el])) + beta * A3.A[ui[el]])
	down[el] = rng.random(el.sum()) < p
	rf_t = np.where(st["ok"], np.where(down, rc - 20, rc), np.nan)
	m = P1 & st["ok"]
	bt = np.clip(st["b"][m].astype(int), 0, 4)
	u = rng.random(m.sum()); cum = np.cumsum(st["fwd"][bt], axis=1)
	bo = (u[:, None] > cum).sum(axis=1)
	rc_o = rc.copy(); rc_o[m] = shift_rows(rc[m], bt, bo)
	r_o = PI.estimate({sc: (rc_o, rf_t)}, A3.CNT1.astype(float), sc, "down")
	r_t = PI.estimate({sc: (rc, rf_t)}, A3.CNT1.astype(float), sc, "down")
	out = dict(obs=r_o["diff"] if r_o.get("conv") else np.nan, oracle=r_t["diff"] if r_t.get("conv") else np.nan)
	if nboot:
		bs = []
		for _ in range(nboot):
			cnt = np.bincount(rng.integers(0, NU, NU), minlength=NU).astype(float)
			rb = PI.estimate({sc: (rc_o, rf_t)}, cnt, sc, "down")
			if rb.get("conv"):
				bs.append(rb["diff"])
		out["ci"] = (np.percentile(bs, 2.5), np.percentile(bs, 97.5)) if len(bs) >= 0.9 * nboot else (np.nan, np.nan)
		out["cover"] = float(out["ci"][0] <= delta <= out["ci"][1]) if np.isfinite(out["ci"][0]) else np.nan
	return out


PS_SETUP = {sc: plasmode_setup(sc) for sc in ["irs", PI.C]}


# ---------------------------------------------------------------- C3a PRS movement
def prs_describe():
	rc, rf = OUT0["prs"]
	ok = np.isfinite(rc) & np.isfinite(rf)
	bc, bf = band20(rc), band20(rf)
	ui = A3.LB.ui.values
	rows = []
	for lab, m in [("all", ok), ("same model (P0)", ok & ~P1), ("converted (P1)", ok & P1),
	               ("high engagement", ok & (A3.A[ui] == 1)), ("low engagement", ok & (A3.A[ui] == 0)),
	               ("high, converted", ok & P1 & (A3.A[ui] == 1)), ("low, converted", ok & P1 & (A3.A[ui] == 0))]:
		rows.append(dict(group=lab, rows=int(m.sum()), users=int(len(np.unique(ui[m]))), down=float(np.mean(bf[m] < bc[m])) if m.any() else np.nan,
		                 up=float(np.mean(bf[m] > bc[m])) if m.any() else np.nan, same=float(np.mean(bf[m] == bc[m])) if m.any() else np.nan))
	conv_share = {g: float(np.mean((A3.Dr.model_f == "P1").values[A3.A == g])) for g in (1, 0)}
	return pd.DataFrame(rows), conv_share


# ---------------------------------------------------------------- C3b selection check (baseline candidates rebuilt with the x7b rules)
GAP = 90; WIN = 56
CC = load_common_cohort()
Iall = A3.I.copy(); Iall["mode"] = Iall["mode"].astype(str)
Iall = Iall.sort_values(["t", "seq"]).reset_index(drop=True)
Iall["d"] = Iall.t.dt.normalize()
Iall["model"] = np.where(Iall.t < X.B0, "P0", np.where(Iall.t < X.B1, "P1", "later"))
Iall["complete"] = Iall["mode"].isin(["1", "4"]) & Iall.meas.astype(bool) & Iall.life_h.notna()
Ic = Iall[Iall.user_id.isin(CC.index)].copy(); Ic["k"] = (Ic.d - Ic.user_id.map(CC.d0)).dt.days
comp = Ic[Ic.complete]
INP = pd.read_csv(FZ / "irs_inputs.csv").set_index("seq")
CORE = ["SBP", "DBP", "FastingGlucose", "2_TCHL", "2_HDL", "2_TG", "WEIGHT", "HEIGHT", "2_WAIST", "2_HB", "2_AST", "2_ALT", "2_R_GTP", "2_CREATINE"]


def core(seq):
	raw = INP.med.get(seq)
	try:
		m = json.loads(raw) if isinstance(raw, str) else {}
	except Exception:
		m = {}
	m = m if isinstance(m, dict) else {}
	return pd.to_numeric(pd.Series([m.get(k) for k in CORE], index=CORE), errors="coerce").values


def changed(sa, sb):
	a, b = core(sa), core(sb); both = np.isfinite(a) & np.isfinite(b)
	return bool((np.abs(a[both] - b[both]) > 1e-9).any())


def candidates():
	w = comp[(comp.k >= 0) & (comp.k <= WIN)]
	base = w.drop_duplicates("user_id", keep="first").set_index("user_id")
	base = base[base.model == "P0"].copy()
	reason = {}
	for u, b in base.iterrows():
		cand = comp[(comp.user_id == u) & ((comp.d - b.d).dt.days >= GAP)]
		if not len(cand):
			reason[u] = "no complete IRS 90+ days later"; continue
		if pd.isna(b.geno_h) or cand.geno_h.isna().all():
			reason[u] = "genotype unverifiable"; continue
		cand = cand[cand.geno_h == b.geno_h]
		if not len(cand):
			reason[u] = "genotype differs"; continue
		cand = cand[np.array([changed(s, b.seq) for s in cand.seq], dtype=bool)]
		if not len(cand):
			reason[u] = "no changed checkup input"; continue
		if not len(cand[cand.t < X.B1]):
			reason[u] = "changed input only after the next model change"; continue
		reason[u] = "qualified"
	base["reason"] = pd.Series(reason)
	return base


CAND = candidates()
LGc = pd.read_csv(ROOT / "00_common/00_Data/login.csv", parse_dates=["d"])[["user_id", "d"]].drop_duplicates()
_st = pd.read_csv(ROOT / "01_wearable_metrics/00_Data/extract_20261120/steps.csv", parse_dates=["d"]).groupby("user_id").d.min()
x = LGc.merge(CAND[["d"]].rename(columns={"d": "db"}), left_on="user_id", right_index=True).merge(CC[["d0"]], left_on="user_id", right_index=True)
kk = (x.d - x.db).dt.days
CAND["act28"] = x[(kk >= 1) & (kk <= 28)].groupby("user_id").size().reindex(CAND.index).fillna(0)
CAND["act_pre"] = x[(x.d >= x.d0) & (kk < 0)].groupby("user_id").size().reindex(CAND.index).fillna(0)
CAND["age"] = pd.to_numeric(CAND.age, errors="coerce").astype(float)
CAND["female"] = (CAND.sex == "F").astype(float)
CAND["k_b"] = CAND.k.astype(float)
CAND["base_day"] = (CAND.d - A3.Dr.d_b.min()).dt.days.astype(float)
CAND["wear_pre"] = (pd.Series(CAND.index.map(_st), index=CAND.index) < CAND.d).astype(float)  # NaT compares as False
CAND["q"] = (CAND.reason == "qualified").astype(float)
CAND["A"] = (CAND.act28 >= A3.MED).astype(float)
if TEST:
	CAND["A"] = np.random.default_rng(SEED + 12).permutation(CAND.A.values)
qual = CAND[CAND.q == 1]
if set(qual.index) != set(A3.users) or not np.array_equal(qual.loc[A3.users, "seq"].values, A3.D2.loc[A3.users, "seq_b"].values):
	raise SystemExit("rebuilt candidates do not reproduce the comparison users")
for v in ["age", "k_b", "act_pre", "act28", "wear_pre"]:
	ref = A3.Dr.set_index("user_id")[v].reindex(A3.users).values.astype(float)
	if not np.allclose(qual.loc[A3.users, v].values.astype(float), ref):
		raise SystemExit(f"rebuilt candidate covariate {v} differs from the comparison set")
CI_IDX = {u: i for i, u in enumerate(CAND.index)}
QI = np.array([CI_IDX[u] for u in A3.users])


def selection_estimate(ccnt):
	"""ccnt: draw counts per candidate (CAND order)."""
	sel = ccnt > 0
	Z = S.add_const(np.column_stack([CAND.A.values, CAND[A3.PSV].values])[sel])
	b, ok = S.glm_logit(Z, CAND.q.values[sel], ccnt[sel])
	p = np.full(len(CAND), np.nan); p[sel] = S.expit(Z @ b)
	pq = p[QI]; cnt = ccnt[QI]
	if np.nanmin(pq[cnt > 0]) < 0.05:
		return dict(conv=False, min_p=float(np.nanmin(pq[cnt > 0])))
	rc, rf = OUT0["irs"]
	n, k, mb, mp_ = A3.user_outcome(rc, rf, np.ones(len(A3.LB), bool))
	sub = (n > 0) & (cnt > 0)
	f = cnt[sub].astype(float); a = A3.A[sub]
	if f.sum() < 30 or f[a == 1].sum() < 10 or f[a == 0].sum() < 10:
		return dict(conv=False)
	w, _, ps_ok = A3.ps_fit(cnt, sub, (1, 99), A3.A)
	ws = 1 / pq[sub]; ws = ws / np.average(ws, weights=f)
	cov = np.column_stack([A3.Dr.loc[sub, A3.PSV].values, mb[sub], mp_[sub]])
	m1, m0, ok2 = A3.frac_standardize(k[sub] / n[sub], cov, a, w * ws, f, avg=f * ws)
	return dict(diff=m1 - m0, m1=m1, m0=m0, conv=bool(ok and ok2 and ps_ok), min_p=float(np.nanmin(pq[cnt > 0])))


def boot_c3(seed):
	rng = np.random.default_rng(seed)
	try:
		cnt = np.bincount(rng.integers(0, NU, NU), minlength=NU).astype(float)
		e = {("prs", kind): PI.estimate(OUT0, cnt, "prs", kind) for kind in ["down", "up"]}
		e[("irs", "down")] = PI.estimate(OUT0, cnt, "irs", "down")
		ccnt = np.bincount(rng.integers(0, len(CAND), len(CAND)), minlength=len(CAND)).astype(float)
		e["selection"] = selection_estimate(ccnt)
		return e
	except Exception as ex:
		return {"error": repr(ex)}


def pct(v):
	v = np.asarray([x for x in v if np.isfinite(x)], float)
	return (np.percentile(v, 2.5), np.percentile(v, 50), np.percentile(v, 97.5), len(v)) if len(v) else (np.nan, np.nan, np.nan, 0)


if __name__ == "__main__":
	ap = argparse.ArgumentParser()
	for a_, d_ in [("--boot", 1000), ("--draws", 2000), ("--sims", 500), ("--cov", 200), ("--workers", 10)]:
		ap.add_argument(a_, type=int, default=d_)
	args = ap.parse_args()
	print("bridge-pair tables (rows truth band 1..5, columns crosswalk band)", {sc: NT[sc].astype(int).tolist() for sc in NT})
	print("update-related reclassification", {sc: {f"{a}_{b}": round(v, 2) for (a, b), v in RECLASS[sc].items()} for sc in RECLASS})
	print("candidates", len(CAND), dict(CAND.reason.value_counts()))
	E0 = {sc: PI.estimate(OUT0, A3.CNT1.astype(float), sc, "down") for sc in ["irs", PI.C]}
	E0[("irs", "down")] = E0["irs"]
	if not TEST and not np.isclose(E0["irs"]["diff"], A3.representative(OUT0, A3.CNT1)["diff"]):
		raise SystemExit("IRS downward estimate does not reproduce the ana3 primary estimate")
	for kind in ["down", "up"]:
		E0[("prs", kind)] = PI.estimate(OUT0, A3.CNT1.astype(float), "prs", kind)
	E0["selection"] = selection_estimate(np.ones(len(CAND)))
	PRSD, CONV = prs_describe()
	SEL = CAND.groupby("A").agg(candidates=("q", "size"), qualified=("q", "sum"), share=("q", "mean"))
	SELR = pd.crosstab(CAND.reason, CAND.A)
	jobs = [(SEED + 300000 + i, sc, rs) for sc in ["irs", PI.C] for rs in (False, True) for i in range(args.draws)]
	BETA = {(sc, dl): calibrate(PS_SETUP[sc], dl) for sc in ["irs", PI.C] for dl in (0.0, 0.05)}
	pjobs = [(SEED + 400000 + i, sc, BETA[(sc, dl)], dl, args.cov if i < args.cov else 0) for sc in ["irs", PI.C] for dl in (0.0, 0.05) for i in range(args.sims)]
	with mp.get_context("fork").Pool(args.workers) as pool:
		PB = pool.map(_pba, jobs, chunksize=20)
		PL = pool.map(plasmode_one, pjobs, chunksize=2)
		BS = pool.map(boot_c3, [SEED + 500000 + i for i in range(args.boot)], chunksize=10)
	rows = []
	j = 0
	for sc in ["irs", PI.C]:
		for rs in (False, True):
			v = PB[j:j + args.draws]; j += args.draws
			lo, med, hi, n = pct(v)
			rows.append(dict(part="C2 bias analysis", score=sc, variant="systematic + random" if rs else "systematic only", observed=E0[sc]["diff"],
			                 median=med, lo=lo, hi=hi, n_valid=n))
	j = 0
	for sc in ["irs", PI.C]:
		for dl in (0.0, 0.05):
			v = PL[j:j + args.sims]; j += args.sims
			obs = np.array([x["obs"] for x in v], float); orc = np.array([x["oracle"] for x in v], float)
			okm = np.isfinite(obs) & np.isfinite(orc)
			ref = float(np.mean(orc[okm]))  # plan: compare with the estimate without misclassification (oracle), not the calibration target
			cis = [x["ci"] for x in v if "ci" in x and np.isfinite(x["ci"][0])]
			cov_ref = float(np.mean([lo <= ref <= hi for lo, hi in cis])) if cis else np.nan
			cov_tgt = float(np.mean([lo <= dl <= hi for lo, hi in cis])) if cis else np.nan
			rows.append(dict(part="C2 plasmode", score=sc, variant=f"true effect {dl:+.2f}", beta=BETA[(sc, dl)], mean_obs=float(np.mean(obs[okm])),
			                 mean_oracle=ref, bias_vs_oracle=float(np.mean(obs[okm] - orc[okm])),
			                 rmse_vs_oracle=float(np.sqrt(np.mean((obs[okm] - orc[okm]) ** 2))), bias_vs_target=float(np.mean(obs[okm]) - dl),
			                 coverage=cov_ref, coverage_vs_target=cov_tgt, n_cov=len(cis), n_valid=int(okm.sum())))
	okb = [b for b in BS if "error" not in b]
	for key in [("prs", "down"), ("prs", "up"), ("irs", "down"), "selection"]:
		vals = [b[key]["diff"] for b in okb if b[key].get("conv")]
		lo, med, hi, n = pct(vals); show = n >= 0.9 * args.boot
		rows.append(dict(part="C3", score=" / ".join(key) if isinstance(key, tuple) else key, variant="estimate", observed=E0[key].get("diff", np.nan),
		                 lo=lo if show else np.nan, hi=hi if show else np.nan, n_valid=n, min_p=E0[key].get("min_p", np.nan)))
	SUM = pd.DataFrame(rows)
	print("bias-analysis draws", len(PB), "plasmode runs", len(PL), "bootstrap", len(BS), "errors", sum("error" in b for b in BS))
	pd.to_pickle(dict(tables=NT, reclass=RECLASS, point=E0, pba=PB, plasmode=PL, beta=BETA, boot=BS, summary=SUM, prs=PRSD,
	                  conv_share=CONV, selection=SEL, selection_reasons=SELR, test=TEST), A3.OUT / f"{TAG}.pkl")
	with pd.ExcelWriter(A3.OUT / f"{TAG}.xlsx") as xw:
		SUM.to_excel(xw, sheet_name="summary", index=False); PRSD.to_excel(xw, sheet_name="prs_movement", index=False)
		SEL.to_excel(xw, sheet_name="selection"); SELR.to_excel(xw, sheet_name="selection_reasons")
		for sc in NT:
			pd.DataFrame(NT[sc].astype(int), index=[f"truth {i + 1}" for i in range(5)], columns=[f"cw {i + 1}" for i in range(5)]).to_excel(xw, sheet_name=f"table_{sc}")
	print("wrote", TAG)
