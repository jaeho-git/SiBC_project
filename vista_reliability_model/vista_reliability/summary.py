"""Summary layer (plan 6.5): QA score, decision confidence index, final label.

Formulas, weights and caps are the SiBC ones (agent summary features). The
difference is the final decision: it is the scoring label, lowered one step
only for a score-based ``use`` / ``use_with_caution`` whose decision
confidence index is below 0.40. It is never raised.
"""

from __future__ import annotations

import math

ALIGN_SCORE = {"exact_window": 1.0, "same_day_only": 0.65, "weak_alignment": 0.35, "no_evidence": 0.0, "missing": 0.0}
CRITICAL_ROLES = {"step", "activity", "hr", "heartrate", "heart_rate"}
RANK = {"exclude": 0, "do_not_use": 0, "recheck": 1, "context_only": 1, "use_with_caution": 2, "use": 3}
LOWER = {"use": "use_with_caution", "use_with_caution": "recheck"}
FINAL_NAME = {"exclude": "do_not_use"}


def _num(x) -> float:
	return 0.0 if x is None or (isinstance(x, float) and math.isnan(x)) else float(x)


def band(value: float | None, cuts: tuple[float, float], labels: tuple[str, str, str], null: str) -> str:
	if value is None or (isinstance(value, float) and math.isnan(value)):
		return null
	return labels[0] if value < cuts[0] else (labels[1] if value < cuts[1] else labels[2])


def dci_band(value: float | None) -> str:
	if value is None:
		return "not_applicable"
	if value < 0.40:
		return "very_low"
	if value < 0.60:
		return "low"
	if value < 0.80:
		return "moderate"
	return "high"


def add_summary(row: dict, active_domains: set[str]) -> None:
	"""Fill qa_score, decision_confidence_index and final_decision in place."""
	available = {x for x in row["available_evidence_roles"].split("|") if x}
	missing = {x for x in row["missing_evidence_roles"].split("|") if x}
	eligible = row["score_eligible_yn"] == "Y"
	official = row["target_domain"] in active_domains
	total = len(available | missing)
	role_score = len(available) / total if total else None
	time_score = ALIGN_SCORE.get(row["time_alignment_quality"])
	critical_missing = row["target_domain"] == "exercise" and bool(CRITICAL_ROLES & missing) and not (CRITICAL_ROLES & available)
	evidence = row["evidence_strength_score"]

	qa = 0.35 * _num(evidence) + 0.25 * _num(time_score) + 0.20 * float(eligible) + 0.20 * _num(role_score)
	qa = min(max(qa, 0.0), 1.0)
	for cond, cap in ((not eligible, 0.39), (not official, 0.49), (critical_missing, 0.59)):
		if cond:
			qa = min(qa, cap)
	row["qa_score"] = round(qa, 4)
	row["qa_grade"] = band(qa, (0.50, 0.80), ("low", "medium", "high"), "not_applicable")

	dci = (
		0.35 * _num(row["reliability_score"])
		+ 0.20 * _num(row["confidence"])
		+ 0.20 * qa
		+ 0.15 * _num(evidence)
		+ 0.10 * _num(time_score)
		- 0.15 * _num(row["unreliability_score"])
		- 0.10 * _num(row["anomaly_score"])
		- 0.10 * float(critical_missing)
		- 0.10 * float(not eligible)
		- 0.05 * float(not official)
	)
	dci = min(max(dci, 0.0), 1.0)
	caps = []
	for name, cond, cap in (
		("score_ineligible_cap", not eligible, 0.39),
		("qa_low_cap", row["qa_grade"] == "low", 0.49),
		("qa_medium_cap", row["qa_grade"] == "medium", 0.79),
		("critical_evidence_missing_cap", critical_missing, 0.59),
		("unsupported_domain_cap", not official, 0.49),
	):
		if cond and dci > cap:
			dci = cap
			caps.append(name)
	row["decision_confidence_index"] = round(dci, 4)
	row["decision_confidence_band"] = dci_band(dci)
	row["decision_confidence_caps"] = "|".join(caps)

	label = row["scoring_label"]
	final = label
	if row["decision_basis"] == "score" and label in ("use", "use_with_caution") and dci < 0.40:
		final = LOWER[label]
		row["reason_code"] = row["reason_code"] + "|lowered_very_low_decision_confidence"
	row["final_decision"] = FINAL_NAME.get(final, final)


def rank(label: str) -> int:
	"""Order of labels for the 'never raised' safety check."""
	return RANK[label]
