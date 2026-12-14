"""V1 routine-answer reliability model (plan sections 5-6).

Two run modes share one scoring function:

- ``replay``: every daily batch that concerns an assignment is replayed
  (``trigger_batches``: the first batch after the cut-off, ``data.first_judgment``,
  and the next batch, ``data.next_batch``, after a late answer, target-day
  snapshot or target-day format problem). Each row uses only the data
  available at its batch; the latest row per assignment (``latest_rows``) is
  the final judgment. Used for persona evaluation.
- ``batch``: one batch at ``as_of``. With ``since`` only assignments
  triggered in (since, as_of] are judged; an answer not yet arrived is
  ``missing``.

Each call returns rows in the ``reliability_results`` format (plan 4.8).
"""

from __future__ import annotations

import json
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path

import numpy as np

from . import summary
from .baseline import build_baseline, day_view
from .data import (
	Assignment,
	Dataset,
	SnapshotDay,
	first_judgment,
	local_naive,
	local_time_at,
	minutes_from_midnight,
	next_batch,
	offset_changes,
)
from .windows import bracket

MODEL_VERSION = "vista-v1.0"
STEP_TYPES = {"walk", "stairs", "aerobic_steps"}
ROOT = Path(__file__).resolve().parents[1]

# 6.1 constants (SiBC values unless noted)
EVIDENCE_FULFILMENT = 1.0  # step present -> required role met
USE_REL, USE_CONF = 0.58, 0.38  # use_with_caution thresholds
# strong step support for a Y answer -> use (VISTA rule, plan 6.1): the bracket steps rank at or
# above 90% of the baseline days and are at least twice the baseline median. Set on persona data
# so that use answers are right at least 95% of the time; reset on real data.
STRONG_RANK, STRONG_RATIO = 0.90, 2.0
N_RANK, N_RATIO = 0.90, 1.3  # changed N-contradiction rule (VISTA)
TIMING = {0: 1.0, 1: 0.92}  # later answers 0.78
LATE_TIMING = 0.78

SIBC_COLUMNS = [
	"model_version", "user_id", "routine_activity_id", "routine_id", "routine_title", "target_domain",
	"routine_delivery_date", "completion_answer_parsed", "response_polarity", "available_evidence_roles",
	"missing_evidence_roles", "evidence_strength_score", "time_alignment_quality", "score_eligible_yn",
	"score_eligibility_status", "reliability_score", "reliability_band", "unreliability_score", "confidence",
	"anomaly_score", "qa_score", "qa_grade", "decision_confidence_index", "decision_confidence_band",
	"final_decision", "reason_code", "plain_language_explanation",
]
VISTA_COLUMNS = [
	"run_id", "evaluated_at", "behavior_type", "step_granularity", "bracket_start_at", "bracket_end_at",
	"bracket_minutes", "tight_window_yn", "today_steps", "baseline_median_steps", "baseline_days",
	"baseline_rank", "change_index", "baseline_quality_label", "evidence_status", "scoring_label",
	"decision_basis", "decision_confidence_caps",
]
OUTPUT_COLUMNS = SIBC_COLUMNS + VISTA_COLUMNS

