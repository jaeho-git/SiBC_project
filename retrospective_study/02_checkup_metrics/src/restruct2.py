# -*- coding: utf-8 -*-
"""Study 02 restructuring analysis (plan: 00_common/docs/local/SiBC_후향적연구_02_재구성분석계획_20261207.md).

Prediction of login days on days 8-90 after registration from information that had reached the service by the end of
day 7 (registration day = day 0): base characteristics (B), early logins (E1), early use behavior (E2), checkup summary
(K) and checkup items (K2). Models M0 = B, M1 = B+K, M2 = B+E1, M3 = B+E2, M4 = B+E2+K (beta-binomial regression,
primary; ridge regression, secondary, also with K2), compared on the same 5-fold splits repeated 20 times.

Run from retrospective_study/:  python3 02_checkup_metrics/src/restruct2.py
RESTRUCT_TEST=1 permutes the outcome across users (code check only) and writes *_test files.
Writes restruct_02.pkl and restruct_02.xlsx to 02_checkup_metrics/01_Results/analysis/ (git-ignored). Prints aggregates only.
"""
import os
for _v in ["OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS", "VECLIB_MAXIMUM_THREADS"]:
	os.environ.setdefault(_v, "1")
import sys
import warnings
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path.cwd()
sys.path.insert(0, str(ROOT / "00_common/src")); sys.path.insert(0, str(ROOT / "02_checkup_metrics/src"))
_argv = sys.argv; sys.argv = [sys.argv[0]]
import supp2 as SP  # noqa: E402  (common cohort with covariates, login days, IRS timing; imports robust2 and ana2)
sys.argv = _argv
A2, S, R2 = SP.A2, SP.S, SP.R2
from sklearn.linear_model import RidgeCV  # noqa: E402

TEST = os.environ.get("RESTRUCT_TEST") == "1"
TAG = "restruct_02_test" if TEST else "restruct_02"
D = pd.Timedelta
END = A2.END
OUT = A2.OUT
SEED = 20261207
L7, H = 7, 90
NT = H - L7  # 83 trials (days 8-90)
REPEATS, FOLDS, NBOOT = 20, 5, 2000
EX = A2.EX
WEAR = ROOT / "01_wearable_metrics/00_Data/extract_20261120/steps.csv"

# =============================================================================================== population and outcome
P = SP.CC[SP.CC.d0 + D(days=H) <= END].copy()
USERS = list(P.index)
d0 = P.d0.values
P["y"] = SP.login_count(P.index, P.d0, L7 + 1, H)
P["e_login"] = SP.login_count(P.index, P.d0, 0, L7)
if TEST:
	P["y"] = np.random.default_rng(SEED + 1).permutation(P.y.values)


def day_count(f, col=None):
	x = pd.read_csv(EX / f, parse_dates=["d"])
	if col:
		x = x[x[col] > 0]
	return x[["user_id", "d"]].drop_duplicates()


def count_in(days, lo, hi):
	m = days.merge(P[["d0"]], left_on="user_id", right_index=True)
	k = (m.d - m.d0).dt.days
	return m[(k >= lo) & (k <= hi)].groupby("user_id").size().reindex(USERS).fillna(0).values


ACT = day_count("event_days.csv", "n_action")
RESP = pd.concat([day_count("inbound_days.csv"), day_count("mood_days.csv"), day_count("weekly_checkup_days.csv")]).drop_duplicates()
P["e_action"] = count_in(ACT, 0, L7)
P["e_resp"] = count_in(RESP, 0, L7)
day7_end = P.d0 + D(days=L7)
for c, s in [("e_irs", SP.FIRST_IRS), ("e_life", SP.FIRST_LIFE)]:
	v = P.index.map(s)
	P[c] = np.where(pd.isna(v), 0.0, (pd.to_datetime(v) <= day7_end.values).astype(float))

