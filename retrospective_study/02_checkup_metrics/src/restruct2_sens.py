# -*- coding: utf-8 -*-
"""Study 02 prediction analysis: post hoc sensitivity analysis added after review (not in the hashed plan).

The arrival of wearable data by day 7 was inferred from step records and logins, not from first-receipt timestamps, so
models 3 and 4 are refitted without that predictor (beta-binomial and ridge, the same 20 x 5-fold splits as
restruct2.py). Also writes the descriptive statistics of Table 1 and the number of prediction-cohort users who withdrew
on days 29-90 (the common cohort excludes withdrawal through day 28).

Run from retrospective_study/ after restruct2.py:  python3 02_checkup_metrics/src/restruct2_sens.py
Writes restruct_02_sens.pkl and restruct_02_sens.xlsx to 02_checkup_metrics/01_Results/analysis/. Prints aggregates only.
"""
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path.cwd()
sys.path.insert(0, str(ROOT / "02_checkup_metrics/src")); sys.path.insert(0, str(ROOT / "00_common/src"))
_argv = sys.argv; sys.argv = [sys.argv[0]]
import restruct2 as R  # noqa: E402
sys.argv = _argv

E2W = [c for c in R.E2 if c != "e_wear"]
SPECS = {"M2": (R.BSET + R.E1, False, "bb"), "M3": (R.BSET + R.E2, False, "bb"), "M3nw": (R.BSET + E2W, False, "bb"),
         "M4nw": (R.BSET + E2W + R.KSET, False, "bb"),
         "M2r": (R.BSET + R.E1, False, "ridge"), "M3r": (R.BSET + R.E2, False, "ridge"), "M3nwr": (R.BSET + E2W, False, "ridge"),
         "M4nwr": (R.BSET + E2W + R.KSET, False, "ridge")}
PAIRS = [("M3nw", "M2"), ("M4nw", "M3nw"), ("M3", "M3nw"), ("M3nwr", "M2r"), ("M4nwr", "M3nwr"), ("M3r", "M3nwr")]


def table1():
	P = R.P
	def iqr(x):
		return f"{np.median(x):.0f} ({np.percentile(x, 25):.0f}-{np.percentile(x, 75):.0f})"
	k = P[P.k_has == 1]
	q = P.d0.dt.to_period("Q").astype(str).value_counts().sort_index()
	rows = {"n": len(P), "age_mean": round(P.age.mean(), 1), "age_sd": round(P.age.std(), 1), "women_n": int(P.female.sum()), "site_b_n": int(P.site_b.sum()),
	        **{f"quarter_{a}": int(b) for a, b in q.items()},
	        "e_login_median_iqr": iqr(P.e_login), "e_action_ge1_n": int((P.e_action > 0).sum()), "e_resp_ge1_n": int((P.e_resp > 0).sum()),
	        "e_life_n": int(P.e_life.sum()), "e_irs_n": int(P.e_irs.sum()), "e_wear_n": int(P.e_wear.sum()), "k_has_n": int(P.k_has.sum()),
	        "k_meas_median_iqr_among_k": iqr(k.k_meas), "k_out_median_iqr_among_k": iqr(k.k_out), "y_median_iqr": iqr(P.y),
	        "y_zero_n": int((P.y == 0).sum()), "y_ge70_n": int((P.y >= 70).sum())}
	wdd = pd.to_datetime(R.SP.CC.loc[R.USERS, "wdd"], errors="coerce")
	k_ = (wdd - R.P.d0).dt.days
	rows["withdrew_day29_90_n"] = int(((k_ >= 29) & (k_ <= 90)).sum())
	rows["withdrew_after_day90_n"] = int((k_ > 90).sum())
	return pd.Series(rows)


if __name__ == "__main__":
	T1 = table1(); print(T1.to_string())
	idx = np.arange(len(R.USERS))
	y, oof, bad = R.run_cv(idx, SPECS, R.SEED)  # same seeds as restruct2.py, so the same splits
	MET = R.metrics(y, oof); CMP = R.compare(y, oof, PAIRS, R.SEED + 199)
	print(MET.round(3).to_string()); print(CMP.round(3).to_string()); print("nonconverged", bad)
	ref = pd.read_pickle(R.OUT / "restruct_02.pkl")["metrics"]
	for k in ["M2", "M3", "M2r", "M3r"]:
		if not np.isclose(MET.loc[k, "mae"], ref.loc[k, "mae"], atol=1e-9):
			raise SystemExit(f"{k} does not reproduce restruct2.py")
	print("M2, M3 reproduce restruct2.py")
	pd.to_pickle(dict(table1=T1, metrics=MET, compare=CMP, bad=bad), R.OUT / "restruct_02_sens.pkl")
	with pd.ExcelWriter(R.OUT / "restruct_02_sens.xlsx") as xw:
		MET.to_excel(xw, sheet_name="metrics"); CMP.to_excel(xw, sheet_name="compare", index=False); T1.to_excel(xw, sheet_name="table1")
	print("wrote restruct_02_sens")