EXPLAIN = {
	"format_error": "입력 형식이 맞지 않아 판정하지 않았습니다.",
	"missing_answer": "답이 없어 판정하지 않았습니다.",
	"domain_not_active": "이 도메인은 아직 판정하지 않습니다(데이터 없음).",
	"not_step_verifiable_behavior": "걸음으로 확인할 수 없는 운동이라 판정하지 않았습니다.",
	"step_granularity_not_supported": "이 사용자의 걸음 형식은 아직 판정하지 않습니다.",
	"window_crosses_midnight_not_supported": "자정을 넘는 수행 시간대는 걸음으로 아직 판정하지 않습니다.",
	"dst_transition_day_not_supported": "시간 바뀜(서머타임)이 있는 날은 걸음으로 아직 판정하지 않습니다.",
	"answer_format_error": "답의 형식이 맞지 않아 판정하지 않았습니다.",
	"no_step_evidence": "수행 시간대 뒤 걸음 기록이 없어 근거가 없습니다. 거짓으로 보지 않습니다.",
	"baseline_unavailable": "비교할 본인 이전 날 기록이 부족합니다.",
	"step_only_walk_supported": "평소보다 걸음이 늘어 답을 뒷받침합니다. 걸음만 근거라 주의해서 씁니다.",
	"walk_strongly_supported": "이전 날의 90% 이상이 오늘 걸음 이하이고, 오늘 걸음이 평소의 두 배 이상이라 답을 강하게 뒷받침합니다.",
	"low_step_support": "걸음이 평소보다 뚜렷하게 늘지 않았거나 걸음이 없어 답을 뒷받침하지 못합니다.",
	"n_contradicted": "아니오라고 답했지만 평소보다 분명히 많이 걸었습니다.",
	"n_not_contradicted": "아니오 답과 어긋나는 걸음 증가가 없습니다.",
}


def strong_walk_support(rank: float, today: float, median: float) -> bool:
	"""Steps strong enough to give a Y walk answer ``use`` (STRONG_RANK, STRONG_RATIO)."""
	return median > 0 and today > 0 and rank >= STRONG_RANK and today >= STRONG_RATIO * median


def load_domains(path: Path | None = None) -> set[str]:
	cfg = json.loads((path or ROOT / "config" / "domains.json").read_text(encoding="utf-8"))
	return {name for name, d in cfg["domains"].items() if d["status"] == "active"}


@dataclass
class _UserIndex:
	days: dict[str, dict[date, SnapshotDay]]


def _index(ds: Dataset) -> _UserIndex:
	days: dict[str, dict[date, SnapshotDay]] = defaultdict(dict)
	for (uid, d), sd in ds.snapshots.items():
		days[uid][d] = sd
	return _UserIndex(days)


def _blank_row(a: Assignment, ds: Dataset, run_id: str, evaluated_at: datetime) -> dict:
	cat = ds.catalog.get(a.routine_code, {})
	user = ds.users.get(a.user_id)
	polarity = {"Y": "positive", "N": "negative"}.get(a.answer_value, "missing")
	return {
		"model_version": MODEL_VERSION,
		"user_id": a.user_id,
		"routine_activity_id": a.routine_activity_id,
		"routine_id": a.routine_code,
		"routine_title": cat.get("question_text", ""),
		"target_domain": a.domain,
		"routine_delivery_date": a.assigned_date.isoformat() if a.assigned_date else "",
		"completion_answer_parsed": a.answer_value,
		"response_polarity": polarity,
		"available_evidence_roles": "",
		"missing_evidence_roles": "",
		"evidence_strength_score": None,
		"time_alignment_quality": "missing",
		"score_eligible_yn": "N",
		"score_eligibility_status": "",
		"reliability_score": None,
		"reliability_band": "not_scored",
		"unreliability_score": None,
		"confidence": None,
		"anomaly_score": None,
		"final_decision": "",
		"reason_code": "",
		"plain_language_explanation": "",
		"run_id": run_id,
		"evaluated_at": evaluated_at.isoformat(),
		"behavior_type": cat.get("behavior_type", ""),
		"step_granularity": "none",
		"bracket_start_at": "",
		"bracket_end_at": "",
		"bracket_minutes": None,
		"tight_window_yn": "",
		"today_steps": None,
		"baseline_median_steps": None,
		"baseline_days": None,
		"baseline_rank": None,
		"change_index": None,
		"baseline_quality_label": "",
		"evidence_status": "",
		"scoring_label": "",
		"decision_basis": "rule",
		"_user": user,
	}


def _finish(row: dict, label: str, reason: str, status: str) -> dict:
	row["scoring_label"] = label
	row["reason_code"] = reason
	row["score_eligibility_status"] = status
	row["plain_language_explanation"] = EXPLAIN.get(reason, "")
	return row