# wearable data available by day 7 (app-dependent synchronization: a record for day m reaches the service at a login on m..m+29)
st = pd.read_csv(WEAR, parse_dates=["d"])
st = st[(st.steps > 0) & st.user_id.isin(USERS)]
wear = np.zeros(len(USERS))
for j, u in enumerate(USERS):
	m = st.loc[st.user_id == u, "d"].values
	if len(m) == 0:
		continue
	a, b = np.datetime64(d0[j] - D(days=29)), np.datetime64(d0[j] + D(days=L7))
	m = m[(m >= a) & (m <= b)]
	lg = SP.LGS.get(u)
	if len(m) == 0 or lg is None:
		continue
	lg = lg[lg <= b]
	j_ = np.searchsorted(lg, m, side="left")
	nxt = lg[np.minimum(j_, len(lg) - 1)] if len(lg) else np.array([], "datetime64[ns]")
	ok = (j_ < len(lg)) & (nxt <= np.minimum(m + np.timedelta64(29, "D"), b))
	wear[j] = float(ok.any())
P["e_wear"] = wear

# checkup records that had reached the service by the end of day 7
Lc = A2._L
Lc = Lc[Lc.used & Lc.ok & Lc.user_id.isin(USERS)].copy()
Lc["ins_d"] = pd.to_datetime(Lc.ins_ts, errors="coerce").dt.normalize()
Lc["d0"] = Lc.user_id.map(P.d0)
Lc = Lc[(Lc.ins_d <= Lc.d0 + D(days=L7)) & (Lc.d <= Lc.d0 + D(days=L7)) & (Lc.d >= Lc.d0 + D(days=L7 - 730))]
if (Lc.ins_d > Lc.d0 + D(days=L7)).any():
	raise SystemExit("checkup information after day 7 entered the predictors")
Bk = Lc.sort_values("d").drop_duplicates(["user_id", "item"], keep="last").set_index(["user_id", "item"])
SEX = P.sex.values
K2_ITEMS = list(A2.NUM_CUT) + A2.CAT


def item_out(item):
	v = np.full(len(USERS), np.nan)
	for j, u in enumerate(USERS):
		if (u, item) not in Bk.index:
			continue
		r = Bk.loc[(u, item)]
		if item in A2.CAT:
			v[j] = A2.code_cat(item, r["cat"])
		else:
			x = float(r["num"]) if pd.notna(r["num"]) else np.nan
			v[j] = float(A2.NUM_CUT[item][0](np.array([x]), np.array([SEX[j]]))[0]) if np.isfinite(x) else np.nan
	return v


K2RAW = pd.DataFrame({it: item_out(it) for it in K2_ITEMS}, index=USERS)
comp = {}
for c in A2.PANEL:
	if c == "bp":
		s_, d_ = K2RAW.sbp, K2RAW.dbp
		comp[c] = np.where(s_.notna() & d_.notna(), np.maximum(s_.fillna(0), d_.fillna(0)), np.nan)
	else:
		comp[c] = K2RAW[c].values
PM = pd.DataFrame(comp, index=USERS)
P["k_has"] = Lc.groupby("user_id").size().reindex(USERS).fillna(0).gt(0).astype(float).values
P["k_meas"] = PM.notna().sum(axis=1).values.astype(float)
P["k_out"] = PM.sum(axis=1, min_count=1).fillna(0).values.astype(float)
K2 = pd.DataFrame(index=USERS)
for it in K2_ITEMS:
	K2[it + "_out"] = K2RAW[it].fillna(0).values
	K2[it + "_miss"] = K2RAW[it].isna().astype(float).values

BSET = list(R2.LCOV)
E1 = ["e_login"]
E2 = ["e_login", "e_action", "e_resp", "e_life", "e_irs", "e_wear"]
KSET = ["k_has", "k_meas", "k_out"]
MODELS = {"M0": BSET, "M1": BSET + KSET, "M2": BSET + E1, "M3": BSET + E2, "M4": BSET + E2 + KSET}
RIDGE_EXTRA = {"M1b": (BSET, True), "M4b": (BSET + E2, True)}


def design(cols, k2, idx):
	X = P.iloc[idx][cols].values.astype(float)
	if k2:
		X = np.column_stack([X, K2.iloc[idx].values])
	return X


