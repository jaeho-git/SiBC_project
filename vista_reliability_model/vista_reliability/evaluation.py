"""Persona evaluation of the V1 model (plan sections 7.2 and 9).

Three models are judged on the same persona data and the same answers:

- ``V1``: the model in ``model.py`` (latest row per assignment of a replay).
- ``V0``: SiBC as it was, with the defects of plan 2.2 (1)-(4) put back:
  whole-day baseline values against today's bracket value, every other day
  (also later days) in the baseline with tiers counted from the answer date,
  the absolute score on every window, an N contradiction at evidence strength
  0.55, and the final label taken from the decision-confidence band. It is a
  re-implementation of those behaviours on the VISTA snapshot data, kept only
  as a comparison point.
- ``R``: the simple reference rule of plan 9.1.

V0 and R are judged at the same batch time as the V1 row they are compared
with, on the same comparison bracket. Truth files are read only here, never by
the model.
"""

from __future__ import annotations

import csv
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import numpy as np

from . import summary
from .baseline import build_baseline, day_view
from .data import Dataset, local_naive, minutes_from_midnight
from .model import EVIDENCE_FULFILMENT, LATE_TIMING, TIMING, _index
from .windows import bracket

USABLE = {"use", "use_with_caution"}
R_DAYS, R_MIN_DAYS, R_HIGH, R_LOW, R_TIGHT_STEPS = 28, 5, 0.6, 0.3, 800
V0_N_STRENGTH = 0.55


# ---------------------------------------------------------------- truth


def load_truth(folder: Path) -> tuple[dict[str, dict], dict[str, dict], dict[str, dict]]:
	"""(assignment truth, persona users, manual-record truth) keyed by id."""
	def read(name: str, key: str) -> dict[str, dict]:
		with (folder / name).open(encoding="utf-8-sig", newline="") as handle:
			return {r[key]: r for r in csv.DictReader(handle)}

	return (
		read("persona_truth.csv", "routine_activity_id"),
		read("persona_users.csv", "user_id"),
		read("persona_manual_truth.csv", "record_id"),
	)


# ---------------------------------------------------------------- V0 and R


@dataclass
class VariantResult:
	label: str  # final decision
	score: float | None  # V0: reliability score, R: rank
	scored: bool


def _prep(a, ds: Dataset, idx, as_of: datetime):
	user = ds.users[a.user_id]
	zone = user.zone
	d = a.assigned_date
	lag = (local_naive(a.answered_at, zone).date() - d).days
	same_day = lag <= 0
	ans_min = minutes_from_midnight(a.answered_at, d, zone)
	window = None
	if a.window_start is not None and a.window_end is not None:
		window = (minutes_from_midnight(a.window_start, d, zone), minutes_from_midnight(a.window_end, d, zone))
	user_days = idx.days.get(a.user_id, {})
	day = user_days.get(d)
	times, steps, _ = day_view(day, as_of, user.enrolled_at) if day is not None else (np.array([]), np.array([]), None)
	br = bracket(times, steps, window, same_day, ans_min if same_day else None)
	return user, zone, d, lag, user_days, br


def score_r(a, ds: Dataset, idx, as_of: datetime) -> VariantResult:
	"""Plan 9.1 reference rule."""
	user, zone, d, _, user_days, br = _prep(a, ds, idx, as_of)
	if br.status != "observed":
		return VariantResult("context_only", None, False)
	enrolled_date = local_naive(user.enrolled_at, zone).date() if user.enrolled_at else None
	base = build_baseline(user_days, d, br.t1, br.t2, as_of, user.enrolled_at, enrolled_date, zone)
	keep = np.array([(d - x).days <= R_DAYS for x in base.days], dtype=bool)
	values = base.values[keep] if len(base.values) else base.values
	if len(values) < R_MIN_DAYS:
		return VariantResult("context_only", None, False)
	today = br.today
	rank = float(np.mean(values < today))
	if a.answer_value != "Y":
		return VariantResult("context_only", rank, True)
	if rank >= R_HIGH and (not br.tight or today >= R_TIGHT_STEPS):
		return VariantResult("use_with_caution", rank, True)
	if rank <= R_LOW:
		return VariantResult("recheck", rank, True)
	return VariantResult("context_only", rank, True)