def score_assignment(a: Assignment, ds: Dataset, idx: _UserIndex, as_of: datetime, run_id: str, active: set[str]) -> dict:
	"""Judge one assignment with the data available at ``as_of``."""
	row = _blank_row(a, ds, run_id, as_of)
	user = row.pop("_user")
	cat = ds.catalog.get(a.routine_code)
	answered = (
		a.format_ok and a.answered_at is not None and a.answered_at <= as_of and a.answer_value in ("Y", "N")
	)
	if not answered:
		row["completion_answer_parsed"] = ""
		row["response_polarity"] = "missing"
	if not a.format_ok or cat is None or user is None:
		_finish(row, "exclude", "format_error", "format_error")
	elif a.answer_bad and a.answered_at is not None and a.answered_at <= as_of:
		_finish(row, "exclude", "answer_format_error", "format_error")
	elif not answered:
		_finish(row, "exclude", "missing_answer", "missing_answer")
	elif a.domain not in active:
		_finish(row, "context_only", "domain_not_active", "domain_not_active")
	elif cat["behavior_type"] not in STEP_TYPES:
		_finish(row, "context_only", "not_step_verifiable_behavior", "not_step_verifiable_behavior")
	elif user.step_granularity != "snapshot":
		_finish(row, "context_only", "step_granularity_not_supported", "step_granularity_not_supported")
	elif offset_changes(a.assigned_date, user.zone):
		# wall-clock minutes are ambiguous on a DST change day
		_finish(row, "context_only", "dst_transition_day_not_supported", "dst_transition_day_not_supported")
	elif a.window_end is not None and minutes_from_midnight(a.window_end, a.assigned_date, user.zone) > 1440:
		# cumulative steps restart at midnight; linking two days is not implemented
		_finish(row, "context_only", "window_crosses_midnight_not_supported", "window_crosses_midnight_not_supported")
	else:
		_score_walk(row, a, user, idx, as_of)
	summary.add_summary(row, active)
	return row