def fit_predict_bb(Xtr, ytr, Xte):
	keep = S.independent_columns(Xtr)
	Xtr, Xte = Xtr[:, keep], Xte[:, keep]
	mu, sd = Xtr.mean(0), Xtr.std(0); sd[sd == 0] = 1
	Xtr, Xte = (Xtr - mu) / sd, (Xte - mu) / sd
	b, lt, conv = S.betabinom_fit(S.add_const(Xtr), ytr, float(NT), np.ones(len(ytr)))
	return NT * S.expit(S.add_const(Xte) @ b), bool(conv and np.all(np.isfinite(b)))


def fit_predict_ridge(Xtr, ytr, Xte):
	mu, sd = Xtr.mean(0), Xtr.std(0); sd[sd == 0] = 1
	m = RidgeCV(alphas=np.logspace(-3, 4, 15), cv=5).fit((Xtr - mu) / sd, ytr)
	return np.clip(m.predict((Xte - mu) / sd), 0, NT), True


def run_cv(idx_all, specs, seed0):
	"""specs: name -> (cols, k2, learner). Returns OOF predictions [repeats x users] per model and convergence counts."""
	n = len(idx_all); y = P.y.values[idx_all].astype(float)
	oof = {k: np.full((REPEATS, n), np.nan) for k in specs}
	bad = {k: 0 for k in specs}
	for r in range(REPEATS):
		perm = np.random.default_rng(seed0 + r).permutation(n)
		for f in np.array_split(perm, FOLDS):
			tr = np.setdiff1d(np.arange(n), f)
			for k, (cols, k2, lrn) in specs.items():
				Xtr = design(cols, k2, idx_all[tr]); Xte = design(cols, k2, idx_all[f])
				with warnings.catch_warnings():
					warnings.simplefilter("ignore")
					p, ok = (fit_predict_bb if lrn == "bb" else fit_predict_ridge)(Xtr, y[tr], Xte)
				oof[k][r, f] = p; bad[k] += int(not ok)
	return y, oof, bad


def metrics(y, oof):
	rows = {}
	for k, O in oof.items():
		mae = np.mean(np.abs(O - y), axis=1); rmse = np.sqrt(np.mean((O - y) ** 2, axis=1))
		r2 = 1 - np.sum((O - y) ** 2, axis=1) / np.sum((y - y.mean()) ** 2)
		pm = O.mean(0)
		slope, inter = np.polyfit(pm, y, 1)
		rows[k] = dict(mae=mae.mean(), mae_min=mae.min(), mae_max=mae.max(), rmse=rmse.mean(), r2=r2.mean(), cal_slope=slope, cal_int=inter,
		               citl=float(y.mean() - pm.mean()), n=len(y))
	return pd.DataFrame(rows).T


def compare(y, oof, pairs, seed):
	rng = np.random.default_rng(seed)
	n = len(y); B = rng.integers(0, n, (NBOOT, n))
	rows = []
	for a, b in pairs:
		ea = np.abs(oof[a] - y).mean(0); eb = np.abs(oof[b] - y).mean(0)
		dlt = ea - eb
		bs = dlt[B].mean(1)
		per_rep = np.mean(np.abs(oof[a] - y), axis=1) - np.mean(np.abs(oof[b] - y), axis=1)
		rows.append(dict(model=a, reference=b, d_mae=dlt.mean(), lo=np.percentile(bs, 2.5), hi=np.percentile(bs, 97.5),
		                 rep_min=per_rep.min(), rep_max=per_rep.max(), share_better=float(np.mean(per_rep < 0)), n=n))
	return pd.DataFrame(rows)


def deciles(y, oof, models):
	out = []
	for k in models:
		pm = oof[k].mean(0); q = pd.qcut(pm, 10, labels=False, duplicates="drop")
		g = pd.DataFrame({"q": q, "p": pm, "y": y}).groupby("q").mean()
		g["model"] = k; out.append(g.reset_index())
	return pd.concat(out, ignore_index=True)


def describe():
	f = P
	d = dict(users=len(f), y_median=float(f.y.median()), y_q1=float(f.y.quantile(.25)), y_q3=float(f.y.quantile(.75)), y_zero=float((f.y == 0).mean()),
	         y_ge70=float((f.y >= 70).mean()))
	for c in E2 + KSET:
		d[c + "_mean"] = float(f[c].mean()); d[c + "_median"] = float(f[c].median())
	d["k_has_n"] = int(f.k_has.sum())
	return d