def _v0_baseline(user_days, d, as_of, enrolled_at, answer_date):
	"""SiBC defect (4): the distribution is every day with data except the target day (later
	days too). The tier windows are the 14 and 7 days before the answer date and may contain
	the target day; an empty window falls back to the whole history before the answer date."""
	days, values, seen = [], [], []
	for x in sorted(user_days):
		times, steps, _ = day_view(user_days[x], as_of, enrolled_at)
		if not len(times):
			continue
		seen.append(x)
		if x != d:
			days.append(x)
			values.append(float(steps[-1]))
	gaps = [(answer_date - x).days for x in seen]
	before = sum(1 for g in gaps if g >= 1)
	n14 = sum(1 for g in gaps if 1 <= g <= 14) or before
	n7 = sum(1 for g in gaps if 1 <= g <= 7) or before
	n_all = len(days)
	if n14 >= 10:
		tier = ("good_14d", 1.00)
	elif n7 >= 5:
		tier = ("moderate_7d", 0.88)
	elif n_all >= 5:  # an empty recent window falls back to the whole history
		tier = ("user_history_distribution", 0.82)
	elif n_all >= 2:
		tier = ("weak_user_history", 0.62)
	else:
		tier = ("unavailable", 0.30)
	return np.array(values, dtype=float), tier


def _sibc_final(row: dict) -> str:
	band, qa, eligible = row["decision_confidence_band"], row["qa_grade"], row["score_eligible_yn"] == "Y"
	if not eligible:
		return "recheck"
	if band == "high" and qa in ("high", "medium"):
		return "use"
	if band == "moderate":
		return "use_with_caution"
	if band == "low":
		return "recheck"
	return "do_not_use"


def score_v0(a, ds: Dataset, idx, as_of: datetime, active: set[str]) -> VariantResult:
	user, zone, d, lag, user_days, br = _prep(a, ds, idx, as_of)
	timing = TIMING.get(max(lag, 0), LATE_TIMING)
	row = {
		"target_domain": a.domain, "available_evidence_roles": "", "missing_evidence_roles": "step",
		"score_eligible_yn": "N", "time_alignment_quality": "no_evidence", "evidence_strength_score": 0.0,
		"reliability_score": None, "confidence": None, "unreliability_score": None, "anomaly_score": None,
		"scoring_label": "recheck", "decision_basis": "rule", "reason_code": "",
	}
	if br.status != "observed":
		summary.add_summary(row, active)
		return VariantResult("recheck", None, False)
	answer_date = local_naive(a.answered_at, zone).date()
	values, (tier, factor) = _v0_baseline(user_days, d, as_of, user.enrolled_at, answer_date)
	if tier == "unavailable":
		return VariantResult("recheck", None, False)
	today = br.today
	med = float(np.median(values))
	rank_raw = float(np.mean(values <= today))
	pct = float(np.clip((rank_raw - 0.50) / 0.35, 0, 1))
	ratio = float(np.clip((today / med - 0.8) / 0.7, 0, 1)) if med > 0 else (1.0 if today > 0 else 0.0)
	abs_s = float(np.clip(today / 1000.0, 0, 1))  # defect (2): on every window, whole day included
	ci = max(pct, ratio, abs_s)
	strength = 0.40 * EVIDENCE_FULFILMENT + 0.60 * ci
	align = 0.18 if br.tight else 0.10
	rel = float(np.clip((0.22 + 0.55 * strength + 0.13 * ci + align) * timing * br.window_factor * br.pre_factor, 0, 1))
	conf = float(np.clip(0.10 + 0.60 * strength + 0.15 * factor + 0.08 * timing + 0.04 * br.window_factor + 0.03 * br.pre_factor, 0, 1))
	contradicted = a.answer_value == "N" and strength >= V0_N_STRENGTH
	if contradicted:
		rel_out, unrel = 0.25 - 0.10 * strength, 0.70 + 0.25 * strength
	else:
		rel_out, unrel = rel, 1 - rel
	row.update(
		available_evidence_roles="step", missing_evidence_roles="", score_eligible_yn="Y",
		time_alignment_quality="exact_window" if br.tight else "same_day_only", evidence_strength_score=strength,
		reliability_score=rel_out, confidence=conf, unreliability_score=float(np.clip(unrel, 0, 1)),
		anomaly_score=float(np.clip(1 - rel_out, 0, 1)), decision_basis="score",
	)
	summary.add_summary(row, active)
	return VariantResult(_sibc_final(row), rel_out, True)


