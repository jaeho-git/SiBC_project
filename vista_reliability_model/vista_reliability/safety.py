"""Safety checks of plan 7.3. Every count must be 0, or the run is not used.

The checks read the output rows and the audit records written while judging
(baseline days, latest arrival time of the data used). A walk-type row that
looked at step data but has no audit record counts as a failure, so a missing
audit cannot pass silently. ``tests/test_v1.py`` injects a violation for every
check and confirms it is counted.
"""

from __future__ import annotations

import csv
import json
import math
import re
from datetime import date, datetime
from pathlib import Path

from . import summary
from .contracts import FormatReport, parse_ts
from .baseline import TIERS
from .routines import measure_item
from .model import MEASURE_REASONS, MEASURE_RULE, STEP_TYPES, measure_records, user_versions, USE_CONF, USE_REL, strong_walk_support

CHECKS = [
	"baseline_includes_target_date",
	"baseline_includes_future_date",
	"data_after_judgment_used",
	"answer_after_judgment_used",
	"inactive_domain_scored",
	"step_use_without_strong_support",
	"measure_use_without_ok_record",
	"summary_raised_label",
	"non_step_exercise_scored",
	"truth_leak",
	"source_user_key_exposed",
	"audit_missing",
	"source_key_reference_missing",
]


MIN_KEY_LENGTH = 8  # shorter "keys" would match ordinary text; the source keys are UUIDs
_ESCAPE = re.compile(r"\\u([0-9a-fA-F]{4})")


def norm_text(text: str) -> str:
	"""Comparable form of any text: JSON \\uXXXX escapes decoded, lower case,
	hyphens removed. A UUID with or without hyphens, braces or ``urn:uuid:``
	then contains the same 32 hex characters."""
	return _ESCAPE.sub(lambda m: chr(int(m.group(1), 16)), text).lower().replace("-", "")


def clean_keys(raw: set[str]) -> set[str]:
	"""Reference keys in the form of ``norm_text``; too-short entries are dropped."""
	out = {norm_text(k.strip()) for k in raw}
	return {k for k in out if len(k) >= MIN_KEY_LENGTH}


def _key_pattern(source_keys: set[str]) -> re.Pattern | None:
	keys = sorted(clean_keys(source_keys), key=len, reverse=True)
	return re.compile("|".join(re.escape(k) for k in keys)) if keys else None


def _as_text(val) -> str:
	if isinstance(val, str):
		text = val
	elif isinstance(val, (dict, list, tuple)):
		text = json.dumps(val, ensure_ascii=False, default=str)
	else:
		text = "" if val is None else str(val)
	return norm_text(text)


def redact_source_keys(tables: list[list[dict]], source_keys: set[str]) -> int:
	"""Blank every output cell that contains a source key, in place.

	Every cell of every output row is searched in its written form (strings,
	numbers, nested values), case-insensitively. The cell is emptied rather
	than partly replaced, so no replacement text can carry a key. Returns the
	number of cells changed; a non-zero count makes the run unusable.
	"""
	pattern = _key_pattern(source_keys)
	if pattern is None:
		return 0
	changed = 0
	for table in tables:
		for row in table:
			for col, val in row.items():
				if pattern.search(_as_text(val)):
					row[col] = ""
					changed += 1
	return changed


def contains_source_key(text: str, source_keys: set[str]) -> bool:
	pattern = _key_pattern(source_keys)
	return bool(pattern and pattern.search(norm_text(text)))


def files_with_source_keys(paths: list[Path], source_keys: set[str]) -> list[Path]:
	"""Files whose bytes (read as UTF-8) contain a source key."""
	pattern = _key_pattern(source_keys)
	if pattern is None:
		return []
	return [p for p in paths if p.is_file() and pattern.search(norm_text(p.read_text(encoding="utf-8", errors="replace")))]


def source_user_keys(path: Path) -> set[str]:
	"""User keys of the raw routine export (header-less, column 2)."""
	if not path.exists():
		return set()
	from .routines import COL

	with path.open(encoding="utf-8-sig", newline="") as handle:
		raw = {row[COL["user_key"]] for row in csv.reader(handle) if len(row) > COL["user_key"]}
	return clean_keys(raw)


def _aware(t) -> bool:
	return isinstance(t, datetime) and t.utcoffset() is not None


