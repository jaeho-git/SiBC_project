# -*- coding: utf-8 -*-
"""Study 01 restructuring analyses (plan: 00_common/docs/local/SiBC_후향적연구_01_재구성분석계획_20261207.md).

R0  Collection structure: upload lag by record type, retained upload days that were login days, and whether a record's
    retained upload day was a login day in its 30-day observation window (day d to d+29).
R1  Day classification (record / no record with a login in the window / no record without a login in the window) and the
    within-person association between a login in the window and having a record.
R2  Among days with a login in the window: same-day login vs record presence and activity.
R3  Main engagement analysis of the 4 daily indicators: original, restricted to days with a login in the window, and
    weighted for the probability of an observed outcome; engagement and outcome-window availability split into the share
    of days with a login in the window and the share of those days with a record.

Run from retrospective_study/:  python3 01_wearable_metrics/src/restruct1.py [--boot 1000] [--workers 10]
RESTRUCT_TEST=1 runs the same code on altered data for code checks only (R0-R2: every user's daily login series is
shifted circularly by a random offset of 7 days or more; R3: engagement labels are permuted) and writes *_test files.
Writes restruct_01.pkl and restruct_01.xlsx to 01_wearable_metrics/01_Results/analysis/ (git-ignored). Prints aggregates only.
"""
import os
for _v in ["OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS", "VECLIB_MAXIMUM_THREADS"]:
	os.environ.setdefault(_v, "1")  # single-threaded BLAS: forked bootstrap workers deadlock otherwise
import argparse
import multiprocessing as mp
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path.cwd()
sys.path.insert(0, str(ROOT / "00_common/src")); sys.path.insert(0, str(ROOT / "01_wearable_metrics/src"))
_argv = sys.argv; sys.argv = [sys.argv[0]]
import supp1 as SP  # noqa: E402  (A1 users and helpers; imports ana1 as SP.M)
sys.argv = _argv
M = SP.M
S = M.S
TEST = os.environ.get("RESTRUCT_TEST") == "1"
TAG = "restruct_01_test" if TEST else "restruct_01"
D = pd.Timedelta
END = M.END
WIN = 30  # observation window: day d to d + 29 (chosen from the observed upload lags; see the plan)
WINS = [30, 14, 28]
DATA = SP.DATA
DATA2 = ROOT / "01_wearable_metrics/00_Data/extract_20261207"
SEED = 20261207
PERIODS = [(-1, 27, "1-4"), (27, 55, "5-8"), (55, 83, "9-12"), (83, 167, "13-24"), (167, 10 ** 6, "25+")]
RECS = {"step": "R_step", "hr": "R_hr", "ex": "R_ex", "sleep": "R_sleep", "spo2": "R_spo2"}

# =============================================================================================== panel (A1 users)
UA = SP.UA.copy()  # A1 users: time 0 present, start = max(time 0, registration), at least 28 days to the A1 end
USERS1 = list(UA.index)
LG = M.lg[M.lg.user_id.isin(USERS1) & (M.lg.d <= END)]
_rng_t = np.random.default_rng(SEED + 7)


def window_any(l, w):
	"""Per day i: any login on days i..i+w-1 (cut at the data cutoff), and whether the whole window lies before it."""
	cs = np.concatenate([[0], np.cumsum(l)])
	n = len(l); i = np.arange(n)
	return (cs[np.minimum(i + w, n)] - cs[i] > 0).astype(float), (i + w - 1 <= n - 1)


