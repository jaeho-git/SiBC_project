# -*- coding: utf-8 -*-
"""Study 01 post hoc supplementary analyses (plan: 00_common/docs/local/SiBC_후향적연구_01-03_보완분석계획_20261204.md).

A1  Within-person day-level analysis: login day vs (1) presence of wearable records and (2) observed activity.
    Users with a time 0 (first step record); days from max(time 0, registration) to the cutoff minus 28 days (records
    keep being re-uploaded for about 28 days after the measurement day). Linear models with user fixed effects,
    day-of-week and calendar-week effects; user-level bootstrap.
A3a Delta-adjusted (pattern-mixture) sensitivity for missing outcomes in the main analysis, 9 indicators with
    interval estimates; equal-user IPTW regression (the prespecified "equal users" estimator).

Run from retrospective_study/:  python3 01_wearable_metrics/src/supp1.py [--boot 1000] [--mboot 500] [--workers 10]
SUPP_TEST=1 runs the same code on altered data for code checks only (A1: every user's daily login series is shifted
circularly by a random offset of 7 days or more; A3a: engagement labels are permuted) and writes *_test files.
Writes supp_01.pkl and supp_01.xlsx to 01_wearable_metrics/01_Results/analysis/ (git-ignored). Prints aggregates only.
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
sys.path.insert(0, str(ROOT / "00_common/src")); sys.path.insert(0, str(ROOT / "01_wearable_metrics/src"))
_argv = sys.argv; sys.argv = [sys.argv[0]]
import ana1 as M  # noqa: E402  (module level: main-analysis users, daily sheet, measurements, covariates, gap days)
sys.argv = _argv
S = M.S
TEST = os.environ.get("SUPP_TEST") == "1"
TAG = "supp_01_test" if TEST else "supp_01"
D = pd.Timedelta
END = M.END
A1_END = END - D(days=28)
DATA = ROOT / "01_wearable_metrics/00_Data/extract_20261120"
SEED = 20261204

# =============================================================================================== A1 day-level panel
UA = pd.read_excel(ROOT / "01_wearable_metrics/01_Results/SiBC_01_웨어러블_전지표_사용가능사용자_20261120.xlsx", sheet_name="사용자")
UA = UA[UA["시간0"].notna()].copy()
N_T0 = len(UA)
UA["start"] = np.maximum(pd.to_datetime(UA["시간0"]), pd.to_datetime(UA["등록일"]))
UA["ndays"] = (A1_END - UA.start).dt.days + 1
UA = UA[UA.ndays >= 28].set_index("user_id")
A1_USERS = list(UA.index)

lgA = M.lg[M.lg.user_id.isin(A1_USERS)][["user_id", "d", "s1"]].copy()
_rng_t = np.random.default_rng(SEED + 7)


def login_flags(u, start, cal_end):
	"""Daily login indicator (and rule-1-free login indicator) on start..cal_end for user u."""
	cal = pd.date_range(start, cal_end, freq="D")
	x = lgA[lgA.user_id == u]
	l_any = np.isin(cal.values, x.d.values).astype(float)
	l_ok = np.isin(cal.values, x[~x.s1].d.values).astype(float)
	if TEST:  # code check only: break the calendar link between login days and wearable days
		k = int(_rng_t.integers(7, max(8, len(cal) - 7)))
		l_any, l_ok = np.roll(l_any, k), np.roll(l_ok, k)
	return cal, l_any, l_ok


def build_panel():
	st = pd.read_csv(DATA / "steps.csv", parse_dates=["d"]); hr = pd.read_csv(DATA / "heartrate_days.csv", parse_dates=["d"])
	ac = pd.read_csv(DATA / "activity.csv", parse_dates=["d"]); sl = pd.read_csv(DATA / "sleep.csv", parse_dates=["d"])
	for t in (st, hr, ac, sl):
		if t.duplicated(["user_id", "d"]).any():
			raise SystemExit("daily extract must be one row per user x day")
	st = st.set_index(["user_id", "d"]).steps; hrs = set(zip(hr.user_id, hr.d))
	acs = ac.set_index(["user_id", "d"])[["n_sessions", "mins"]]; sls = sl.set_index(["user_id", "d"]).mins
	parts = []
	for u, r in UA.iterrows():
		cal, l_any, l_ok = login_flags(u, r.start, END)
		n = int(r.ndays)
		cs = np.concatenate([[0], np.cumsum(l_any)]); cso = np.concatenate([[0], np.cumsum(l_ok)])
		i = np.arange(n)
		S_ = (cs[np.minimum(i + 28, len(cal))] - cs[i + 1] > 0).astype(float)        # any login on d+1..d+27
		S2 = (cs[np.minimum(i + 28, len(cal))] - cs[i + 2] > 0).astype(float)        # any login on d+2..d+27
		So = (cso[np.minimum(i + 28, len(cal))] - cso[i + 1] > 0).astype(float)
		f = pd.DataFrame({"user_id": u, "d": cal[:n], "L": l_any[:n], "Lnext": l_any[1:n + 1], "S": S_, "S2": S2,
		                  "L_ok": l_ok[:n], "S_ok": So})
		parts.append(f)
	P = pd.concat(parts, ignore_index=True)
	key = pd.MultiIndex.from_arrays([P.user_id, P.d])
	P["steps"] = st.reindex(key).values
	P["R_step"] = (P.steps.fillna(0) > 0).astype(float)
	P["R_hr"] = np.array([k in hrs for k in zip(P.user_id, P.d)], float)
	a = acs.reindex(key)
	P["n_sess"] = a.n_sessions.values; P["ex_min"] = a.mins.values
	P["gap"] = P.d.isin(M.ACT_GAP)
	P["R_ex"] = (P.n_sess.fillna(0) >= 1).astype(float)
	P["R_sleep"] = (sls.reindex(key).fillna(0).values > 0).astype(float)
	P["wear"] = ((P.R_step + P.R_hr) > 0)
	P["dow"] = P.d.dt.dayofweek
	P["week"] = ((P.d - pd.Timestamp("2025-01-06")).dt.days // 7).astype(int)
	P["ui"] = P.user_id.map({u: j for j, u in enumerate(A1_USERS)})
	return P


PANEL = build_panel()


def design(frame, xcols):
	"""Within-user demeaned design: xcols, day-of-week and calendar-week dummies (first level dropped)."""
	dow = pd.get_dummies(frame.dow, prefix="dow", drop_first=True, dtype=float)
	wk = pd.get_dummies(frame.week, prefix="wk", drop_first=True, dtype=float)
	Z = pd.concat([frame[xcols].astype(float).reset_index(drop=True), dow.reset_index(drop=True), wk.reset_index(drop=True)], axis=1)
	return Z


def fe_parts(frame, ycol, xcols):
	"""Within-user demeaned design and outcome. Demeaning does not depend on a user-level resample (a resampled user
	keeps all its days), so a resample is a reweighting of rows by the user's draw count."""
	Z = design(frame, xcols)
	Z = Z.loc[:, Z.std() > 0]
	y = frame[ycol].astype(float).values
	ui = frame.ui.values
	Zd = Z.values - pd.DataFrame(Z.values).groupby(ui).transform("mean").values
	yd = y - pd.Series(y).groupby(ui).transform("mean").values
	return Zd, yd, ui, dict(users=int(len(np.unique(ui))), days=int(len(frame)))