# ---------------------------------------------------------------- evaluation table


def _f(x) -> float | None:
	"""A score read from a result file or a row: '' and None are 'no value'."""
	return None if x is None or x == "" else float(x)


def evaluation_rows(ds: Dataset, v1_latest: list[dict], truth: dict, users: dict, active: set[str]) -> list[dict]:
	"""One row per answered exercise assignment with the three models side by side.

	Measurement-rule rows (plan 6.3) are kept from every domain and flagged ``measure``;
	``model_metrics`` reports them apart so they never enter the walking metrics."""
	idx = _index(ds)
	by_id = {a.routine_activity_id: a for a in ds.assignments}
	out = []
	for r in v1_latest:
		a = by_id.get(r["routine_activity_id"])
		measure = r["behavior_type"] == "measure"
		if a is None or (r["target_domain"] != "exercise" and not measure) or r["completion_answer_parsed"] not in ("Y", "N"):
			continue
		t = truth.get(a.routine_activity_id, {})
		u = users.get(a.user_id, {})
		walk = r["step_granularity"] == "snapshot"  # reached the step scoring of V1
		as_of = datetime.fromisoformat(r["evaluated_at"])
		if walk:
			v0 = score_v0(a, ds, idx, as_of, active)
			rr = score_r(a, ds, idx, as_of)
		else:
			v0 = rr = VariantResult("context_only", None, False)
		did = t.get("did_true", "")
		out.append({
			"routine_activity_id": a.routine_activity_id, "user_id": a.user_id,
			"answer": r["completion_answer_parsed"], "did": did, "correct": r["completion_answer_parsed"] == did,
			"walk": walk, "measure": measure, "answer_type": u.get("answer_type", ""), "app_open_type": u.get("app_open_type", ""),
			"phone_carry_type": u.get("phone_carry_type", ""),
			"v1_label": r["final_decision"], "v1_score": _f(r["reliability_score"]), "v1_scored": r["score_eligible_yn"] == "Y",
			"v1_reason": r["reason_code"], "v1_conf": _f(r["confidence"]), "v1_tight": r["tight_window_yn"] == "Y",
			"v1_change": _f(r["change_index"]), "v1_rank": _f(r["baseline_rank"]), "v1_today": _f(r["today_steps"]),
			"v1_median": _f(r["baseline_median_steps"]), "v1_evidence": r["evidence_status"],
			"v1_baseline": r["baseline_quality_label"],
			"v0_label": v0.label, "v0_score": v0.score, "v0_scored": v0.scored,
			"r_label": rr.label, "r_score": rr.score, "r_scored": rr.scored,
		})
	return out


# ---------------------------------------------------------------- metrics


def _div(a: float, b: float) -> float | None:
	return a / b if b else None


def auc(pos: np.ndarray, neg: np.ndarray) -> float | None:
	"""Probability that a random positive scores above a random negative (ties count half)."""
	if not len(pos) or not len(neg):
		return None
	allv = np.r_[pos, neg]
	order = allv.argsort(kind="mergesort")
	ranks = np.empty(len(allv))
	sorted_v = allv[order]
	i = 0
	while i < len(allv):  # average ranks for ties
		j = i
		while j + 1 < len(allv) and sorted_v[j + 1] == sorted_v[i]:
			j += 1
		ranks[order[i:j + 1]] = (i + j) / 2 + 1
		i = j + 1
	return float((ranks[: len(pos)].sum() - len(pos) * (len(pos) + 1) / 2) / (len(pos) * len(neg)))


