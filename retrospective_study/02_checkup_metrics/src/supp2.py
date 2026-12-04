# -*- coding: utf-8 -*-
"""Study 02 post hoc supplementary analyses (plan: 00_common/docs/local/SiBC_후향적연구_01-03_보완분석계획_20261204.md).

B1  Checkup linkage and personalization completeness at a landmark (day 7; also day 0 and day 14 after registration):
    states = checkup record entered in the service (entry date) x complete IRS calculated (study 03 definition);
    outcome = login days on the 28 days after the landmark; beta-binomial regression with standardized state means.
    Model 2 adds other onboarding steps (first wearable upload, lifestyle answers in an IRS calculation).
B2  Longer engagement among the 02 analysis users with 90 days of observation: login days on days 1-90 and a 14-day
    lapse by day 90 against the out-of-range count (11 panel items); weekly active share (descriptive); and the
    linkage-group comparison of robust2.py extended to 90 days.

Run from retrospective_study/:  python3 02_checkup_metrics/src/supp2.py [--boot 1000] [--workers 10]
SUPP_TEST=1 runs on altered data for code checks only (B1 states, out-of-range counts and linkage groups permuted
across users) and writes *_test files. Writes supp_02.pkl / supp_02.xlsx to 02_checkup_metrics/01_Results/analysis/.
Prints aggregates only.
"""
import os
for _v in ["OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS", "VECLIB_MAXIMUM_THREADS"]:
	os.environ.setdefault(_v, "1")  # single-threaded BLAS: forked bootstrap workers deadlock otherwise
import argparse
import multiprocessing as mp
import os
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path.cwd()
sys.path.insert(0, str(ROOT / "00_common/src")); sys.path.insert(0, str(ROOT / "02_checkup_metrics/src"))
_argv = sys.argv; sys.argv = [sys.argv[0]]
import robust2 as R2  # noqa: E402  (imports ana2; module level: analysis users, panel counts, cohort linkage groups)
sys.argv = _argv
A2, S = R2.A2, R2.S
TEST = os.environ.get("SUPP_TEST") == "1"
TAG = "supp_02_test" if TEST else "supp_02"
D = pd.Timedelta
END = A2.END
SEED = 20261204
rng_test = np.random.default_rng(SEED + 9)

LG = pd.read_csv(A2.EX / "login_hours_days.csv", parse_dates=["d"])[["user_id", "d"]].drop_duplicates()
LGS = LG.groupby("user_id").d.apply(lambda s: np.sort(s.values))


def login_count(users, d0, lo, hi):
	"""Login days on d0+lo .. d0+hi (inclusive) per user."""
	out = np.zeros(len(users))
	for j, (u, s) in enumerate(zip(users, d0)):
		x = LGS.get(u)
		if x is None:
			continue
		a, b = np.datetime64(s + D(days=lo)), np.datetime64(s + D(days=hi))
		out[j] = np.sum((x >= a) & (x <= b))
	return out


# =============================================================================================== B1 landmark states
CC = R2.C.copy()  # common cohort with age and sex, robust2 covariates (LCOV) and linkage groups
CK = pd.read_csv(ROOT / "02_checkup_metrics/00_Data/extract_20261120/checkup_events_all.csv", parse_dates=["ins_d"])
FIRST_LINK = CK.groupby("user_id").ins_d.min()
I = pd.read_pickle(ROOT / "03_irs_risk_rank/00_Data/frozen_20261119/I_final.pkl")
I["mode"] = I["mode"].astype(str)
I["complete"] = I["mode"].isin(["1", "4"]) & I.meas.astype(bool) & I.life_h.notna()
FIRST_IRS = I[I.complete].groupby("user_id").t.min().dt.normalize()
FIRST_LIFE = I[I.life_h.notna()].groupby("user_id").t.min().dt.normalize()
SO = pd.read_csv(ROOT / "01_wearable_metrics/00_Data/extract_20261120/check_step_origin.csv", parse_dates=["ins_d"])
FIRST_WEAR = SO.groupby("user_id").ins_d.min()
LANDMARKS = [7, 0, 14]
STATES = ["neither", "link_only", "both", "irs_only"]