def fe_solve(parts, cnt):
	Zd, yd, ui, _ = parts
	w = cnt[ui]; sel = w > 0
	sw = np.sqrt(w[sel])
	beta = np.linalg.lstsq(Zd[sel] * sw[:, None], yd[sel] * sw, rcond=None)[0]
	return beta


A1_SPECS = {}
for rname, ycol in [("step", "R_step"), ("hr", "R_hr"), ("ex", "R_ex"), ("sleep", "R_sleep")]:
	base = PANEL if rname != "ex" else PANEL[~PANEL.gap]
	A1_SPECS[("record", rname, "main")] = (base, ycol, ["L", "S"])
	A1_SPECS[("record", rname, "rule1")] = (base, ycol, ["L_ok", "S_ok"])
	A1_SPECS[("record", rname, "next")] = (base, ycol, ["L", "Lnext", "S2"])
_stp = PANEL[(PANEL.R_step == 1) & (PANEL.steps <= 60000)].copy(); _stp["log_steps"] = np.log(_stp.steps)
_exd = PANEL[PANEL.wear & ~PANEL.gap & ~((PANEL.n_sess.fillna(0) > 0) & PANEL.ex_min.isna())].copy()
_exd["ex_min"] = np.where(_exd.n_sess.fillna(0) > 0, _exd.ex_min, 0.0)
_exd = _exd[_exd.ex_min <= 1440]
for bname, frame, ycol in [("steps", _stp, "steps"), ("log_steps", _stp, "log_steps"), ("ex_min", _exd, "ex_min")]:
	A1_SPECS[("activity", bname, "main")] = (frame, ycol, ["L"])
	A1_SPECS[("activity", bname, "rule1")] = (frame, ycol, ["L_ok"])
	A1_SPECS[("activity", bname, "next")] = (frame, ycol, ["L", "Lnext"])