def _audit_complete(audit: dict | None, row: dict) -> bool:
	"""An audit must match the row it explains.

	It lists the baseline days (dates, as many as the row reports) and the
	latest arrival time used (a datetime whenever steps were seen).
	"""
	if not isinstance(audit, dict) or "max_available_used" not in audit:
		return False
	days = audit.get("baseline_days")
	if not isinstance(days, list) or not all(isinstance(d, date) and not isinstance(d, datetime) for d in days):
		return False
	reported = row.get("baseline_days")
	if reported not in (None, ""):
		try:
			if int(reported) != len(days):
				return False
		except (TypeError, ValueError, OverflowError):  # NaN, infinity or text cannot match
			return False
	used = audit["max_available_used"]
	if row["evidence_status"] == "observed" and not _aware(used):
		return False
	return used is None or _aware(used)


def _num(x) -> float | None:
	"""A finite number, or None (NaN, infinity and True/False cannot be compared safely)."""
	if isinstance(x, bool):
		return None
	try:
		v = float(x)
	except (TypeError, ValueError):
		return None
	return v if math.isfinite(v) else None


USABLE_BASELINE_LABELS = {name for name, _ in TIERS if name != "unavailable"}
# scores the model writes in [0, 1]; a strong-support use row must carry all of them
UNIT_SCORES = (
	"evidence_strength_score", "reliability_score", "unreliability_score", "confidence", "anomaly_score",
	"qa_score", "decision_confidence_index", "baseline_rank", "change_index",
)


def _unit_scores_ok(r: dict) -> bool:
	vals = [_num(r.get(k)) for k in UNIT_SCORES]
	return all(v is not None and 0.0 <= v <= 1.0 for v in vals)


def _strong_row(r: dict, audit: dict | None) -> bool:
	"""Recheck the strong-support ``use`` of a row against its unrounded audit inputs.

	Every precondition is checked again (scored Y answer with observed steps and a
	baseline, use_with_caution thresholds, strong-support rule), and the written row
	must be the rounding of the audited values, so a changed row cannot pass.
	"""
	inputs = audit.get("y_decision_inputs") if isinstance(audit, dict) else None
	if not isinstance(inputs, dict):
		return False
	vals = {k: _num(inputs.get(k)) for k in ("rank", "today", "median", "reliability", "confidence")}
	if None in vals.values() or not _unit_scores_ok(r):
		return False
	if not all(0.0 <= vals[k] <= 1.0 for k in ("rank", "reliability", "confidence")) or vals["today"] < 0 or vals["median"] < 0:
		return False
	written = {
		"rank": (r.get("baseline_rank"), 4), "today": (r.get("today_steps"), 0), "median": (r.get("baseline_median_steps"), 1),
		"reliability": (r.get("reliability_score"), 4), "confidence": (r.get("confidence"), 4),
	}
	for k, (shown, digits) in written.items():
		x = _num(shown)
		if x is None or abs(x - round(vals[k], digits)) > 1e-9:
			return False
	return (
		r.get("completion_answer_parsed") == "Y"
		and r.get("reason_code") == "walk_strongly_supported"
		and r.get("decision_basis") == "score"
		and r.get("score_eligible_yn") == "Y"
		and r.get("evidence_status") == "observed"
		and r.get("baseline_quality_label") in USABLE_BASELINE_LABELS
		and vals["reliability"] >= USE_REL
		and vals["confidence"] >= USE_CONF
		and strong_walk_support(vals["rank"], vals["today"], vals["median"])
	)


def _quality_index(quality_rows: list[dict] | None) -> dict[tuple[str, str], list[tuple[datetime, str, str, str]]]:
	"""(run_id, record_id) -> [(evaluated_at, status, user_id, item)] sorted by time, from the
	input-quality rows. Results are compared only within the run of the result row."""
	idx: dict[tuple[str, str], list[tuple[datetime, str, str, str]]] = {}
	for q in quality_rows or []:
		t = parse_ts(q.get("evaluated_at") or "")
		if t is not None:
			key = (q.get("run_id", ""), q.get("record_id", ""))
			idx.setdefault(key, []).append((t, q.get("status", ""), q.get("user_id", ""), q.get("item", "")))
	for v in idx.values():
		v.sort(key=lambda x: x[0])
	return idx


