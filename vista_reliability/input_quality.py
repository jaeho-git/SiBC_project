"""Manual-record input checks (plan section 6.4).

A record is never declared wrong; it is marked ``ok``, ``suspect`` or
``invalid`` (outside the physical range) with a reason. User-level record
patterns are reported separately.
"""

from __future__ import annotations

import math

import numpy as np

from datetime import datetime

from .data import local_naive, next_batch

RANGE = {"weight": (25, 250), "sbp": (70, 250), "dbp": (40, 150), "glucose": (1.5, 35)}
FLOOR = {"weight": 0.35, "sbp": 8.6, "dbp": 6.0, "glucose": 0.42}
FIXED = {"weight": 2.0, "sbp": 40, "dbp": 25, "glucose": 2.8}


def _binom_sf(k: int, n: int, p: float) -> float:
	"""P(X >= k) for X ~ Binomial(n, p), summed in log space (stable for long histories)."""
	if k <= 0:
		return 1.0
	if k > n:
		return 0.0
	lp, lq = math.log(p), math.log1p(-p)
	terms = [
		math.lgamma(n + 1) - math.lgamma(i + 1) - math.lgamma(n - i + 1) + i * lp + (n - i) * lq for i in range(k, n + 1)
	]
	top = max(terms)
	return float(min(1.0, math.exp(top) * sum(math.exp(t - top) for t in terms)))


def _abs_min(r: dict, kind: str) -> float:
	"""Real elapsed minutes (UTC) when known, else the local day and minute (simulation)."""
	return r.get(f"{kind}_abs", r[f"{kind}_day"] * 1440 + r[f"{kind}_min"])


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
	# real order: on a DST-end day the local wall clock repeats, so sort by elapsed time
	order = sorted(records, key=lambda r: (_abs_min(r, "measured"), _abs_min(r, "entered"), r["record_id"]))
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
		# comparison sample of step 6 for the first value: the last normal record while
		# there are fewer than 5, then the last 7
		first_hist = normal[series_vals[0][0]]
		sample = first_hist[-1:] if len(first_hist) < 5 else first_hist[-7:]
		hist_n = len(sample)
		hist_med = float(np.median(sample)) if sample else None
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
		elif status == "suspect":
			# only a suspect (plausible) value can later restart the baseline
			for series, val in series_vals:
				last_suspect[series] = val
		else:
			# an out-of-range value is never a reset candidate
			for series, _ in series_vals:
				last_suspect.pop(series, None)
		results.append({
			"record_id": rec["record_id"], "item": item, "status": status, "reasons": "|".join(reasons),
			"error": rec.get("error", ""), "history_n": hist_n, "history_median": hist_med,
		})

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
	entered = sorted(((_abs_min(r, "entered"), r["measured_day"]) for r in records))
	j = 0
	for i in range(len(entered)):
		while entered[i][0] - entered[j][0] > 15:
			j += 1
		if len({m for _, m in entered[j : i + 1]}) >= 3:
			patterns["batch_entry"] = True
			break
	return results, patterns


# ----------------------------------------------------------------------------
# Running on the input format (plan 4.5 -> 4.9)
# ----------------------------------------------------------------------------

UNIT_FACTOR = {"kg": 1.0, "斤": 0.5, "mmHg": 1.0, "mmol/L": 1.0, "mg/dL": 1 / 18}
QUALITY_COLUMNS = [
	"run_id", "evaluated_at", "record_id", "user_id", "item", "normalized_value_1", "normalized_value_2",
	"status", "reasons", "history_n", "history_median", "user_patterns",
]


def _latest_all(ds, as_of) -> dict[str, object]:
	"""Latest version per record among the versions arrived at ``as_of`` (plan 4.5).

	Order: ``order_at`` (edit time), then arrival. On a full tie an invalid
	version wins, so a bad copy can only block a record, never free it.
	"""
	latest: dict[str, object] = {}
	for v in ds.manual:
		if v.available > as_of or v.user_id not in ds.users:
			continue
		cur = latest.get(v.record_id)
		if cur is None or (v.order_at, v.available, not v.valid) > (cur.order_at, cur.available, not cur.valid):
			latest[v.record_id] = v
	return latest