def b1_frame(L):
	f = CC[CC.d0 + D(days=L + 28) <= END].copy()
	day = f.d0 + D(days=L)
	link = (f.index.map(FIRST_LINK).values <= day.values)
	irs = (f.index.map(FIRST_IRS).values <= day.values)
	link = np.where(pd.isna(f.index.map(FIRST_LINK).values), False, link).astype(bool)
	irs = np.where(pd.isna(f.index.map(FIRST_IRS).values), False, irs).astype(bool)
	if TEST:
		p = rng_test.permutation(len(f)); link, irs = link[p], irs[p]
	f["state"] = np.select([link & irs, link & ~irs, ~link & irs], ["both", "link_only", "irs_only"], "neither")
	f["wear"] = np.nan_to_num((f.index.map(FIRST_WEAR).values <= day.values).astype(float))
	fw = f.index.map(FIRST_WEAR).values; f.loc[pd.isna(fw), "wear"] = 0.0
	fl = f.index.map(FIRST_LIFE).values
	f["life"] = np.where(pd.isna(fl), 0.0, (fl <= day.values).astype(float))
	f["prior"] = login_count(f.index, f.d0, 0, L)
	f["y"] = login_count(f.index, f.d0, L + 1, L + 28)
	return f


B1F = {L: b1_frame(L) for L in LANDMARKS}


def b1_fit(f, cnt, model):
	sel = cnt > 0
	G = np.column_stack([(f.state == s).astype(float).values for s in STATES[1:]])
	cov = [f[R2.LCOV].values.astype(float)] + ([f[["prior"]].values] if f.prior.nunique() > 1 else [])
	if model == 2:
		cov.append(f[["wear", "life"]].values)
	Z = np.column_stack([G] + cov)
	Z = Z[:, S.independent_columns(Z[sel], protect=3)]
	Xc = S.add_const(Z[sel]); y = f.y.values[sel].astype(float); w = cnt[sel].astype(float)
	n_state = {s: float(w[(f.state.values[sel] == s)].sum()) for s in STATES}
	if min(n_state.values()) < 10:
		return dict(conv=False, n_state=n_state)
	b, lt, conv = S.betabinom_fit(Xc, y, 28.0, w)
	means = {}
	for j, s in enumerate(STATES):
		Xs = Xc.copy(); Xs[:, 1:4] = 0
		if j > 0:
			Xs[:, j] = 1
		means[s] = 28 * np.average(S.expit(Xs @ b), weights=w)
	return dict(conv=bool(conv), n_state=n_state, means=means,
	            diffs={"link_only-neither": means["link_only"] - means["neither"], "both-link_only": means["both"] - means["link_only"],
	                   "both-neither": means["both"] - means["neither"], "irs_only-neither": means["irs_only"] - means["neither"]})


def b1_estimates(cnts):
	return {(L, m): b1_fit(B1F[L], cnts[L], m) for L in LANDMARKS for m in (1, 2)}


def b1_describe():
	out = {}
	for L, f in B1F.items():
		g = f.groupby("state")
		out[L] = pd.DataFrame({"n": g.size(), "y_median": g.y.median(), "prior_median": g.prior.median(), "wear": g.wear.mean(), "life": g.life.mean(),
		                       "age_mean": g.age.mean()}).reindex(STATES)
	return out


# =============================================================================================== B2 longer engagement
U = A2.U.copy()
U["N_OUT"] = A2.N_OUT; U["N_MEAS"] = A2.N_MEAS
U = U[U.d0 + D(days=90) <= END].copy()
U["y90"] = login_count(U.index, U.d0, 1, 90)


def lapse14(users, d0, horizon=90, run=14):
	out = np.zeros(len(users))
	for j, (u, s) in enumerate(zip(users, d0)):
		x = LGS.get(u); days = np.zeros(horizon, bool)
		if x is not None:
			k = ((x - np.datetime64(s)).astype("timedelta64[D]").astype(int))
			k = k[(k >= 1) & (k <= horizon)] - 1
			days[k] = True
		r = 0
		for v in days:
			r = 0 if v else r + 1
			if r >= run:
				out[j] = 1; break
	return out


