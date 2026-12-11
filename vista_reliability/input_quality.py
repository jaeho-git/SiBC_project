"""Manual-record input checks (plan section 6.4).

A record is never declared wrong; it is marked ``ok``, ``suspect`` or
``invalid`` (outside the physical range) with a reason. User-level record
patterns are reported separately.
"""

from __future__ import annotations

import math

import numpy as np

RANGE = {"weight": (25, 250), "sbp": (70, 250), "dbp": (40, 150), "glucose": (1.5, 35)}
FLOOR = {"weight": 0.35, "sbp": 8.6, "dbp": 6.0, "glucose": 0.42}
FIXED = {"weight": 2.0, "sbp": 40, "dbp": 25, "glucose": 2.8}


def _binom_sf(k: int, n: int, p: float) -> float:
	"""P(X >= k) for X ~ Binomial(n, p)."""
	return float(sum(math.comb(n, i) * p**i * (1 - p) ** (n - i) for i in range(k, n + 1)))


def _history_check(series: str, value: float, history: list[float]) -> tuple[str | None, float]:
	"""Return (flag, allowed width) against the user's recent normal records."""
	if not history:
		return None, float("inf")
	if len(history) < 5:
		tol = FIXED[series]
		return ("history_jump" if abs(value - history[-1]) > tol else None), tol
	recent = np.array(history[-7:])
	med = float(np.median(recent))
	mad = float(np.median(np.abs(recent - med)))
	tol = 4 * max(1.4826 * mad, FLOOR[series])
	return ("history_jump" if abs(value - med) > tol else None), tol


def check_user_records(records: list[dict]) -> tuple[list[dict], dict]:
	"""Check one user's records in measured-time order.

	Returns per-record results and user-level pattern flags.
	"""
	order = sorted(records, key=lambda r: (r["measured_day"], r["measured_min"], r["entered_day"], r["entered_min"], r["record_id"]))
	normal: dict[str, list[float]] = {"weight": [], "sbp": [], "dbp": [], "glucose": []}
	last_suspect: dict[str, float] = {}
	results: list[dict] = []
	for rec in order:
		item = rec["item"]
		v1, v2 = rec["value_1"], rec["value_2"]
		reasons: list[str] = []
		status = "ok"
		series_vals = [("sbp", v1), ("dbp", v2)] if item == "bp" else [(item, v1)]
		pending_reset: dict[str, float] = {}
		# 2. consistency
		if item == "bp" and v1 is not None and v2 is not None and v1 <= v2:
			reasons.append("sbp_le_dbp")
		for series, val in series_vals:
			hist = normal[series]
			med = float(np.median(hist[-7:])) if hist else None
			# 3. unit confusion
			if series == "glucose" and val > 35 and 1.5 <= val / 18 <= 35:
				reasons.append("glucose_mgdl_suspect")
			if series == "weight" and med and 1.85 <= val / med <= 2.15:
				reasons.append("weight_jin_suspect")
			# 4. digit shift
			if med and (8 <= val / med <= 12 or 0.08 <= val / med <= 0.125):
				reasons.append("digit_suspect")
			# 5. range
			lo, hi = RANGE[series]
			if not (lo <= val <= hi):
				status = "invalid"
				reasons.append(f"{series}_out_of_range")
			# 6. history
			if not reasons:
				jump, tol = _history_check(series, val, hist)
				if jump:
					prev = last_suspect.get(series)
					# a value close to the previous suspect value is a real change: restart the baseline
					if prev is not None and abs(val - prev) <= tol / 2:
						pending_reset[series] = prev  # applied only if the whole record is normal
					else:
						reasons.append(f"{series}_{jump}")
		if reasons and status != "invalid":
			status = "suspect"
		if status == "ok":
			for series, prev in pending_reset.items():
				normal[series] = [prev]
			for series, val in series_vals:
				normal[series].append(val)
				last_suspect.pop(series, None)
		else:
			for series, val in series_vals:
				last_suspect[series] = val
		results.append({"record_id": rec["record_id"], "item": item, "status": status, "reasons": "|".join(reasons), "error": rec["error"]})

	# user-level patterns over the full period (the simulation runs one batch at the end)
	patterns = {"same_value_repeat": False, "digit_0_5": False, "batch_entry": False}
	for item, need in (("bp", 3), ("weight", 4)):
		vals = [(r["value_1"], r["value_2"]) for r in order if r["item"] == item]
		run = 1
		for a, b in zip(vals, vals[1:]):
			run = run + 1 if a == b else 1
			if run >= need:
				patterns["same_value_repeat"] = True
				break
	bp_digits = [int(v) % 10 for r in order if r["item"] == "bp" for v in (r["value_1"], r["value_2"]) if v is not None and float(v).is_integer()]
	if len(bp_digits) >= 10:
		k = sum(1 for x in bp_digits if x in (0, 5))
		patterns["digit_0_5"] = _binom_sf(k, len(bp_digits), 0.2) < 0.001
	entered = sorted(((r["entered_day"] * 1440 + r["entered_min"], r["measured_day"]) for r in records))
	j = 0
	for i in range(len(entered)):
		while entered[i][0] - entered[j][0] > 15:
			j += 1
		if len({m for _, m in entered[j : i + 1]}) >= 3:
			patterns["batch_entry"] = True
			break
	return results, patterns