def cluster_bootstrap(rows: list[dict], stat, n: int = 1000, seed: int = 7) -> tuple[float | None, float | None]:
	"""95% interval of ``stat(rows)``, resampling users (answers of one user move together)."""
	by_user: dict[str, list[dict]] = defaultdict(list)
	for r in rows:
		by_user[r["user_id"]].append(r)
	uids = sorted(by_user)
	if not uids:
		return None, None
	rng = np.random.default_rng(seed)
	vals = []
	for _ in range(n):
		pick = rng.integers(0, len(uids), len(uids))
		sample = [r for k in pick for r in by_user[uids[k]]]
		v = stat(sample)
		if v is not None:
			vals.append(v)
	if len(vals) < n // 2:
		return None, None
	return float(np.percentile(vals, 2.5)), float(np.percentile(vals, 97.5))


def walk_y_auc(rows: list[dict], score_key: str, both: tuple[str, ...]) -> float | None:
	"""AUC on walk-type Y answers that every model in ``both`` scored (plan 7.2)."""
	sel = [r for r in rows if r["walk"] and r["answer"] == "Y" and all(r[f"{m}_scored"] for m in both)]
	pos = np.array([float(r[score_key]) for r in sel if r["did"] == "Y"])
	neg = np.array([float(r[score_key]) for r in sel if r["did"] == "N"])
	return auc(pos, neg)


def model_metrics(rows: list[dict], m: str) -> dict:
	"""Plan 7.2 metrics for model ``m`` (v1 / v0 / r) over the evaluation set.

	Measurement-rule rows have their own metrics (``measure_*``); every other metric is
	over the exercise rows only. ``use_rate`` / ``use_agreement`` count walking rows only.
	"""
	measure = [r for r in rows if r.get("measure")]
	rows = [r for r in rows if not r.get("measure")]
	n = len(rows)
	usable = [r for r in rows if r[f"{m}_label"] in USABLE]
	walk = [r for r in rows if r["walk"]]
	use_only = [r for r in walk if r[f"{m}_label"] == "use"]
	measure_use = [r for r in measure if r[f"{m}_label"] == "use"]
	y_use = [r for r in usable if r["answer"] == "Y"]
	false_y = [r for r in rows if r["answer"] == "Y" and r["did"] == "N"]
	true_y = [r for r in rows if r["answer"] == "Y" and r["did"] == "Y"]
	correct = [r for r in rows if r["correct"]]
	wrong = [r for r in rows if not r["correct"]]
	return {
		"answers": n,
		"walk_answers": len(walk),
		"scored_rate": _div(sum(r[f"{m}_scored"] for r in rows), n),
		"usable_rate": _div(len(usable), n),
		"usable_agreement": _div(sum(r["correct"] for r in usable), len(usable)),
		# use alone of walking rows (strong step support, plan 6.1): target 95% right
		"use_rate": _div(len(use_only), n),
		"use_agreement": _div(sum(r["correct"] for r in use_only), len(use_only)),
		# measurement rule (plan 6.3), any domain; none in the current data
		"measure_answers": len(measure),
		"measure_use_rate": _div(len(measure_use), len(measure)),
		"measure_use_agreement": _div(sum(r["correct"] for r in measure_use), len(measure_use)),
		"walk_y_use_rate": _div(
			sum(r[f"{m}_label"] == "use" for r in walk if r["answer"] == "Y"), sum(r["answer"] == "Y" for r in walk)
		),
		"y_use_precision": _div(sum(r["did"] == "Y" for r in y_use), len(y_use)),
		"false_y_filtered": _div(sum(r[f"{m}_label"] not in USABLE for r in false_y), len(false_y)),
		"true_y_recheck": _div(sum(r[f"{m}_label"] == "recheck" for r in true_y), len(true_y)),
		# truthful answer = positive class; "usable" = predicted positive
		"sensitivity": _div(sum(r[f"{m}_label"] in USABLE for r in correct), len(correct)),
		"specificity": _div(sum(r[f"{m}_label"] not in USABLE for r in wrong), len(wrong)),
		"walk_usable_rate": _div(sum(r[f"{m}_label"] in USABLE for r in walk), len(walk)),
		"walk_false_y_filtered": _div(
			sum(r[f"{m}_label"] not in USABLE for r in false_y if r["walk"]), sum(r["walk"] for r in false_y)
		),
		"walk_true_y_usable": _div(
			sum(r[f"{m}_label"] in USABLE for r in true_y if r["walk"]), sum(r["walk"] for r in true_y)
		),
		"walk_true_y_recheck": _div(
			sum(r[f"{m}_label"] == "recheck" for r in true_y if r["walk"]), sum(r["walk"] for r in true_y)
		),
		"walk_sensitivity": _div(
			sum(r[f"{m}_label"] in USABLE for r in walk if r["correct"]), sum(r["correct"] for r in walk)
		),
		"walk_specificity": _div(
			sum(r[f"{m}_label"] not in USABLE for r in walk if not r["correct"]), sum(not r["correct"] for r in walk)
		),
	}