A1_PARTS = {k: fe_parts(*v) for k, v in A1_SPECS.items()}


def a1_estimates(cnt):
	out = {}
	for k, p in A1_PARTS.items():
		beta = fe_solve(p, cnt)
		xcols = A1_SPECS[k][2]
		out[k] = {c: float(beta[j]) for j, c in enumerate(xcols)}
	return out


def a1_describe():
	d = {}
	for rname, ycol in [("step", "R_step"), ("hr", "R_hr"), ("ex", "R_ex"), ("sleep", "R_sleep")]:
		base = PANEL if rname != "ex" else PANEL[~PANEL.gap]
		d[rname] = dict(p_login=float(base[base.L == 1][ycol].mean()), p_nologin=float(base[base.L == 0][ycol].mean()),
		                p_sync=float(base[base.S == 1][ycol].mean()), p_nosync=float(base[base.S == 0][ycol].mean()))
	for bname, frame, ycol in [("steps", _stp, "steps"), ("ex_min", _exd, "ex_min")]:
		d[bname] = dict(mean_login=float(frame[frame.L == 1][ycol].mean()), mean_nologin=float(frame[frame.L == 0][ycol].mean()),
		                days=int(len(frame)), users=int(frame.user_id.nunique()))
	g = PANEL.groupby("user_id").L.mean()
	d["panel"] = dict(users=len(A1_USERS), users_time0=N_T0, days=int(len(PANEL)), login_share_median=float(g.median()),
	                  users_all_days=int((g == 1).sum()), users_no_days=int((g == 0).sum()), users_var_5_95=int(((g >= .05) & (g <= .95)).sum()),
	                  share_S0=float((PANEL.S == 0).mean()), gap_days=int(PANEL.gap.sum()))
	return d


# =============================================================================================== A3a delta adjustment
A3_IND = ["steps", "active_min", "weight", "fat_pct", "muscle", "sbp", "dbp", "sleep_min", "spo2"]
U3, USERS3 = M.U, M.USERS
A3_A = M.A.copy()
if TEST:
	A3_A = np.random.default_rng(SEED + 3).permutation(A3_A)
DELTAS = [-0.5, -0.25, 0.0, 0.25, 0.5]
MEAN_LIM = 0.2  # meaningful standardized difference (baseline SD units), fixed in the plan


def a3_data(k):
	"""Per user (main set order): baseline value (nan if missing) and outcome value (nan if missing)."""
	if k in M.DAILY:
		Xu = M.X[M.X.user_id.isin(USERS3)]
		v = M.valid_rows(Xu, k)
		col = M.DAILY[k][0]
		bw = v[v["구간"] == "기준선"]; ow = v[v["구간"] == "결과"]
		nb = bw.groupby("user_id").size(); no = ow.groupby("user_id").size()
		bm = bw.groupby("user_id")[col].mean(); om = ow.groupby("user_id")[col].mean()
		b = np.array([bm.get(u, np.nan) if nb.get(u, 0) >= 4 else np.nan for u in USERS3], float)
		y = np.array([om.get(u, np.nan) if no.get(u, 0) >= 4 else np.nan for u in USERS3], float)
	else:
		ind, col = M.POINT[k]
		p = M.P[(M.P["지표"] == ind) & M.P.user_id.isin(USERS3)].set_index("user_id")
		b = pd.to_numeric(p["기준선_" + col], errors="coerce").reindex(USERS3).values.astype(float)
		y = pd.to_numeric(p["결과창_" + col], errors="coerce").reindex(USERS3).values.astype(float)
	return b, y


A3_DATA = {k: a3_data(k) for k in A3_IND}


def a3_patterns():
	out = {}
	for k, (b, y) in A3_DATA.items():
		r = {}
		for g, lab in [(1, "high"), (0, "low")]:
			m = A3_A == g
			r[lab] = dict(complete=int((m & np.isfinite(b) & np.isfinite(y)).sum()), outcome_missing=int((m & np.isfinite(b) & ~np.isfinite(y)).sum()),
			              baseline_missing=int((m & ~np.isfinite(b)).sum()))
		out[k] = r
	return out