def _usable(v, as_of) -> bool:
	return v.valid and (v.bad_from is None or v.bad_from > as_of)


def _latest_versions(ds, as_of) -> dict[str, object]:
	"""Usable latest versions. A record whose latest version is invalid or in
	conflict at ``as_of`` is left out; no older version is used."""
	return {rid: v for rid, v in _latest_all(ds, as_of).items() if _usable(v, as_of)}


def _owners(ds) -> dict[str, str]:
	"""Owner of each record: the known user of its earliest-arriving version.

	A later version may point to another user (``version_identity_changed``);
	the record and its ``unusable`` row stay with the original owner.
	"""
	owner: dict[str, tuple] = {}
	for v in ds.manual:
		if v.user_id in ds.users:
			cand = (v.available, v.user_id)
			if v.record_id not in owner or cand < owner[v.record_id]:
				owner[v.record_id] = cand
	return {rid: uid for rid, (_, uid) in owner.items()}


def _judge(ds, as_of, user_ids) -> tuple[dict[str, dict], dict[str, str]]:
	"""State of every arrived record of ``user_ids`` at ``as_of``.

	Returns (record_id -> output fields incl. ``_used``, user_id -> pattern flags).
	A record whose latest version is unusable gets status ``unusable``.
	"""
	latest = _latest_all(ds, as_of)
	owners = _owners(ds)
	per_user: dict[str, list[dict]] = {}
	state: dict[str, dict] = {}
	for rid, rec in latest.items():
		uid = owners.get(rid)
		if uid not in user_ids:
			continue
		if not _usable(rec, as_of) or rec.user_id != uid:
			state[rid] = {
				"record_id": rid, "user_id": uid, "item": rec.item, "normalized_value_1": None,
				"normalized_value_2": None, "status": "unusable", "reasons": "format_issue", "history_n": None,
				"history_median": None, "_used": rec.available,
			}
			continue
		zone = ds.users[rec.user_id].zone
		m, e = local_naive(rec.measured_at, zone), local_naive(rec.entered_at, zone)
		f = UNIT_FACTOR[rec.unit]
		per_user.setdefault(rec.user_id, []).append({
			# full precision for the checks; rounding is for output only
			"record_id": rid, "item": rec.item, "value_1": rec.value_1 * f,
			"value_2": None if rec.value_2 is None else rec.value_2 * f,
			"measured_day": m.date().toordinal(), "measured_min": m.hour * 60 + m.minute + m.second / 60,
			"entered_day": e.date().toordinal(), "entered_min": e.hour * 60 + e.minute + e.second / 60,
			"measured_abs": rec.measured_at.timestamp() / 60, "entered_abs": rec.entered_at.timestamp() / 60,
		})
	flags_by_user: dict[str, str] = {}
	for uid, recs in per_user.items():
		results, patterns = check_user_records(recs)
		flags_by_user[uid] = "|".join(k for k, v in patterns.items() if v)
		used = max(latest[r["record_id"]].available for r in recs)
		values = {r["record_id"]: r for r in recs}
		for res in results:
			rid = res["record_id"]
			state[rid] = {
				"record_id": rid, "user_id": uid, "item": res["item"],
				"normalized_value_1": round(values[rid]["value_1"], 3),
				"normalized_value_2": None if values[rid]["value_2"] is None else round(values[rid]["value_2"], 3),
				"status": res["status"], "reasons": res["reasons"], "history_n": res["history_n"],
				"history_median": None if res["history_median"] is None else round(res["history_median"], 3),
				"_used": used,
			}
	return state, flags_by_user