def disagreement(rows: list[dict], a: str, b: str) -> dict:
	"""On answers where exactly one model says usable: how often each model's usable answer is wrong."""
	only_a = [r for r in rows if r[f"{a}_label"] in USABLE and r[f"{b}_label"] not in USABLE]
	only_b = [r for r in rows if r[f"{b}_label"] in USABLE and r[f"{a}_label"] not in USABLE]
	return {
		f"only_{a}": len(only_a), f"only_{a}_wrong": _div(sum(not r["correct"] for r in only_a), len(only_a)),
		f"only_{b}": len(only_b), f"only_{b}_wrong": _div(sum(not r["correct"] for r in only_b), len(only_b)),
	}


def n_rule(rows: list[dict]) -> dict:
	nc = [r for r in rows if r["v1_reason"] == "n_not_contradicted"]
	c = [r for r in rows if r["v1_reason"] == "n_contradicted"]
	return {
		"n_not_contradicted": len(nc), "n_not_contradicted_did_not": _div(sum(r["did"] == "N" for r in nc), len(nc)),
		"n_contradicted": len(c), "n_contradicted_did": _div(sum(r["did"] == "Y" for r in c), len(c)),
	}


def score_bins(rows: list[dict], key: str = "v1_score") -> list[dict]:
	"""Walk-type scored Y answers by score bin of 0.1: share actually done."""
	sel = [r for r in rows if r["walk"] and r["answer"] == "Y" and r["v1_scored"]]
	idx = [_bin(float(r[key])) for r in sel]
	out = []
	for k in range(10):
		b = [r for r, i in zip(sel, idx) if i == k]
		out.append({"bin": f"{k / 10:.1f}-{(k + 1) / 10:.1f}", "n": len(b), "did_rate": _div(sum(r["did"] == "Y" for r in b), len(b))})
	return out


def _bin(x: float) -> int:
	"""Decile index 0..9 of a score in [0, 1]; rounding first keeps 0.6 in the 0.6-0.7 bin."""
	return min(9, max(0, int(np.floor(round(x * 10, 9)))))


def confidence_bins(rows: list[dict]) -> list[dict]:
	"""Walk-type scored Y answers by confidence band: share actually done (does confidence track accuracy?)."""
	sel = [r for r in rows if r["walk"] and r["answer"] == "Y" and r["v1_scored"] and r["v1_conf"] is not None]
	out = []
	idx = [max(5, _bin(float(r["v1_conf"]))) for r in sel]  # below 0.6 is one band
	out = []
	for k, label in zip(range(5, 10), ("0.0-0.6", "0.6-0.7", "0.7-0.8", "0.8-0.9", "0.9-1.0")):
		b = [r for r, i in zip(sel, idx) if i == k]
		out.append({"band": label, "n": len(b), "did_rate": _div(sum(r["did"] == "Y" for r in b), len(b))})
	return out


def coverage(rows: list[dict]) -> dict:
	walk = [r for r in rows if r["walk"]]
	return {
		"walk_share": _div(len(walk), len(rows)),
		"walk_no_evidence": _div(sum(r["v1_reason"] == "no_step_evidence" for r in walk), len(walk)),
		"walk_baseline_unavailable": _div(sum(r["v1_reason"] == "baseline_unavailable" for r in walk), len(walk)),
		"walk_scored": _div(sum(r["v1_scored"] for r in walk), len(walk)),
		# base rates: how often an answer is right with no model at all (the bar a usable label must beat)
		"correct_rate_all": _div(sum(r["correct"] for r in rows), len(rows)),
		"correct_rate_walk": _div(sum(r["correct"] for r in walk), len(walk)),
		"walk_y_did_rate": _div(sum(r["did"] == "Y" for r in walk if r["answer"] == "Y"), sum(r["answer"] == "Y" for r in walk)),
	}