def a3_setup(k, cnt):
	"""Pieces that do not depend on the deltas or the imputation draw: imputation model fitted on complete cases,
	analysis design and propensity weights for users with a baseline."""
	b, y = A3_DATA[k]
	has_b = np.isfinite(b) & (cnt > 0)
	comp = has_b & np.isfinite(y); miss = has_b & ~np.isfinite(y)
	a = A3_A
	if cnt[comp].sum() < 30 or cnt[comp & (a == 1)].sum() < 10 or cnt[comp & (a == 0)].sum() < 10:
		return None
	sd = M.pooled_sd(b[has_b], a[has_b], cnt[has_b])
	Zall = np.nan_to_num(np.column_stack([a, b, U3[M.PSV].values]))
	Zi = S.add_const(Zall[:, S.independent_columns(Zall[comp], protect=2)])  # imputation model: columns identifiable in complete cases
	beta_i = S.wls(Zi[comp], y[comp], cnt[comp])
	res = y[comp] - Zi[comp] @ beta_i
	sig = np.sqrt(np.sum(cnt[comp] * res ** 2) / max(cnt[comp].sum() - Zi.shape[1], 1))
	Ze = S.add_const(Zall[:, S.independent_columns(Zall[has_b], protect=2)])  # analysis model: users with a baseline
	w, ok = M.ps_fit(U3.iloc[np.where(has_b)[0]], a[has_b], cnt[has_b])
	return dict(y=y, a=a, has_b=has_b, miss=miss, pred=Zi[miss] @ beta_i, sig=sig, Ze=Ze[has_b], wt=cnt[has_b] * w, sd=sd, ok=ok)


def a3_fit(st, eps, dh, dl):
	"""Equal-user IPTW regression after delta-adjusted imputation of missing outcomes (users with a baseline)."""
	yy = st["y"].copy(); m = st["miss"]
	yy[m] = st["pred"] + st["sig"] * eps[m] + np.where(st["a"][m] == 1, dh, dl) * st["sd"]
	est = S.wls(st["Ze"], yy[st["has_b"]], st["wt"])
	return float(est[1]), float(st["sd"]), bool(st["ok"])


def a3_reference(k, cnt):
	"""Complete-case equal-user estimate without imputation (delta not applied)."""
	b, y = A3_DATA[k]
	comp = np.isfinite(b) & np.isfinite(y) & (cnt > 0)
	a = A3_A
	if cnt[comp].sum() < 30 or cnt[comp & (a == 1)].sum() < 10 or cnt[comp & (a == 0)].sum() < 10:
		return np.nan
	Z = np.column_stack([a, b, U3[M.PSV].values])[comp]
	Zc = S.add_const(Z[:, S.independent_columns(Z, protect=2)])
	w, ok = M.ps_fit(U3.iloc[np.where(comp)[0]], a[comp], cnt[comp])
	return float(S.wls(Zc, y[comp], cnt[comp] * w)[1])


def a3_grid(cnt, rng, n_imp=1):
	out = {}
	for k in A3_IND:
		ref = a3_reference(k, cnt)
		vals = {}
		st = a3_setup(k, cnt)
		for _ in range(n_imp):
			eps = rng.standard_normal(len(USERS3))
			if st is None:
				continue
			for dh in DELTAS:
				for dl in DELTAS:
					vals.setdefault((dh, dl), []).append(a3_fit(st, eps, dh, dl))
		out[k] = dict(ref=ref, grid={key: (float(np.mean([v[0] for v in vs])), vs[0][1], all(v[2] for v in vs)) for key, vs in vals.items()})
	return out


def boot_a3(seed):
	rng = np.random.default_rng(seed)
	cnt = np.bincount(rng.integers(0, len(USERS3), len(USERS3)), minlength=len(USERS3)).astype(float)
	try:
		return a3_grid(cnt, rng, 1)
	except Exception as ex:
		return {"error": repr(ex)}


def boot_a1(seed):
	rng = np.random.default_rng(seed)
	cnt = np.bincount(rng.integers(0, len(A1_USERS), len(A1_USERS)), minlength=len(A1_USERS)).astype(float)
	try:
		return a1_estimates(cnt)
	except Exception as ex:
		return {"error": repr(ex)}


def pct(vals):
	v = np.asarray([x for x in vals if np.isfinite(x)], float)
	return (np.percentile(v, 2.5), np.percentile(v, 97.5), len(v)) if len(v) else (np.nan, np.nan, 0)