def _score_walk(row: dict, a: Assignment, user, idx: _UserIndex, as_of: datetime) -> None:
	zone = user.zone
	d = a.assigned_date
	row["step_granularity"] = "snapshot"
	lag = (local_naive(a.answered_at, zone).date() - d).days
	same_day = lag <= 0
	ans_min = minutes_from_midnight(a.answered_at, d, zone)
	window = None
	if a.window_start is not None and a.window_end is not None:
		window = (minutes_from_midnight(a.window_start, d, zone), minutes_from_midnight(a.window_end, d, zone))
	user_days = idx.days.get(a.user_id, {})
	day = user_days.get(d)
	if day is not None:
		times, steps, day_avail = day_view(day, as_of, user.enrolled_at)
	else:
		times, steps, day_avail = np.array([]), np.array([]), None
	row["_audit"] = {"baseline_days": [], "max_available_used": day_avail}
	br = bracket(times, steps, window, same_day, ans_min if same_day else None)
	timing = TIMING.get(max(lag, 0), LATE_TIMING)
	row["evidence_status"] = br.status
	row["missing_evidence_roles"] = "step"
	if br.status != "observed":
		row["time_alignment_quality"] = "no_evidence"
		row["evidence_strength_score"] = 0.0
		row["confidence"] = round(min(0.32, 0.10 + 0.08 * timing + 0.04 * br.window_factor + 0.03 * br.pre_factor), 4)
		_finish(row, "recheck", "no_step_evidence", "no_step_evidence")
		return
	row["available_evidence_roles"] = "step"
	row["missing_evidence_roles"] = ""
	row["time_alignment_quality"] = "exact_window" if br.tight else "same_day_only"
	row["bracket_start_at"] = local_time_at(d, br.t1, zone).isoformat()
	row["bracket_end_at"] = local_time_at(d, br.t2, zone).isoformat()
	row["bracket_minutes"] = round(br.minutes, 1)
	row["tight_window_yn"] = "Y" if br.tight else "N"
	today = br.today
	row["today_steps"] = round(today)
	enrolled_date = local_naive(user.enrolled_at, zone).date() if user.enrolled_at else None
	base = build_baseline(user_days, d, br.t1, br.t2, as_of, user.enrolled_at, enrolled_date, zone)
	row["_audit"]["baseline_days"] = base.days
	if base.max_available is not None and (day_avail is None or base.max_available > day_avail):
		row["_audit"]["max_available_used"] = base.max_available
	row["baseline_quality_label"] = base.tier
	row["baseline_days"] = len(base.days)
	if base.tier == "unavailable":
		row["evidence_strength_score"] = None
		_finish(row, "recheck", "baseline_unavailable", "baseline_unavailable")
		return
	med = base.median
	# 0 steps today never ranks above anything: ties at 0 are not "as many steps as usual"
	rank_raw = float(np.mean(base.values <= today)) if today > 0 else 0.0
	pct = float(np.clip((rank_raw - 0.50) / 0.35, 0, 1))
	ratio = float(np.clip((today / med - 0.8) / 0.7, 0, 1)) if med > 0 else (1.0 if today > 0 else 0.0)
	abs_s = float(np.clip(today / 1000.0, 0, 1)) if (br.fixed_window and br.tight) else 0.0
	ci = max(pct, ratio, abs_s)
	strength = 0.40 * EVIDENCE_FULFILMENT + 0.60 * ci
	align = 0.18 if br.tight else 0.10
	rel = float(np.clip((0.22 + 0.55 * strength + 0.13 * ci + align) * timing * br.window_factor * br.pre_factor, 0, 1))
	conf = float(np.clip(
		0.10 + 0.60 * strength + 0.15 * base.factor + 0.08 * timing + 0.04 * br.window_factor + 0.03 * br.pre_factor, 0, 1
	))
	row.update(
		baseline_median_steps=round(med, 1), baseline_rank=round(rank_raw, 4), change_index=round(ci, 4),
		evidence_strength_score=round(strength, 4), confidence=round(conf, 4), score_eligible_yn="Y",
	)
	if a.answer_value == "Y":
		row["decision_basis"] = "score"
		_set_scores(row, rel, contradicted=False, strength=strength)
		# unrounded inputs of the use / use_with_caution decision, for the safety check
		row["_audit"]["y_decision_inputs"] = {"rank": rank_raw, "today": float(today), "median": float(med), "reliability": rel, "confidence": conf}
		if today > 0 and rel >= USE_REL and conf >= USE_CONF:  # 0 steps in the window never supports a Y
			if strong_walk_support(rank_raw, today, med):
				_finish(row, "use", "walk_strongly_supported", "eligible")
			else:
				_finish(row, "use_with_caution", "step_only_walk_supported", "eligible")
		else:
			_finish(row, "recheck", "low_step_support", "eligible")
		return
	contradicted = rank_raw >= N_RANK and today >= N_RATIO * med and today > med
	if contradicted:
		row["decision_basis"] = "score"
		_set_scores(row, 0.25 - 0.10 * strength, contradicted=True, strength=strength)
		_finish(row, "recheck", "n_contradicted", "eligible")
	else:
		row["decision_basis"] = "rule"
		_set_scores(row, rel, contradicted=False, strength=strength)
		_finish(row, "use_with_caution", "n_not_contradicted", "eligible")


def _set_scores(row: dict, rel: float, contradicted: bool, strength: float) -> None:
	rel = float(np.clip(rel, 0, 1))
	row["reliability_score"] = round(rel, 4)
	row["reliability_band"] = summary.band(rel, (0.50, 0.80), ("low", "moderate", "high"), "not_scored")
	unrel = 0.70 + 0.25 * strength if contradicted else 1 - rel
	row["unreliability_score"] = round(float(np.clip(unrel, 0, 1)), 4)
	row["anomaly_score"] = round(float(np.clip(1 - rel, 0, 1)), 4)