def saturation(rows: list[dict]) -> dict:
	tight = [r for r in rows if r["walk"] and r["v1_scored"] and r["v1_tight"]]
	sat = [r for r in tight if r["v1_change"] is not None and float(r["v1_change"]) >= 1.0
	       and float(r["v1_today"]) >= 1000 and float(r["v1_rank"] or 0) < 0.85
	       and (r["v1_median"] is not None and float(r["v1_median"]) > 0 and float(r["v1_today"]) < 1.5 * float(r["v1_median"]))]
	return {"tight_scored": len(tight), "abs_saturated": _div(len(sat), len(tight)),
	        "abs_saturated_did_not": _div(sum(r["did"] == "N" for r in sat), len(sat))}


def user_level(rows: list[dict]) -> list[dict]:
	"""Users with 10+ walk Y answers: share whose recheck rate is 40%+, by answer type."""
	by_user: dict[str, list[dict]] = defaultdict(list)
	for r in rows:
		if r["walk"] and r["answer"] == "Y":
			by_user[r["user_id"]].append(r)
	stats: dict[str, list[bool]] = defaultdict(list)
	for uid, rs in by_user.items():
		if len(rs) < 10:
			continue
		flagged = sum(r["v1_label"] == "recheck" for r in rs) / len(rs) >= 0.40
		stats[rs[0]["answer_type"]].append(flagged)
	return [{"answer_type": k, "users": len(v), "flagged_share": _div(sum(v), len(v))} for k, v in sorted(stats.items())]


def by_group(rows: list[dict], key: str) -> list[dict]:
	out = []
	for g in sorted({r[key] for r in rows}):
		sel = [r for r in rows if r[key] == g]
		m = model_metrics(sel, "v1")
		out.append({"group": g, "answers": len(sel), "usable_rate": m["usable_rate"], "usable_agreement": m["usable_agreement"],
		            "walk_y_auc": walk_y_auc(sel, "v1_score", ("v1",))})
	return out


def input_quality_metrics(quality_rows: list[dict], manual_truth: dict) -> dict:
	"""Detection rate per injected error type and false-flag rate on clean records."""
	per: dict[str, list[str]] = defaultdict(list)
	for q in quality_rows:
		t = manual_truth.get(q["record_id"])
		if t is None:
			continue
		per[t.get("injected_error") or "none"].append(q["status"])
	out = {}
	for err, sts in sorted(per.items()):
		out[err] = {
			"records": len(sts),
			"flagged": _div(sum(s in ("suspect", "invalid") for s in sts), len(sts)),
			"invalid": _div(sum(s == "invalid" for s in sts), len(sts)),
		}
	return out


def pass_fail(m1: dict, mr: dict, auc_v1: float | None, auc_r_common: tuple, safety_ok: bool) -> list[dict]:
	"""Plan 9.2 criteria for V1."""
	a1, ar = auc_r_common

	def ok(x, cond):
		return None if x is None else bool(cond(x))

	return [
		{"criterion": "safety_checks_all_zero", "value": safety_ok, "pass": safety_ok},
		{"criterion": "usable_agreement>=0.85", "value": m1["usable_agreement"], "pass": ok(m1["usable_agreement"], lambda x: x >= 0.85)},
		{"criterion": "walk_y_auc>=0.60", "value": auc_v1, "pass": ok(auc_v1, lambda x: x >= 0.60)},
		{"criterion": "use_agreement>=0.95", "value": m1["use_agreement"], "pass": ok(m1["use_agreement"], lambda x: x >= 0.95)},
		{"criterion": "usable_rate>=0.10", "value": m1["usable_rate"], "pass": ok(m1["usable_rate"], lambda x: x >= 0.10)},
		{"criterion": "agreement_not_below_R-0.05", "value": (m1["usable_agreement"], mr["usable_agreement"]),
		 "pass": None if mr["usable_agreement"] is None or m1["usable_agreement"] is None
		 else m1["usable_agreement"] >= mr["usable_agreement"] - 0.05},
		{"criterion": "auc_not_below_R-0.05(common)", "value": (a1, ar),
		 "pass": None if a1 is None or ar is None else a1 >= ar - 0.05},
	]