def summarize(E0, BS1, G0, BS3, nboot1, nboot3):
	rows = []
	ok1 = [b for b in BS1 if "error" not in b]
	for key, coefs in E0.items():
		for c, v in coefs.items():
			lo, hi, n = pct([b[key][c] for b in ok1])
			show = n >= 0.9 * nboot1
			rows.append(dict(part="A1", model=key[0], outcome=key[1], spec=key[2], term=c, est=v, lo=lo if show else np.nan, hi=hi if show else np.nan, n_valid=n,
			                 users=A1_PARTS[key][3]["users"], days=A1_PARTS[key][3]["days"]))
	ok3 = [b for b in BS3 if "error" not in b]
	tip = []
	for k in A3_IND:
		ref = G0[k]["ref"]; sd0 = None
		lo, hi, n = pct([b[k]["ref"] for b in ok3])
		rows.append(dict(part="A3", model="reference", outcome=k, spec="complete-case equal users", term="high-low", est=ref,
		                 lo=lo if n >= 0.9 * nboot3 else np.nan, hi=hi if n >= 0.9 * nboot3 else np.nan, n_valid=n))
		best = None
		for (dh, dl), (est, sd, ok) in G0[k]["grid"].items():
			sd0 = sd
			lo, hi, n = pct([b[k]["grid"][(dh, dl)][0] for b in ok3 if (dh, dl) in b[k]["grid"]])
			show = n >= 0.9 * nboot3
			rows.append(dict(part="A3", model="delta", outcome=k, spec=f"dh={dh:+.2f}, dl={dl:+.2f}", term="high-low", est=est,
			                 lo=lo if show else np.nan, hi=hi if show else np.nan, n_valid=n, std=est / sd))
			if abs(est / sd) >= MEAN_LIM:
				gapd = abs(dh - dl)
				best = gapd if best is None else min(best, gapd)
		tip.append(dict(indicator=k, baseline_sd=sd0, min_delta_gap_to_0_2sd=best))
	return pd.DataFrame(rows), pd.DataFrame(tip)


if __name__ == "__main__":
	ap = argparse.ArgumentParser(); ap.add_argument("--boot", type=int, default=1000); ap.add_argument("--mboot", type=int, default=500)
	ap.add_argument("--workers", type=int, default=10)
	args = ap.parse_args()
	M.OUT.mkdir(parents=True, exist_ok=True)
	# the equal-user reference must reproduce ana1's equal-user estimate for the daily indicators (same users, same weights)
	for k in ["steps", "active_min", "sleep_min", "spo2"]:
		r = M.daily_effect(k, np.ones(len(USERS3)), equal_users=True, a=A3_A)
		ref = a3_reference(k, np.ones(len(USERS3)))
		if r.get("tested") and not np.isclose(r["diff"], ref, rtol=1e-6, atol=1e-6):
			raise SystemExit(f"A3 reference does not reproduce the equal-user estimate for {k}: {ref} vs {r['diff']}")
	DESC = a1_describe(); PAT = a3_patterns()
	print("A1 panel", DESC["panel"])
	E0 = a1_estimates(np.ones(len(A1_USERS)))
	G0 = a3_grid(np.ones(len(USERS3)), np.random.default_rng(SEED), n_imp=50)
	with mp.get_context("fork").Pool(args.workers) as pool:
		BS1 = pool.map(boot_a1, [SEED + i for i in range(args.boot)], chunksize=10)
		BS3 = pool.map(boot_a3, [SEED + 100000 + i for i in range(args.mboot)], chunksize=5)
	print("A1 bootstrap", len(BS1), "errors", sum("error" in b for b in BS1), "| A3 bootstrap", len(BS3), "errors", sum("error" in b for b in BS3))
	SUM, TIP = summarize(E0, BS1, G0, BS3, args.boot, args.mboot)
	pd.to_pickle(dict(describe=DESC, patterns=PAT, a1_point=E0, a1_boot=BS1, a3_point=G0, a3_boot=BS3, summary=SUM, tipping=TIP,
	                  test=TEST), M.OUT / f"{TAG}.pkl")
	with pd.ExcelWriter(M.OUT / f"{TAG}.xlsx") as xw:
		SUM.to_excel(xw, sheet_name="summary", index=False); TIP.to_excel(xw, sheet_name="tipping", index=False)
		pd.DataFrame(DESC).T.to_excel(xw, sheet_name="describe")
		pd.DataFrame({k: {f"{g}_{p}": v for g, d in r.items() for p, v in d.items()} for k, r in PAT.items()}).T.to_excel(xw, sheet_name="patterns")
	print("wrote", TAG)