def trigger_batches(a: Assignment, ds: Dataset, idx: _UserIndex) -> list[datetime]:
	"""Batch times that judge an assignment (plan 5.1).

	The first batch after the cut-off, and the first batch after anything that
	arrives later: the answer, a snapshot of the target day, or a format
	problem of the target day. Changes to earlier days (the baseline) do not
	trigger a new judgment.
	"""
	user = ds.users.get(a.user_id)
	if user is None or a.assigned_date is None:
		return []
	zone = user.zone
	first = first_judgment(a.assigned_date, zone)
	times = {first}
	late = []
	if a.answered_at is not None:  # also a wrong or empty value: it becomes answer_format_error
		late.append(a.answered_at)
	day = idx.days.get(a.user_id, {}).get(a.assigned_date)
	if day is not None:
		late.extend(day.available)
		if day.bad_from is not None:
			late.append(day.bad_from)
	times |= {next_batch(t, zone) for t in late if t > first}
	return sorted(times)


def run(
	ds: Dataset,
	run_id: str,
	mode: str = "replay",
	as_of: datetime | None = None,
	since: datetime | None = None,
	active: set[str] | None = None,
) -> tuple[list[dict], dict[tuple[str, str], dict]]:
	"""Judge assignments and return every row written, oldest first.

	- ``replay``: every batch up to ``as_of`` (or the last trigger) is
	  replayed; each row uses the data available at its own batch time. The
	  latest row per assignment is its final judgment (``latest_rows``).
	- ``batch``: one batch at ``as_of``. With ``since`` it judges only the
	  assignments triggered in (``since``, ``as_of``]; without it, every
	  assignment whose cut-off has passed.

	Assignments that cannot be placed in time (unknown or invalid user) get one
	``format_error`` row at ``as_of``. The audit dict, keyed by
	(routine_activity_id, evaluated_at), feeds the safety checks.
	"""
	active = load_domains() if active is None else active
	idx = _index(ds)
	triggers = {a.routine_activity_id: trigger_batches(a, ds, idx) for a in ds.assignments}
	if as_of is None:
		if mode != "replay":
			raise ValueError("batch mode needs as_of")
		ends = [t for ts in triggers.values() for t in ts]
		if not ends and ds.assignments:
			raise ValueError("no assignment can be placed in time; pass as_of")
		as_of = max(ends) if ends else None  # replay end: the last trigger
	plan: list[tuple[datetime, Assignment]] = []
	for a in ds.assignments:
		batches = triggers[a.routine_activity_id]
		if not batches:
			# cannot be placed in time (unknown/invalid user, unreadable date): an error row in
			# every batch run, and once at the end of a replay
			if as_of is not None:
				plan.append((as_of, a))
			continue
		if mode == "replay":
			plan.extend((t, a) for t in batches if as_of is None or t <= as_of)
		else:
			if as_of is None:
				raise ValueError("batch mode needs as_of")
			due = [t for t in batches if t <= as_of and (since is None or t > since)]
			if since is None:
				due = due[:1]
			if due:
				plan.append((as_of, a))
	plan.sort(key=lambda x: (x[0], x[1].routine_activity_id))
	rows: list[dict] = []
	audits: dict[tuple[str, str], dict] = {}
	for t, a in plan:
		row = score_assignment(a, ds, idx, t, run_id, active)
		audits[(a.routine_activity_id, row["evaluated_at"])] = row.pop("_audit", {})
		rows.append(row)
	return rows, audits


def latest_rows(rows: list[dict]) -> list[dict]:
	"""The most recent row per assignment (plan 5.1: the latest row is valid).

	For the same ``evaluated_at`` the row that comes later in ``rows`` wins, so
	callers pass runs in the order they were made.
	"""
	last: dict[str, dict] = {}
	for r in rows:
		cur = last.get(r["routine_activity_id"])
		if cur is None or datetime.fromisoformat(r["evaluated_at"]) >= datetime.fromisoformat(cur["evaluated_at"]):
			last[r["routine_activity_id"]] = r
	return list(last.values())
