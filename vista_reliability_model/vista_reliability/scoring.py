"""Draft walk-type scoring for app-synced step snapshots (SiBC-like formula).

This is the draft rule used by the sample-size simulation. It keeps the SiBC
constants and replaces the hourly/daily step comparison with a comparison over
a snapshot bracket:

- fixed window [ws, we]: t1 = last snapshot at or before ws (or midnight),
  t2 = first snapshot at or after we on the same day;
- no window (any time of day): t1 = midnight, t2 = the end of the evidence;
- a same-day answer opens the app, so it is itself a snapshot. When the answer
  is after the window end, the bracket ends at or before the answer.

Today's value is the step increase over [t1, t2]. The baseline is the same
increase on the user's earlier days, read from each earlier day's own snapshot
values (linear between snapshots, starting from 0 at midnight). An earlier day
counts only if its last snapshot is at or after t2. Days on or after the target
day never enter the baseline.

Judgment time: a target day is judged in the batch after the next day's 06:00
cut-off, or when a late answer arrives. User-history features (earlier answers)
only use answers entered before that judgment time.
"""

from __future__ import annotations

import numpy as np

from .persona import UserSim

TIGHT_EXTRA_MIN = 60.0
CUTOFF_MIN = 360.0  # next day 06:00


def _value_at(times: np.ndarray, values: np.ndarray, t: np.ndarray) -> np.ndarray:
	"""Cumulative steps at times t (t must not pass the last snapshot)."""
	return np.interp(t, np.r_[0.0, times], np.r_[0.0, values])


def baseline_tier(valid_days: np.ndarray, d: int) -> tuple[str, float]:
	n14 = int(np.sum(valid_days >= d - 14))
	n7 = int(np.sum(valid_days >= d - 7))
	n_all = len(valid_days)
	if n14 >= 10:
		return "good_14d", 1.00
	if n7 >= 5:
		return "moderate_7d", 0.88
	if n_all >= 5:
		return "user_history_distribution", 0.82
	if n_all >= 2:
		return "weak_user_history", 0.62
	return "unavailable", 0.30


def _bracket(user: UserSim, row: dict) -> tuple | None:
	"""Return (t1, v1, t2, v2, tight, pre) or None when there is no evidence."""
	d = row["day"]
	times = user.snap_times[d]
	values = user.snap_values[d]
	lag = row["answer_lag"]
	ans_time = row["answer_time"]
	eps = 1e-6
	if row["window"] is not None:
		ws, we = row["window"]
		before = times <= ws + eps
		t1 = float(times[before][-1]) if before.any() else 0.0
		v1 = float(values[before][-1]) if before.any() else 0.0
		after = times >= we - eps
		if not after.any():
			return None
		t2 = float(times[after][0])
		v2 = float(values[after][0])
		tight = (t2 - t1) <= (we - ws) + TIGHT_EXTRA_MIN + eps
		pre = 1.0 if (lag != 0 or ans_time >= t2 - eps) else 0.65
		return t1, v1, t2, v2, bool(tight), pre
	if not len(times):
		return None
	if lag == 0:
		upto = times <= ans_time + eps
		if not upto.any():
			return None
		return 0.0, 0.0, float(times[upto][-1]), float(values[upto][-1]), False, 1.0
	return 0.0, 0.0, float(times[-1]), float(values[-1]), False, 1.0


def score_user(user: UserSim, days_limit: int | None = None) -> list[dict]:
	"""Score every answered walk-type answer of one user.

	With ``days_limit`` only target days before the limit whose answer arrived
	by the limit's cut-off are kept (the data a collection of that length has).
	"""
	out: list[dict] = []
	for row in user.walk:
		d = row["day"]
		if not row["answered"]:
			continue
		entry_abs = (d + row["answer_lag"]) * 1440 + row["answer_time"]
		judge_abs = max((d + 1) * 1440 + CUTOFF_MIN, entry_abs)
		if days_limit is not None and (d >= days_limit or judge_abs > days_limit * 1440 + CUTOFF_MIN):
			continue
		res = {
			"user_id": user.user_id,
			"day": d,
			"did": row["did"],
			"answer": row["answer"],
			"answer_lag": row["answer_lag"],
			"has_window": row["window"] is not None,
			"entry_abs": entry_abs,
			"judge_abs": judge_abs,
		}
		out.append(res)
		br = _bracket(user, row)
		if br is None:
			res.update(label="recheck", reason="no_evidence", scored=False)
			continue
		t1, v1, t2, v2, tight, pre = br
		today = v2 - v1
		base_list = []
		valid_days = []
		for p in range(d):
			tp = user.snap_times[p]
			if len(tp) and tp[-1] >= t2 - 1e-6:
				vals = _value_at(tp, user.snap_values[p], np.array([t1, t2]))
				base_list.append(vals[1] - vals[0])
				valid_days.append(p)
		base = np.array(base_list, dtype=float)
		finite = np.isfinite(base)
		base = base[finite]
		tier, bf = baseline_tier(np.array(valid_days, dtype=int)[finite], d)
		res.update(
			t1=t1, t2=t2, bracket_min=t2 - t1, tight=tight, today=today,
			n_base=len(base), tier=tier, pre=pre,
		)
		if tier == "unavailable" or not len(base):
			res.update(label="recheck", reason="baseline_unavailable", scored=False)
			continue
		med = float(np.median(base))
		pct_raw = float(np.mean(base <= today))
		pct = float(np.clip((pct_raw - 0.50) / 0.35, 0, 1))
		ratio = float(np.clip((today / med - 0.8) / 0.7, 0, 1)) if med > 0 else (1.0 if today > 0 else 0.0)
		abs_s = float(np.clip(today / 1000.0, 0, 1)) if tight else 0.0
		ci = max(pct, ratio, abs_s)
		strength = 0.40 * 1.0 + 0.60 * ci
		align = 0.18 if tight else 0.10
		lag = row["answer_lag"]
		timing = 1.0 if lag == 0 else (0.92 if lag == 1 else 0.78)
		rel = float(np.clip((0.22 + 0.55 * strength + 0.13 * ci + align) * timing * 1.0 * pre, 0, 1))
		conf = 0.10 + 0.60 * strength + 0.15 * bf + 0.08 * timing + 0.04 * 1.0 + 0.03 * pre
		res.update(
			pct_raw=pct_raw, median_base=med, pct=pct, ratio=ratio, abs_score=abs_s, change_index=ci,
			strength=strength, reliability=rel, confidence=conf, scored=True,
			abs_saturated=bool(tight and abs_s >= 1.0 and max(pct, ratio) < 1.0),
		)
		if not row["answer"] and strength >= 0.55:
			res.update(reliability=0.25 - 0.10 * strength, label="recheck", reason="n_contradicted")
		elif rel >= 0.58 and conf >= 0.38:
			res.update(label="use_with_caution", reason="step_only_walk_supported" if row["answer"] else "n_not_contradicted")
		else:
			res.update(label="recheck", reason="low_support")
	_add_history_features(out)
	return out


def _add_history_features(rows: list[dict]) -> None:
	"""User-history features from answers entered before each judgment time."""
	for cur in rows:
		prior = [r for r in rows if r is not cur and r["entry_abs"] < cur["judge_abs"]]
		cur["prior_n_answers"] = len(prior)
		cur["prior_y_rate"] = float(np.mean([bool(r["answer"]) for r in prior])) if prior else np.nan
		pcts = [r["pct_raw"] for r in prior if r.get("scored") and r["answer"] and r["judge_abs"] <= cur["judge_abs"]]
		cur["prior_pct_y"] = float(np.mean(pcts)) if pcts else np.nan