def _changed_users(ds, since, as_of, user_ids) -> set[str]:
	"""Users with a manual version arriving, or turning unusable, in (since, as_of]."""
	owners = _owners(ds)
	out = set()
	for v in ds.manual:
		uid = owners.get(v.record_id)
		if uid in user_ids and (since < v.available <= as_of or (v.bad_from is not None and since < v.bad_from <= as_of)):
			out.add(uid)
	return out


def run_input_quality(ds, run_id: str, as_of, since=None, user_ids=None) -> tuple[list[dict], list[dict], dict]:
	"""One batch of the input-quality check at ``as_of``.

	Every usable record arrived at ``as_of`` is checked in measured-time order
	with the history rule of 6.4. Without ``since`` a row is written for every
	record. With ``since`` a row is written for every record whose result
	differs from the result at ``since``: new records, and earlier records that
	a late record or a new format problem changed (``unusable`` when the record
	can no longer be used). The latest row per record is its valid result.
	The audit maps each output row to the latest arrival time of the data used.
	"""
	scope = set(ds.users) if user_ids is None else set(user_ids)
	if since is not None:
		scope = _changed_users(ds, since, as_of, scope)
	cur, flags = _judge(ds, as_of, scope)
	prev, prev_flags = _judge(ds, since, scope) if since is not None else ({}, {})
	keys = ("status", "reasons", "history_n", "history_median", "normalized_value_1", "normalized_value_2", "item")
	rows: list[dict] = []
	audit: dict = {}
	touched: set[str] = set()
	for rid in sorted(cur, key=lambda r: (cur[r]["user_id"], r)):
		st = cur[rid]
		old = prev.get(rid)
		if old is not None and all(old[k] == st[k] for k in keys):
			continue
		row = {k: v for k, v in st.items() if k != "_used"}
		row.update(run_id=run_id, evaluated_at=as_of.isoformat(), user_patterns=flags.get(st["user_id"], ""))
		rows.append(row)
		audit[(rid, as_of.isoformat())] = st["_used"]
		touched.add(st["user_id"])
	# a user's patterns can change (or clear) without any record result changing
	if since is not None:
		touched |= {uid for uid in scope if flags.get(uid, "") != prev_flags.get(uid, "")}
	pattern_rows = [
		{"run_id": run_id, "evaluated_at": as_of.isoformat(), "user_id": uid, "user_patterns": flags.get(uid, "")}
		for uid in sorted(touched)
	]
	return rows, pattern_rows, audit


def replay_input_quality(ds, run_id: str, until) -> tuple[list[dict], list[dict], dict]:
	"""Daily batches at each user's local 06:00, from the first arrival up to ``until``.

	Users are grouped by time zone; each group has its own batch times, so a
	user in another zone never moves the judgment time of this one.
	"""
	by_zone: dict[str, set[str]] = {}
	for uid, u in ds.users.items():
		by_zone.setdefault(u.zone.key, set()).add(uid)
	rows: list[dict] = []
	patterns: list[dict] = []
	audit: dict = {}
	for _, uids in sorted(by_zone.items()):
		zone = ds.users[next(iter(uids))].zone
		# arrivals, and the moments a record turns unusable (conflict, identity change)
		owners = _owners(ds)
		mine = [v for v in ds.manual if owners.get(v.record_id) in uids]
		batches = sorted(
			{next_batch(v.available, zone) for v in mine}
			| {next_batch(v.bad_from, zone) for v in mine if v.bad_from is not None}
		)
		prev = None
		for b in batches:
			if b > until:
				break
			r, p, a = run_input_quality(ds, run_id, b, since=prev, user_ids=uids)
			rows += r
			patterns += p
			audit.update(a)
			prev = b
	rows.sort(key=lambda x: (datetime.fromisoformat(x["evaluated_at"]), x["record_id"]))
	patterns.sort(key=lambda x: (datetime.fromisoformat(x["evaluated_at"]), x["user_id"]))
	return rows, patterns, audit