def closure_compare():
	C = SP.CC.copy()
	C["closed90"] = C.d0 + D(days=H) <= END
	C["e_login"] = SP.login_count(C.index, C.d0, 0, L7)
	g = C.groupby("closed90")
	return pd.DataFrame({"n": g.size(), "age_mean": g.age.mean(), "female": g.female.mean(), "site_b": g.site_b.mean(), "e_login_median": g.e_login.median(),
	                     "reg_first": g.d0.min(), "reg_last": g.d0.max()})


def raster():
	M = np.zeros((len(USERS), H + 1), bool)
	for j, u in enumerate(USERS):
		x = SP.LGS.get(u)
		if x is None:
			continue
		k = ((x - np.datetime64(d0[j])).astype("timedelta64[D]").astype(int)); k = k[(k >= 0) & (k <= H)]
		M[j, k] = True
	order = np.lexsort((P.d0.values, -P.e_login.values))  # sorted by day 0-7 login days only (then registration date)
	return M[order], P.e_login.values[order]


if __name__ == "__main__":
	OUT.mkdir(parents=True, exist_ok=True)
	print("users", len(USERS), "checkup by day 7", int(P.k_has.sum()))
	DESC = describe(); CLOS = closure_compare()
	print({k: round(v, 3) if isinstance(v, float) else v for k, v in DESC.items()})
	specs = {k: (cols, False, "bb") for k, cols in MODELS.items()}
	specs.update({k + "r": (cols, False, "ridge") for k, cols in MODELS.items()})
	specs.update({k: (cols, k2, "ridge") for k, (cols, k2) in RIDGE_EXTRA.items()})
	idx = np.arange(len(USERS))
	y, oof, bad = run_cv(idx, specs, SEED)
	MET = metrics(y, oof); print(MET.round(3).to_string())
	print("nonconverged fits", bad)
	PAIRS = [("M1", "M0"), ("M2", "M0"), ("M3", "M2"), ("M4", "M3"), ("M3", "M0"), ("M1r", "M0r"), ("M3r", "M2r"), ("M4r", "M3r"), ("M1b", "M0r"), ("M4b", "M3r")]
	CMP = compare(y, oof, PAIRS, SEED + 99); print(CMP.round(3).to_string())
	DEC = deciles(y, oof, ["M0", "M2", "M3", "M4"])
	# subgroup: users whose checkup record had reached the service by day 7
	sub = np.where(P.k_has.values == 1)[0]
	sspecs = {k: specs[k] for k in ["M3", "M4", "M3r", "M4r", "M4b"]}
	ys, oofs, bads = run_cv(sub, sspecs, SEED + 500)
	METS = metrics(ys, oofs); CMPS = compare(ys, oofs, [("M4", "M3"), ("M4r", "M3r"), ("M4b", "M3r")], SEED + 599)
	print("subgroup", len(sub)); print(METS.round(3).to_string()); print(CMPS.round(3).to_string())
	RM, RL = raster()
	pd.to_pickle(dict(describe=DESC, closure=CLOS, metrics=MET, compare=CMP, deciles=DEC, bad=bad, sub_metrics=METS, sub_compare=CMPS, sub_bad=bads,
	                  raster=RM, raster_e=RL, y=y, oof_mean={k: v.mean(0) for k, v in oof.items()}, predictors=P[E2 + KSET + ["y"]].describe(), test=TEST),
	              OUT / f"{TAG}.pkl")
	with pd.ExcelWriter(OUT / f"{TAG}.xlsx") as xw:
		MET.to_excel(xw, sheet_name="metrics"); CMP.to_excel(xw, sheet_name="compare", index=False)
		METS.to_excel(xw, sheet_name="sub_metrics"); CMPS.to_excel(xw, sheet_name="sub_compare", index=False)
		DEC.to_excel(xw, sheet_name="deciles", index=False); CLOS.to_excel(xw, sheet_name="closure")
		pd.Series(DESC).to_excel(xw, sheet_name="describe")
	print("wrote", TAG)