def build_panel():
	st = pd.read_csv(DATA / "steps.csv", parse_dates=["d"]); hr = pd.read_csv(DATA / "heartrate_days.csv", parse_dates=["d"])
	ac = pd.read_csv(DATA / "activity.csv", parse_dates=["d"]); sl = pd.read_csv(DATA / "sleep.csv", parse_dates=["d"])
	ox = pd.read_csv(DATA / "oxygen_saturation.csv", parse_dates=["d"])
	for t in (st, hr, ac, sl, ox):
		if t.duplicated(["user_id", "d"]).any():
			raise SystemExit("daily extract must be one row per user x day")
	st = st.set_index(["user_id", "d"]).steps; hrs = set(zip(hr.user_id, hr.d))
	acs = ac.set_index(["user_id", "d"])[["n_sessions", "mins"]]; sls = sl.set_index(["user_id", "d"]).mins
	oxs = ox.set_index(["user_id", "d"]).spo2
	parts, logd = [], {}
	for u, r in UA.iterrows():
		cal = pd.date_range(r.start, END, freq="D")
		x = LG[LG.user_id == u]
		la = np.isin(cal.values, x.d.values).astype(float)
		lo = np.isin(cal.values, x[~x.s1].d.values).astype(float)
		if TEST:  # code check only: break the calendar link between login days and records
			k = int(_rng_t.integers(7, max(8, len(cal) - 7)))
			la, lo = np.roll(la, k), np.roll(lo, k)
		logd[u] = cal.values[la == 1]
		f = pd.DataFrame({"user_id": u, "d": cal, "t": np.arange(len(cal)), "L": la, "L_ok": lo})
		for w in WINS:
			f[f"W{w}"], f[f"C{w}"] = window_any(la, w)
		f["W30_ok"] = window_any(lo, WIN)[0]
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
	P["R_spo2"] = oxs.reindex(key).notna().values.astype(float)
	P["wear"] = (P.R_step + P.R_hr) > 0
	P["dow"] = P.d.dt.dayofweek
	P["week"] = ((P.d - pd.Timestamp("2025-01-06")).dt.days // 7).astype(int)
	P["ui"] = P.user_id.map({u: j for j, u in enumerate(USERS1)})
	e = P[P.t <= 27].groupby("user_id").L.sum()
	P["hi"] = P.user_id.map(e >= M.MED).astype(bool)  # login days in the first 28 days >= main-analysis median (fixed)
	P["period"] = np.select([(P.t > lo_) & (P.t <= hi_) for lo_, hi_, _ in PERIODS], [lab for _, _, lab in PERIODS], "")
	return P, logd


PANEL, LOGD = build_panel()
if sorted(USERS1) != sorted(SP.A1_USERS):
	raise SystemExit("R1 users differ from the A1 users")


def base_frame(rec):
	"""Days usable for a record type: exercise excludes the collection-gap days."""
	return PANEL[~PANEL.gap] if rec == "ex" else PANEL


# =============================================================================================== R0 collection structure
def last_login_on_or_before(Ld, d_hi):
	j = np.searchsorted(Ld, d_hi, side="right") - 1
	return np.where(j >= 0, Ld[np.maximum(j, 0)], np.datetime64("NaT"))


def r0():
	out = {}
	start = UA.start
	src = {"step": DATA / "check_step_origin.csv", "sleep": DATA2 / "sleep_origin.csv", "ex": DATA2 / "activity_origin.csv", "spo2": DATA2 / "oxygen_origin.csv"}
	for rec, f in src.items():
		x = pd.read_csv(f, parse_dates=["d", "ins_d"])
		x = x[x.user_id.isin(USERS1)]
		x = x[(x.d >= x.user_id.map(start)) & (x.d <= END - D(days=WIN))]
		g = x.groupby(["user_id", "d"]).agg(ins_max=("ins_d", "max"), ins_min=("ins_d", "min"), n_up=("ins_d", "nunique")).reset_index()
		g["lag"] = (g.ins_max - g.d).dt.days
		has, eq_last, is_login = [], [], []
		for u, idx in g.groupby("user_id").indices.items():
			Ld = LOGD.get(u, np.array([], "datetime64[ns]"))
			d = g.d.values[idx]; ins = g.ins_max.values[idx]
			last = last_login_on_or_before(Ld, d + np.timedelta64(WIN - 1, "D"))
			h = (~np.isnat(last)) & (last >= d)
			has.append(pd.Series(h, index=idx)); eq_last.append(pd.Series(h & (last == ins), index=idx))
			is_login.append(pd.Series(np.isin(ins, Ld), index=idx))
		g["has_login"] = pd.concat(has).sort_index().values; g["eq_last"] = pd.concat(eq_last).sort_index().values
		g["ins_is_login"] = pd.concat(is_login).sort_index().values
		lag = g.lag
		out[rec] = dict(records=int(len(g)), users=int(g.user_id.nunique()), lag_median=float(lag.median()), lag_p90=float(lag.quantile(.9)),
		                lag_p99=float(lag.quantile(.99)), lag_max=int(lag.max()), share_le29=float((lag <= 29).mean()), share_gt30=float((lag > 30).mean()),
		                after_cutoff=int((g.ins_max > END).sum()), multi_upload=float((g.n_up > 1).mean()),
		                share_login_in_window=float(g.has_login.mean()), share_ins_last_login=float(g.eq_last.mean()),
		                share_ins_login_day=float(g.ins_is_login.mean()),
		                lag_hist=lag.clip(upper=31).value_counts().sort_index().to_dict())
	so = pd.read_csv(DATA / "check_step_origin.csv")
	out["device_codes"] = int(so.dev.nunique())
	up = pd.read_csv(DATA2 / "upload_days.csv", parse_dates=["ins_d"])
	up = up[up.user_id.isin(USERS1)]
	up = up[(up.ins_d >= up.user_id.map(start)) & (up.ins_d <= END)]
	isl = np.array([np.isin(np.datetime64(d, "ns"), LOGD.get(u, np.array([], "datetime64[ns]"))) for u, d in zip(up.user_id, up.ins_d)])
	per_user = pd.Series(isl).groupby(up.user_id.values).mean()
	lg_days = PANEL[PANEL.L == 1][["user_id", "d"]]
	ups = set(zip(up.user_id, up.ins_d))
	lg_up = np.array([k in ups for k in zip(lg_days.user_id, lg_days.d)])
	out["upload_days"] = dict(upload_days=int(len(up)), users=int(up.user_id.nunique()), share_login=float(isl.mean()),
	                          user_share_median=float(per_user.median()), user_share_p10=float(per_user.quantile(.1)),
	                          login_days=int(len(lg_days)), login_days_with_retained_upload=float(lg_up.mean()))
	return out


# =============================================================================================== R1 classification
def classify(frame, rec, w=WIN):
	c = frame[f"C{w}"].values; W = frame[f"W{w}"].values; R = frame[RECS[rec]].values
	return np.where(~c, "open", np.where(R == 1, "A", np.where(W == 1, "B", "C")))


def r1_tables():
	rows = []
	for rec in RECS:
		f = base_frame(rec).copy()
		f["cat"] = classify(f, rec)
		for grp, gm in [("all", np.ones(len(f), bool)), ("high", f.hi.values), ("low", ~f.hi.values)]:
			for per in ["all"] + [lab for _, _, lab in PERIODS]:
				m = gm & ((f.period.values == per) if per != "all" else True)
				x = f[m]
				cnt = x.cat.value_counts()
				closed = x[x.cat != "open"]
				us = closed.groupby("user_id").cat.value_counts(normalize=True).unstack(fill_value=0)
				r = dict(record=rec, group=grp, period=per, users=int(x.user_id.nunique()), days=int(len(x)), open=int(cnt.get("open", 0)),
				         closed=int(len(closed)), users_closed=int(closed.user_id.nunique()))
				for k in "ABC":
					r[k] = int(cnt.get(k, 0))
					r[f"pct_{k}"] = 100 * cnt.get(k, 0) / max(len(closed), 1)
					r[f"user_mean_{k}"] = 100 * float(us[k].mean()) if (k in us.columns and len(us)) else 0.0
				nb = cnt.get("B", 0) + cnt.get("C", 0)
				r["pct_B_of_missing"] = 100 * cnt.get("B", 0) / nb if nb else np.nan
				W1 = closed[f"W{WIN}"] == 1
				r["p_rec_W1"] = 100 * float((closed.cat[W1] == "A").mean()) if W1.any() else np.nan
				r["p_rec_W0"] = 100 * float((closed.cat[~W1] == "A").mean()) if (~W1).any() else np.nan
				rows.append(r)
	return pd.DataFrame(rows)


SPECS = {}
for rec, ycol in RECS.items():
	for w in WINS:
		f = base_frame(rec); f = f[f[f"C{w}"]]
		SPECS[("R1", rec, f"W{w}")] = (f, ycol, [f"W{w}"])
	f = base_frame(rec); f = f[f["C30"]]
	SPECS[("R1", rec, "W30_rule1")] = (f, ycol, ["W30_ok"])
	f = base_frame(rec); f = f[f["C30"] & (f.W30 == 1)]
	SPECS[("R2", rec, "L")] = (f, ycol, ["L"])
_cw = PANEL[PANEL.C30 & (PANEL.W30 == 1)]
_stp = _cw[(_cw.R_step == 1) & (_cw.steps <= 60000)].copy(); _stp["log_steps"] = np.log(_stp.steps)
_exd = _cw[_cw.wear & ~_cw.gap & ~((_cw.n_sess.fillna(0) > 0) & _cw.ex_min.isna())].copy()
_exd["ex_min"] = np.where(_exd.n_sess.fillna(0) > 0, _exd.ex_min, 0.0)
_exd = _exd[_exd.ex_min <= 1440]
for bname, frame, ycol in [("steps", _stp, "steps"), ("log_steps", _stp, "log_steps"), ("ex_min", _exd, "ex_min")]:
	SPECS[("R2", bname, "L")] = (frame, ycol, ["L"])
PARTS = {k: SP.fe_parts(*v) for k, v in SPECS.items()}


def r12_estimates(cnt):
	out = {}
	for k, p in PARTS.items():
		beta = SP.fe_solve(p, cnt)
		out[k] = float(beta[0])
	return out


def boot12(seed):
	rng = np.random.default_rng(seed)
	cnt = np.bincount(rng.integers(0, len(USERS1), len(USERS1)), minlength=len(USERS1)).astype(float)
	try:
		return r12_estimates(cnt)
	except Exception as ex:
		return {"error": repr(ex)}


# =============================================================================================== R3 observation-process sensitivity
USERS = M.USERS
A3 = M.A.copy()
if TEST:
	A3 = np.random.default_rng(SEED + 3).permutation(A3)
LOG_ALL = {u: np.sort(g.d.values) for u, g in M.lg[M.lg.d <= END].groupby("user_id")}


def w_flag(users, dates, w):
	"""1 if user u logged in on any day d..d+w-1 (logins up to the cutoff)."""
	out = np.zeros(len(dates), bool)
	users = np.asarray(users); dates = np.asarray(dates, dtype="datetime64[ns]")
	for u in np.unique(users):
		idx = np.where(users == u)[0]
		Ld = LOG_ALL.get(u)
		if Ld is None or len(Ld) == 0:
			continue
		d = dates[idx]
		j = np.searchsorted(Ld, d, side="left")
		nxt = Ld[np.minimum(j, len(Ld) - 1)]
		out[idx] = (j < len(Ld)) & (nxt <= d + np.timedelta64(w - 1, "D"))
	return out


XU = M.X[M.X.user_id.isin(USERS)].copy()
XR = {w: XU[w_flag(XU.user_id.values, XU["날짜"].values, w)] for w in [30, 28]}
_T = M.T.loc[USERS]
_os = pd.to_datetime(_T["노출_시작일"]) + D(days=28)
NW_OUT = np.array([w_flag(np.repeat(u, 28), pd.date_range(s, periods=28, freq="D").values, WIN).sum() for u, s in zip(USERS, _os)], float)


def obs_status(k):
	v = M.valid_rows(XU, k)
	nb = v[v["구간"] == "기준선"].groupby("user_id").size(); no = v[v["구간"] == "결과"].groupby("user_id").size()
	return np.array([nb.get(u, 0) >= 4 for u in USERS]), np.array([no.get(u, 0) >= 4 for u in USERS])


OBS = {k: obs_status(k) for k in M.DAILY}


def daily_effect_w(k, cnt, ow, a):
	"""ana1.daily_effect with extra user weights ow (observation weights) multiplied into the final weights."""
	keep, base, rows = M.daily_data(XU, USERS, k)
	ix = np.array([USERS.index(u) for u in keep]); c = cnt[ix].astype(float)
	sel = c > 0; ix, c = ix[sel], c[sel]; kk = [keep[j] for j in np.where(sel)[0]]
	aa = a[ix]
	r = dict(n=int(c.sum()), n1=int(c[aa == 1].sum()), n0=int(c[aa == 0].sum()))
	if r["n"] < 30 or r["n1"] < 10 or r["n0"] < 10:
		r["tested"] = False; return r
	w, ps_ok = M.ps_fit(M.U.iloc[ix], aa, c)
	Zm_ = np.column_stack([aa, base.reindex(kk).values, M.U.iloc[ix][M.PSV].values])
	keepc = S.independent_columns(Zm_, protect=2)
	Zd = pd.DataFrame(Zm_[:, keepc], index=kk); Zd.insert(0, "const", 1.0)
	rows = rows[rows.user_id.isin(kk)]
	s2, t2, ybar, n, re_ok = M.reml(rows, Zd, c)
	wt = c * w * ow[ix] / (t2 + s2 / n)
	beta = S.wls(Zd.values, ybar, wt)
	sd = M.pooled_sd(base.reindex(kk).values, aa, c)
	r["conv"] = bool(ps_ok and re_ok and np.all(np.isfinite(beta)))
	r.update(diff=beta[1], std=beta[1] / sd, tested=True)
	return r


def ipcw_effect(k, cnt, a):
	hb, ho = OBS[k]
	m = hb & (cnt > 0)
	Z = np.column_stack([a, M.U[M.PSV].values, NW_OUT])[m]
	Z = Z[:, S.independent_columns(Z, protect=1)]
	Zc = S.add_const(Z)
	y = ho[m].astype(float); c = cnt[m]
	b, ok = S.glm_logit(Zc, y, c)
	if not ok or not np.all(np.isfinite(b)) or np.max(np.abs(b)) > 15:
		b, ok = S.firth_logit(Zc, y, c)
	p = S.expit(Zc @ b)
	pobs = np.average(y, weights=c)
	pmin = float(p[y == 1].min()) if (y == 1).any() else np.nan
	ow = np.zeros(len(USERS)); ow[np.where(m)[0]] = np.where(y == 1, pobs / p, 0.0)
	wsel = ow[np.where(m)[0]][y == 1]; csel = c[y == 1]
	ess = float((csel * wsel).sum() ** 2 / (csel * wsel ** 2).sum())
	info = dict(pmin=pmin, w_min=float(wsel.min()), w_max=float(wsel.max()), ess=ess, n_base=int(c.sum()), n_obs=int(csel.sum()), obs_ok=bool(ok))
	if not (pmin >= 0.05):
		return dict(tested=False, **info)
	r = daily_effect_w(k, cnt, ow, a)
	r.update(info); r["conv"] = bool(r.get("conv", False) and ok)
	return r


def avail_measures():
	"""Per main-analysis user, in the outcome window (days 28-55 after the exposure start) and the baseline window (time 0
	to the baseline end): share of days with a login in the 30-day window (W), share of W days with a record, share of all
	days with a record. Records: step (steps > 0) and wear (step or heart-rate record)."""
	st = pd.read_csv(DATA / "steps.csv", parse_dates=["d"]); hr = pd.read_csv(DATA / "heartrate_days.csv", parse_dates=["d"])
	stp = set(zip(st[st.steps > 0].user_id, st[st.steps > 0].d)); hrs = set(zip(hr.user_id, hr.d))
	T = M.T.loc[USERS]
	out = {}
	for win, s_, e_ in [("out", pd.to_datetime(T["노출_시작일"]) + D(days=28), pd.to_datetime(T["노출_시작일"]) + D(days=55)),
	                    ("base", pd.to_datetime(T["시간0"]), pd.to_datetime(T["기준선_종료일"]))]:
		rows = []
		for u, s, e in zip(USERS, s_, e_):
			cal = pd.date_range(s, e, freq="D").values
			W = w_flag(np.repeat(u, len(cal)), cal, WIN)
			rs = np.array([(u, pd.Timestamp(d)) in stp for d in cal]); rw = rs | np.array([(u, pd.Timestamp(d)) in hrs for d in cal])
			r = dict(days=len(cal), W=W.mean())
			for nm, R in [("step", rs), ("wear", rw)]:
				r[f"{nm}_all"] = R.mean(); r[f"{nm}_givenW"] = R[W].mean() if W.any() else np.nan
				r[f"{nm}_noW"] = R[~W].mean() if (~W).any() else np.nan
			rows.append(r)
		out[win] = pd.DataFrame(rows, index=USERS)
	return out


AV = avail_measures()
AV_OUT = ["W", "step_all", "step_givenW", "wear_all", "wear_givenW"]


def avail_effects(cnt, a):
	"""High minus low engagement in percentage points for each availability measure: weighted least squares with the
	main stabilized IPTW weights, adjusted for the baseline value of the same measure and the propensity score covariates."""
	out = {}
	w, ok = M.ps_fit(M.U, a, cnt)
	for m in AV_OUT:
		y = AV["out"][m].values.astype(float); yb = AV["base"][m].values.astype(float)
		sel = (cnt > 0) & np.isfinite(y) & np.isfinite(yb)
		Z = np.column_stack([a, yb, M.U[M.PSV].values])[sel]
		Z = S.add_const(Z[:, S.independent_columns(Z, protect=1)])  # the baseline value is dropped when constant (eg, all baseline days in W)
		beta = S.wls(Z, y[sel], (cnt * w)[sel])
		out[("avail", m)] = dict(diff=100 * float(beta[1]), n=int(cnt[sel].sum()), n1=int(cnt[sel & (a == 1)].sum()), n0=int(cnt[sel & (a == 0)].sum()),
		                         tested=bool(cnt[sel].sum() >= 30 and cnt[sel & (a == 1)].sum() >= 10 and cnt[sel & (a == 0)].sum() >= 10), conv=bool(ok),
		                         m1=100 * float(np.average(y[sel & (a == 1)], weights=cnt[sel & (a == 1)])), m0=100 * float(np.average(y[sel & (a == 0)], weights=cnt[sel & (a == 0)])))
	return out


def r3_estimates(cnt):
	out = {}
	for k in M.DAILY:
		out[("orig", k)] = M.daily_effect(k, cnt, a=A3)
		out[("restr", k)] = M.daily_effect(k, cnt, Xd=XR[30], a=A3)
		out[("restr28", k)] = M.daily_effect(k, cnt, Xd=XR[28], a=A3)
		out[("ipcw", k)] = ipcw_effect(k, cnt, A3)
	out.update(avail_effects(cnt, A3))
	return out


def slim(r):
	return {x: r.get(x) for x in ["diff", "std", "n", "n1", "n0", "tested", "conv", "pmin", "w_min", "w_max", "ess", "n_base", "n_obs", "m1", "m0"] if x in r}


def boot3(seed):
	rng = np.random.default_rng(seed)
	cnt = np.bincount(rng.integers(0, len(USERS), len(USERS)), minlength=len(USERS)).astype(float)
	try:
		return {k: slim(v) for k, v in r3_estimates(cnt).items()}
	except Exception as ex:
		return {"error": repr(ex)}


def r3_counts():
	rows = []
	for ver, Xd in [("orig", XU), ("restr", XR[30]), ("restr28", XR[28])]:
		for k in M.DAILY:
			keep, _, rows_ = M.daily_data(Xd, USERS, k)
			v = M.valid_rows(Xd, k)
			rows.append(dict(version=ver, indicator=k, users=len(keep), outcome_days=int(len(rows_)),
			                 baseline_days=int(((v["구간"] == "기준선") & v.user_id.isin(keep)).sum())))
	for k in M.DAILY:
		hb, ho = OBS[k]
		rows.append(dict(version="ipcw", indicator=k, users=int((hb & ho).sum()), users_with_baseline=int(hb.sum())))
	return pd.DataFrame(rows)


# =============================================================================================== summaries
def pct(vals):
	v = np.asarray([x for x in vals if x is not None and np.isfinite(x)], float)
	return (np.percentile(v, 2.5), np.percentile(v, 97.5), len(v)) if len(v) else (np.nan, np.nan, 0)


def ok3(r):
	return bool(r and r.get("tested") and r.get("conv") and np.isfinite(r.get("diff", np.nan)))


def summarize(E12, B12, E3, B3, nb12, nb3):
	rows = []
	g12 = [b for b in B12 if "error" not in b]
	for key, v in E12.items():
		lo, hi, n = pct([b[key] for b in g12])
		show = n >= 0.9 * nb12
		info = PARTS[key][3]
		rows.append(dict(part=key[0], outcome=key[1], spec=key[2], est=v, lo=lo if show else np.nan, hi=hi if show else np.nan, n_valid=n,
		                 users=info["users"], days=info["days"]))
	S12 = pd.DataFrame(rows)
	rows = []
	g3 = [b for b in B3 if "error" not in b]
	for (ver, k), r in E3.items():
		vals = [b[(ver, k)]["diff"] if ok3(b[(ver, k)]) else np.nan for b in g3]
		lo, hi, n = pct(vals)
		show = n >= 0.9 * nb3 and ok3(r)
		paired = ver not in ("orig", "avail")
		dv = [b[(ver, k)]["diff"] - b[("orig", k)]["diff"] if (paired and ok3(b[(ver, k)]) and ok3(b[("orig", k)])) else np.nan for b in g3]
		dlo, dhi, dn = pct(dv)
		dshow = paired and dn >= 0.9 * nb3 and ok3(r)
		rows.append(dict(version=ver, indicator=k, diff=r.get("diff", np.nan) if ok3(r) else np.nan, std=r.get("std", np.nan) if ok3(r) else np.nan,
		                 lo=lo if show else np.nan, hi=hi if show else np.nan, n_valid=n, n=r.get("n"), n1=r.get("n1"), n0=r.get("n0"),
		                 vs_orig=(r.get("diff", np.nan) - E3[("orig", k)].get("diff", np.nan)) if (ok3(r) and paired) else np.nan,
		                 m1=r.get("m1", np.nan), m0=r.get("m0", np.nan),
		                 vs_lo=dlo if dshow else np.nan, vs_hi=dhi if dshow else np.nan, vs_n_valid=dn,
		                 pmin=r.get("pmin", np.nan), w_min=r.get("w_min", np.nan), w_max=r.get("w_max", np.nan), ess=r.get("ess", np.nan),
		                 tested=r.get("tested"), conv=r.get("conv")))
	return S12, pd.DataFrame(rows)


if __name__ == "__main__":
	ap = argparse.ArgumentParser(); ap.add_argument("--boot", type=int, default=1000); ap.add_argument("--workers", type=int, default=10)
	args = ap.parse_args()
	M.OUT.mkdir(parents=True, exist_ok=True)
	# check: the original R3 estimates reproduce the main-analysis point estimates
	E3 = r3_estimates(np.ones(len(USERS)))
	if not TEST:
		ref = pd.read_pickle(M.OUT / "est_point.pkl")["main"]
		for k in M.DAILY:
			if not np.isclose(E3[("orig", k)]["diff"], ref[k]["diff"], rtol=1e-9, atol=1e-9):
				raise SystemExit(f"R3 original estimate does not reproduce the main analysis for {k}")
		print("R3 original estimates reproduce the main analysis")
	R0 = r0()
	print("R0 step:", {x: R0["step"][x] for x in ["records", "users", "lag_max", "share_login_in_window", "share_ins_last_login", "share_ins_login_day"]})
	print("R0 upload days:", R0["upload_days"], "| device codes", R0["device_codes"])
	T1 = r1_tables()
	print("R1 panel users", len(USERS1), "days", len(PANEL), "closed (30-day window)", int(PANEL.C30.sum()))
	print(T1[(T1.record == "step") & (T1.period == "all")][["group", "users", "closed", "pct_A", "pct_B", "pct_C", "p_rec_W1", "p_rec_W0"]].round(1).to_string(index=False))
	E12 = r12_estimates(np.ones(len(USERS1)))
	with mp.get_context("fork").Pool(args.workers) as pool:
		B12 = pool.map(boot12, [SEED + i for i in range(args.boot)], chunksize=10)
		B3 = pool.map(boot3, [71000 + i for i in range(args.boot)], chunksize=5)
	print("R1/R2 bootstrap", len(B12), "errors", sum("error" in b for b in B12), "| R3 bootstrap", len(B3), "errors", sum("error" in b for b in B3))
	S12, S3 = summarize(E12, B12, {k: slim(v) for k, v in E3.items()}, B3, args.boot, args.boot)
	C3 = r3_counts()
	print(S12.round(3).to_string(index=False))
	print(S3[["version", "indicator", "diff", "lo", "hi", "n", "vs_orig", "vs_lo", "vs_hi", "pmin", "ess", "n_valid"]].round(3).to_string(index=False))
	print(C3.to_string(index=False))
	pd.to_pickle(dict(r0=R0, r1_tables=T1, r12_point=E12, r12_boot=B12, r3_point={k: slim(v) for k, v in E3.items()}, r3_boot=B3,
	                  r12=S12, r3=S3, r3_counts=C3, nw_out=NW_OUT, test=TEST), M.OUT / f"{TAG}.pkl")
	with pd.ExcelWriter(M.OUT / f"{TAG}.xlsx") as xw:
		T1.to_excel(xw, sheet_name="r1_classification", index=False); S12.to_excel(xw, sheet_name="r1_r2", index=False)
		S3.to_excel(xw, sheet_name="r3", index=False); C3.to_excel(xw, sheet_name="r3_counts", index=False)
		pd.DataFrame({k: {x: y for x, y in v.items() if x != "lag_hist"} for k, v in R0.items() if isinstance(v, dict)}).T.to_excel(xw, sheet_name="r0")
	print("wrote", TAG)