def _measure_use_ok(r: dict, audit: dict | None, quality: dict, ctx: dict | None, active: set[str]) -> bool:
	"""A measurement ``use`` needs the rule switched on, a Y answer and an ``ok`` record of the
	routine's item measured on the target day and arrived by the judgment.

	The item comes from the routine definition. The ``ok`` record is recomputed from the input
	data at the judgment time (``model.measure_records``, the same state the model saw, with every
	earlier version and batch), so it does not depend on the audit or on which quality rows a run
	wrote. The audit must name that record, and when the run's input-quality rows hold it, a result
	at or before the judgment must exist and the latest must be ``ok`` for the same user and item.
	"""
	if MEASURE_RULE not in active or ctx is None:
		return False
	dataset, run_id = ctx["dataset"], ctx["run_id"]
	if r.get("run_id") != run_id:
		return False
	if r.get("completion_answer_parsed") != "Y" or r.get("reason_code") != "measure_record_confirmed":
		return False
	if r.get("decision_basis") != "rule" or not isinstance(audit, dict):
		return False
	# user, routine, date and answer come from the source assignment, not from the result row
	_index_ids(ctx)
	a = ctx["assignments"].get(r.get("routine_activity_id"))  # None when missing, blank or not unique
	evaluated = parse_ts(r.get("evaluated_at") or "")
	if a is None or evaluated is None or a.assigned_date is None or not a.format_ok or a.answer_bad:
		return False
	if (r.get("user_id"), r.get("routine_id"), r.get("routine_delivery_date")) != (a.user_id, a.routine_code, a.assigned_date.isoformat()):
		return False
	if a.answer_value != "Y" or a.answered_at is None or a.answered_at > evaluated:
		return False
	cat = dataset.catalog.get(a.routine_code)
	user = dataset.users.get(a.user_id)
	if not isinstance(cat, dict) or cat.get("behavior_type") != "measure" or r.get("behavior_type") != "measure" or user is None:
		return False
	item = measure_item(cat.get("title", ""), cat.get("question_text", ""))
	if item is None or audit.get("measure_item") != item:
		return False
	day = a.assigned_date
	if ctx["versions"] is None:  # the manual-record index is built only when a measurement use needs it
		ctx["versions"] = user_versions(dataset)
	recs_now = measure_records(dataset, user.user_id, item, day, user.zone, evaluated, ctx["versions"])
	trusted = {x["record_id"] for x in recs_now if x["status"] == "ok"}
	recs = audit.get("measure_records")
	named = {x.get("record_id") for x in recs if isinstance(x, dict) and x.get("status") == "ok"} if isinstance(recs, list) else set()
	for rec_id in sorted(trusted & {x for x in named if isinstance(x, str)}):
		qkey = (run_id, rec_id)
		if qkey in quality:
			hist = [h for h in quality[qkey] if h[0] <= evaluated]
			if not hist or hist[-1][1:] != ("ok", user.user_id, item):
				continue
		return True
	return False


def _measure_context(dataset, run_id: str | None) -> dict | None:
	"""Input data the measurement check needs, built from the dataset as it is now (no cache on it).

	``assignments``: only ids that are non-empty and appear once (the ones a ``use`` may link to).
	``routines_by_id``: every source routine code per id, duplicates and blanks included, so a
	row is classified as a measurement whenever any source row behind its id is one.
	"""
	if dataset is None or not run_id:
		return None
	# the indexes are built at the first use row that needs them (_index_ids), not for every run
	return {"dataset": dataset, "run_id": run_id, "assignments": None, "routines_by_id": None, "versions": None}


def _index_ids(ctx: dict) -> None:
	if ctx["assignments"] is not None:
		return
	by_id: dict[str, list] = {}
	for a in ctx["dataset"].assignments:
		by_id.setdefault(a.routine_activity_id, []).append(a)
	ctx["assignments"] = {k: v[0] for k, v in by_id.items() if k.strip() and len(v) == 1}
	ctx["routines_by_id"] = {k: {a.routine_code for a in v} for k, v in by_id.items()}


def _linked(r: dict, ctx: dict | None) -> bool:
	"""The row links to one valid source assignment with the same user, routine and date."""
	if ctx is None:
		return False
	_index_ids(ctx)
	a = ctx["assignments"].get(r.get("routine_activity_id"))
	return (
		a is not None and a.format_ok and a.assigned_date is not None
		and (r.get("user_id"), r.get("routine_id"), r.get("routine_delivery_date")) == (a.user_id, a.routine_code, a.assigned_date.isoformat())
	)


def _is_measure_row(r: dict, roles: set[str], ctx: dict | None) -> bool:
	"""Rows the measurement check looks at: any marker in the row, the routine named in the row,
	or the routine of the source assignment."""
	if r["behavior_type"] == "measure" or "manual" in roles or r["reason_code"].split("|")[0] in MEASURE_REASONS:
		return True
	if ctx is None:
		return False
	_index_ids(ctx)
	catalog = ctx["dataset"].catalog
	codes = {r.get("routine_id")} | ctx["routines_by_id"].get(r.get("routine_activity_id"), set())
	return any(isinstance(catalog.get(c), dict) and catalog[c].get("behavior_type") == "measure" for c in codes)