U["lapse"] = lapse14(U.index, U.d0)
WEEKS = np.zeros((len(U), 13))
for j, (u, s) in enumerate(zip(U.index, U.d0)):
	x = LGS.get(u)
	if x is not None:
		k = ((x - np.datetime64(s)).astype("timedelta64[D]").astype(int)); k = k[(k >= 1) & (k <= 91)]
		for kk in k:
			WEEKS[j, (kk - 1) // 7] = 1
PANEL_OK = (U.N_MEAS == 11).values
XOUT = U.N_OUT.values.astype(float)
if TEST:
	XOUT = XOUT.copy(); XOUT[PANEL_OK] = rng_test.permutation(XOUT[PANEL_OK])


def b2_fit(cnt):
	ok = PANEL_OK & (cnt > 0)
	Z = np.column_stack([XOUT[ok], U.loc[ok, A2.BASECOV].values.astype(float)])
	X = S.add_const(Z[:, S.independent_columns(Z, protect=1)]); w = cnt[ok].astype(float)
	b, lt, conv = S.betabinom_fit(X, U.y90.values[ok].astype(float), 90.0, w)
	p = S.expit(X @ b)
	ame90 = np.average(90 * b[1] * p * (1 - p), weights=w)
	bl, conv2 = S.glm_logit(X, U.lapse.values[ok].astype(float), w)
	pl = S.expit(X @ bl)
	ame_l = np.average(bl[1] * pl * (1 - pl), weights=w)
	return dict(ame_login90=float(ame90), ame_lapse=float(ame_l), conv=bool(conv and conv2 and np.all(np.isfinite(bl))), n=int(w.sum()))


# linkage groups (robust2) followed for 90 days
CL = R2.C[R2.C.d0 + D(days=90) <= END].copy()
CL["y90"] = login_count(CL.index, CL.d0, 1, 90)
GRP = CL.grp.values.copy()
if TEST:
	GRP = rng_test.permutation(GRP)


def link90(cnt):
	sel = cnt > 0
	G = np.column_stack([(GRP == g).astype(float) for g in R2.GRPS[1:]])
	Z = np.column_stack([G, CL[R2.LCOV].values.astype(float)])
	Z = Z[:, S.independent_columns(Z[sel], protect=2)]
	Xc = S.add_const(Z[sel]); w = cnt[sel].astype(float)
	b, lt, conv = S.betabinom_fit(Xc, CL.y90.values[sel].astype(float), 90.0, w)
	means = {}
	for j, g in enumerate(R2.GRPS):
		Xg = Xc.copy(); Xg[:, 1:3] = 0
		if j > 0:
			Xg[:, j] = 1
		means[g] = 90 * np.average(S.expit(Xg @ b), weights=w)
	return dict(conv=bool(conv), means=means, diffs={"baseline-none": means["baseline"] - means["none"], "baseline-outside": means["baseline"] - means["outside"],
	                                               "outside-none": means["outside"] - means["none"]})


def b2_describe():
	grp = np.where(XOUT >= 3, "3+", XOUT.astype(int).astype(str))
	rows = []
	for g in ["0", "1", "2", "3+"]:
		m = PANEL_OK & (grp == g)
		rows.append(dict(group=g, n=int(m.sum()), **{f"w{k + 1}": float(WEEKS[m, k].mean()) if m.any() else np.nan for k in range(13)},
		                 lapse=float(U.lapse.values[m].mean()) if m.any() else np.nan, y90_median=float(np.median(U.y90.values[m])) if m.any() else np.nan))
	allr = dict(group="all", n=len(U), **{f"w{k + 1}": float(WEEKS[:, k].mean()) for k in range(13)}, lapse=float(U.lapse.mean()), y90_median=float(U.y90.median()))
	return pd.DataFrame(rows + [allr]), dict(b2_users=len(U), panel_complete=int(PANEL_OK.sum()), link_users=len(CL), link_groups=dict(pd.Series(GRP).value_counts()))


def estimates(seed=None):
	if seed is None:
		cB = {L: np.ones(len(B1F[L])) for L in LANDMARKS}; cU = np.ones(len(U)); cC = np.ones(len(CL))
	else:
		rng = np.random.default_rng(seed)
		cB = {L: np.bincount(rng.integers(0, len(B1F[L]), len(B1F[L])), minlength=len(B1F[L])).astype(float) for L in LANDMARKS}
		cU = np.bincount(rng.integers(0, len(U), len(U)), minlength=len(U)).astype(float)
		cC = np.bincount(rng.integers(0, len(CL), len(CL)), minlength=len(CL)).astype(float)
	return dict(b1=b1_estimates(cB), b2=b2_fit(cU), link90=link90(cC))


def boot(seed):
	try:
		return estimates(seed)
	except Exception as ex:
		return {"error": repr(ex)}


def pct(v):
	v = np.asarray([x for x in v if np.isfinite(x)], float)
	return (np.percentile(v, 2.5), np.percentile(v, 97.5), len(v)) if len(v) else (np.nan, np.nan, 0)


def summarize(E0, BS, nboot):
	ok = [b for b in BS if "error" not in b]
	rows = []
	for (L, m), r in E0["b1"].items():
		if not r.get("conv"):
			rows.append(dict(part="B1", landmark=L, model=m, quantity="not estimated", est=np.nan)); continue
		for kind in ["means", "diffs"]:
			for k, v in r[kind].items():
				vals = [b["b1"][(L, m)][kind][k] for b in ok if b["b1"][(L, m)].get("conv")]
				lo, hi, n = pct(vals); show = n >= 0.9 * nboot
				rows.append(dict(part="B1", landmark=L, model=m, quantity=f"{kind}:{k}", est=v, lo=lo if show else np.nan, hi=hi if show else np.nan, n_valid=n))
	for k in ["ame_login90", "ame_lapse"]:
		vals = [b["b2"][k] for b in ok if b["b2"]["conv"]]; lo, hi, n = pct(vals); show = n >= 0.9 * nboot
		rows.append(dict(part="B2", quantity=k, est=E0["b2"][k], lo=lo if show else np.nan, hi=hi if show else np.nan, n_valid=n, n_users=E0["b2"]["n"]))
	for kind in ["means", "diffs"]:
		for k, v in E0["link90"][kind].items():
			vals = [b["link90"][kind][k] for b in ok if b["link90"]["conv"]]; lo, hi, n = pct(vals); show = n >= 0.9 * nboot
			rows.append(dict(part="B2-link90", quantity=f"{kind}:{k}", est=v, lo=lo if show else np.nan, hi=hi if show else np.nan, n_valid=n))
	return pd.DataFrame(rows)


if __name__ == "__main__":
	ap = argparse.ArgumentParser(); ap.add_argument("--boot", type=int, default=1000); ap.add_argument("--workers", type=int, default=10)
	args = ap.parse_args()
	# the 28-day login days of the robust2 cohort must equal the day-0 landmark outcome (days 1..28) for the same users
	f0 = B1F[0]
	if not np.array_equal(f0.y.values, R2.C.loc[f0.index, "y"].values):
		raise SystemExit("day-0 landmark outcome differs from the robust2 28-day login days")
	DB1 = b1_describe(); DB2, NB2 = b2_describe()
	print("B1 states", {L: dict(B1F[L].state.value_counts()) for L in LANDMARKS}); print("B2", NB2)
	E0 = estimates(None)
	with mp.get_context("fork").Pool(args.workers) as pool:
		BS = pool.map(boot, [SEED + 200000 + i for i in range(args.boot)], chunksize=10)
	print("bootstrap", len(BS), "errors", sum("error" in b for b in BS))
	SUM = summarize(E0, BS, args.boot)
	pd.to_pickle(dict(point=E0, boot=BS, summary=SUM, b1_describe=DB1, b2_weekly=DB2, b2_n=NB2, test=TEST), A2.OUT / f"{TAG}.pkl")
	with pd.ExcelWriter(A2.OUT / f"{TAG}.xlsx") as xw:
		SUM.to_excel(xw, sheet_name="summary", index=False); DB2.to_excel(xw, sheet_name="b2_weekly", index=False)
		for L, t in DB1.items():
			t.to_excel(xw, sheet_name=f"b1_states_day{L}")
	print("wrote", TAG)