def run_checks(
	rows: list[dict],
	audits: dict[tuple[str, str], dict],
	answered_at: dict[str, datetime | None],
	report: FormatReport,
	active: set[str],
	source_keys: set[str],
	quality_rows: list[dict] | None = None,
	quality_audit: dict | None = None,
	pattern_rows: list[dict] | None = None,
	dataset=None,
	run_id: str | None = None,
) -> dict[str, int]:
	"""Count every safety-check violation (plan 7.3).

	``dataset`` (the input data of the run) and ``run_id`` (the run being checked) are needed to
	find measurement routines and recheck their ``use`` rows. Without either, the measurement
	check cannot run and counts 1, so the run is not used; ``run_scoring`` always passes both.
	"""
	out = dict.fromkeys(CHECKS, 0)
	ctx = _measure_context(dataset, run_id)
	out["measure_use_without_ok_record"] += int(ctx is None)
	quality = _quality_index(quality_rows)
	for r in rows:
		rid = r["routine_activity_id"]
		target = date.fromisoformat(r["routine_delivery_date"]) if r["routine_delivery_date"] else None
		evaluated = parse_ts(r["evaluated_at"])
		audit = audits.get((rid, r["evaluated_at"]))
		looked_at_steps = r["step_granularity"] == "snapshot"
		measured = r["reason_code"].split("|")[0] in MEASURE_REASONS
		complete = _audit_complete(audit, r) and (not measured or isinstance(audit.get("measure_records"), list))
		if (looked_at_steps or measured) and not complete:
			out["audit_missing"] += 1
		# compare whatever well-typed values the audit holds, complete or not
		audit = audit if isinstance(audit, dict) else {}
		raw_days = audit.get("baseline_days")
		days = [d for d in raw_days if isinstance(d, date) and not isinstance(d, datetime)] if isinstance(raw_days, list) else []
		out["baseline_includes_target_date"] += int(target is not None and any(d == target for d in days))
		out["baseline_includes_future_date"] += int(target is not None and any(d > target for d in days))
		used = audit.get("max_available_used")
		used = used if _aware(used) else None
		out["data_after_judgment_used"] += int(used is not None and used > evaluated)
		ans = answered_at.get(rid)
		out["answer_after_judgment_used"] += int(r["response_polarity"] != "missing" and (ans is None or ans > evaluated))
		scored = r["score_eligible_yn"] == "Y" or r["reliability_score"] is not None
		out["inactive_domain_scored"] += int(r["target_domain"] not in active and scored)
		roles = {x for x in r["available_evidence_roles"].split("|") if x}
		# step-only evidence may give use only through the strong-support rule of a Y answer
		out["step_use_without_strong_support"] += int(
			r["final_decision"] == "use" and roles <= {"step"} and not _strong_row(r, audit)
		)
		# a use must link to one valid source assignment (a row behind a blank, repeated or unknown
		# id cannot be classified safely); a measurement use must also pass the 6.3 recheck
		out["measure_use_without_ok_record"] += int(
			r["final_decision"] == "use" and ctx is not None and (
				not _linked(r, ctx) or (_is_measure_row(r, roles, ctx) and not _measure_use_ok(r, audit, quality, ctx, active))
			)
		)
		out["summary_raised_label"] += int(summary.rank(r["final_decision"]) > summary.rank(r["scoring_label"]))
		out["non_step_exercise_scored"] += int(r["target_domain"] == "exercise" and r["behavior_type"] not in STEP_TYPES and scored)
	for q in quality_rows or []:
		key = (q["record_id"], q["evaluated_at"])
		if quality_audit is None or not _aware(quality_audit.get(key)):
			out["audit_missing"] += 1
		elif quality_audit[key] > parse_ts(q["evaluated_at"]):
			out["data_after_judgment_used"] += 1
	out["truth_leak"] = sum(1 for i in report.issues if i.code == "truth_column_in_input")
	# without the reference list the exposure check cannot run: the run is not usable
	out["source_key_reference_missing"] = int(not clean_keys(source_keys))
	if source_keys:
		ids = {r["user_id"] for r in rows} | {r["routine_activity_id"] for r in rows}
		ids |= {q["user_id"] for q in quality_rows or []} | {q["record_id"] for q in quality_rows or []}
		ids |= {p["user_id"] for p in pattern_rows or []}
		keys = clean_keys(source_keys)
		pattern = _key_pattern(source_keys)
		out["source_user_key_exposed"] = sum(1 for x in ids if isinstance(x, str) and pattern and pattern.search(norm_text(x)))
	return out
