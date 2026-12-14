"""Generate the persona data set in the plan's section 4 formats.

Default: 200 users, 8 weeks, base scenario (the user count chosen after the
sample-size simulation). Every value is an assumption (plan section 8), not a
measurement, and the truth files must never be given to the model.

Usage:
	uv run python scripts/generate_persona.py [--users 200] [--weeks 8] [--scenario base] [--seed 20261211]

Inputs: 00_Data/derived/routine_catalog.csv, 00_Data/derived/assignment_profile.json
Outputs: 00_Data/persona/<scenario>_<users>u_<weeks>w/ (git-ignored)
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

from sample_size_sim import SCENARIOS, load_inputs  # noqa: E402
from vista_reliability.input_quality import check_user_records  # noqa: E402
from vista_reliability.persona import RoutinePlan, WalkTemplate, simulate_user  # noqa: E402
from vista_reliability.scoring import score_user  # noqa: E402

TZ = timezone(timedelta(hours=8))  # Asia/Shanghai
START = date(2026, 1, 5)  # first persona day (a Monday); any fixed date works
DELIVERY_MIN = 7 * 60  # routines shown at 07:00 (an hour before an earlier window)
UNIT = {"weight": "kg", "bp": "mmHg", "glucose": "mmol/L"}


def ts(day: int, minute: float) -> str:
	base = datetime.combine(START, datetime.min.time(), tzinfo=TZ)
	return (base + timedelta(days=day, seconds=round(minute * 60))).isoformat()


def day_str(day: int) -> str:
	return (START + timedelta(days=day)).isoformat()


def load_catalog() -> tuple[list[dict], dict]:
	with (ROOT / "00_Data" / "derived" / "routine_catalog.csv").open(encoding="utf-8-sig") as handle:
		rows = list(csv.DictReader(handle))
	profile = json.loads((ROOT / "00_Data" / "derived" / "assignment_profile.json").read_text(encoding="utf-8"))
	return rows, profile


def make_plan(rows: list[dict], profile: dict, rng: np.random.Generator) -> RoutinePlan:
	templates: dict = {}
	for group in ("exercise:other", "diet:other", "sleep:other"):
		domain = group.split(":")[0]
		tpls = [
			WalkTemplate(
				routine_id=r["routine_id"], title=r["title"], behavior_type=r["behavior_type"],
				duration_minutes=int(r["duration_minutes"]) if r["duration_minutes"] else None,
				window_minutes=int(r["window_minutes"]) if r["window_minutes"] else None,
				start_hours=[float(x) for x in r["window_start_hours"].split(";") if x],
				weight=float(r["n_source_rows"]),
			)
			for r in rows
			if r["domain"] == domain and r["step_verifiable"] == "N"
		]
		w = np.array([t.weight for t in tpls], dtype=float)
		templates[group] = (tpls, w / w.sum())
	day_counts = {}
	for group, counts in profile["per_user_day_count"].items():
		if group == "exercise:step":
			continue  # walk-type routines come from the walk stream of simulate_user
		ks = np.array([int(k) for k in counts], dtype=int)
		p = np.array(list(counts.values()), dtype=float)
		day_counts[group] = (ks, p / p.sum())
	return RoutinePlan(templates=templates, day_counts=day_counts, rng=rng)


def answer_behavior(answer_type: str, did: bool, answer: bool | None) -> str:
	if answer is None:
		return ""
	if answer_type == "all_y":
		return "always_yes"
	if answer_type == "over" and answer and not did:
		return "over_report"
	return "honest"


def write_csv(path: Path, header: list[str], rows: list[list]) -> None:
	with path.open("w", encoding="utf-8", newline="") as handle:
		w = csv.writer(handle)
		w.writerow(header)
		w.writerows(rows)


def main() -> None:
	ap = argparse.ArgumentParser()
	ap.add_argument("--users", type=int, default=200)
	ap.add_argument("--weeks", type=int, default=8)
	ap.add_argument("--scenario", default="base", choices=sorted(SCENARIOS))
	ap.add_argument("--seed", type=int, default=20261211)
	args = ap.parse_args()

	catalog, profile = load_catalog()
	by_id = {r["routine_id"]: r for r in catalog}
	walk_templates, shares, other_rate = load_inputs()
	cfg = SCENARIOS[args.scenario]
	cfg = type(cfg)(**{**cfg.__dict__, "weeks": args.weeks})
	rng = np.random.default_rng(args.seed)
	plan = make_plan(catalog, profile, np.random.default_rng(args.seed + 1))
	out = ROOT / "00_Data" / "persona" / f"{args.scenario}_{args.users}u_{args.weeks}w"
	out.mkdir(parents=True, exist_ok=True)

	users = [simulate_user(i + 1, rng, cfg, walk_templates, shares, other_rate, plan=plan) for i in range(args.users)]
	days = args.weeks * 7

	user_rows, persona_user_rows, answer_rows, truth_rows, snap_rows, manual_rows, manual_truth = [], [], [], [], [], [], []
	used_codes: set[str] = set()
	n_act = 0
	n_censored = 0
	for u in users:
		uid = f"VU{int(u.user_id[2:]):04d}"
		user_rows.append([uid, "Asia/Shanghai", ts(0, 8 * 60), "phone", "snapshot"])
		t = u.traits
		unit_user = any(r["error"] == "unit_user" for r in u.manual)
		round05 = bool(u.manual and u.manual[0]["round05_user"])
		persona_user_rows.append([
			uid, args.scenario, t["answer_type"], t["app_type"], t["carry_type"], round(t["walk_share"], 4),
			round(t["p_do"], 3), round(t["p_resp"], 3), round(t["mean_steps"]), t["manual_habit"] or "", int(unit_user), int(round05),
		])
		rows = sorted(u.walk + u.other_rows, key=lambda r: (r["day"], r["routine_id"]))
		for r in rows:
			n_act += 1
			rid = f"RA{n_act:07d}"
			cat = by_id[r["routine_id"]]
			used_codes.add(r["routine_id"])
			ws = we = ""
			delivered = DELIVERY_MIN
			if r["window"] is not None:
				ws, we = ts(r["day"], r["window"][0]), ts(r["day"], r["window"][1])
				delivered = min(DELIVERY_MIN, r["window"][0] - 60)  # early windows are shown an hour before they open
			answered_at = value = raw = ""
			if r["answered"] and r["day"] + r["answer_lag"] >= days:
				# entered after the data cut: not in the export, so unanswered everywhere
				# (CSV, truth file and the draft-rule summary below)
				n_censored += 1
				r.update(answered=False, answer=None, answer_lag=None, answer_time=None)
			if r["answered"]:
				answered_at = ts(r["day"] + r["answer_lag"], r["answer_time"])
				value = "Y" if r["answer"] else "N"
				payload = {"answer": value}
				if r["answer"] and "actual_minutes" in cat["answer_inputs"]:
					payload["actual_minutes"] = int(cat["duration_minutes"] or 0) or None
				raw = json.dumps(payload, ensure_ascii=False)
			answer_rows.append([
				rid, uid, r["routine_id"], cat["domain"], day_str(r["day"]), ts(r["day"], max(delivered, 0.0)), ws, we,
				answered_at, value, raw,
			])
			truth_rows.append([
				rid, "Y" if r["did"] else "N", answer_behavior(t["answer_type"], r["did"], r["answer"]),
				round(r.get("recorded_walk_steps", 0.0)) if cat["step_verifiable"] == "Y" else "",
			])
		for d in range(days):
			for tm, v in zip(u.snap_times[d], u.snap_values[d]):
				stamp = ts(d, float(tm))
				snap_rows.append([uid, day_str(d), stamp, int(v), "phone", stamp])
		for rec in u.manual:
			mid = f"MR{len(manual_rows) + 1:07d}"
			item = rec["item"]
			ctx = ""
			if item == "glucose":
				ctx = "fasting" if rec["measured_min"] < 10 * 60 else "random"
			entered = ts(rec["entered_day"], rec["entered_min"])
			manual_rows.append([
				mid, uid, item, ts(rec["measured_day"], rec["measured_min"]), entered, rec["value_1"],
				"" if rec["value_2"] is None else rec["value_2"], "", UNIT[item], ctx, "manual", "N", "", entered,
			])
			manual_truth.append([mid, "" if rec["error"] == "none" else rec["error"], rec["true_1"], "" if rec["true_2"] is None else rec["true_2"]])

	write_csv(out / "users.csv", ["user_id", "timezone", "enrolled_at", "step_source", "step_granularity"], user_rows)
	write_csv(
		out / "routine_catalog.csv",
		["routine_code", "domain", "behavior_type", "title", "question_text", "answer_type", "answer_inputs",
		 "duration_minutes", "window_minutes", "time_slot", "step_verifiable", "active_yn"],
		[[r["routine_id"], r["domain"], r["behavior_type"], r["title"], r["question"], "binary", r["answer_inputs"],
		  r["duration_minutes"], r["window_minutes"], r["time_slot"], r["step_verifiable"], "Y"]
		 for r in catalog if r["routine_id"] in used_codes],
	)
	write_csv(
		out / "routine_answers.csv",
		["routine_activity_id", "user_id", "routine_code", "domain", "assigned_date", "delivered_at",
		 "window_start_at", "window_end_at", "answered_at", "answer_value", "answer_raw"],
		answer_rows,
	)
	write_csv(out / "step_snapshots.csv", ["user_id", "date", "captured_at", "cumulative_steps", "source", "synced_at"], snap_rows)
	write_csv(
		out / "manual_records.csv",
		["record_id", "user_id", "item", "measured_at", "entered_at", "value_1", "value_2", "pulse", "unit",
		 "glucose_context", "input_method", "edited_yn", "updated_at", "synced_at"],
		manual_rows,
	)
	write_csv(out / "persona_truth.csv", ["routine_activity_id", "did_true", "answer_behavior", "recorded_walk_steps"], truth_rows)
	write_csv(out / "persona_manual_truth.csv", ["record_id", "injected_error", "true_value_1", "true_value_2"], manual_truth)
	write_csv(
		out / "persona_users.csv",
		["user_id", "scenario", "answer_type", "app_open_type", "phone_carry_type", "walk_day_share", "p_do",
		 "p_respond", "mean_steps", "manual_habit", "unit_user", "round05_user"],
		persona_user_rows,
	)

	# --- quick summary with the draft rule (same as the sample-size run)
	scored = [x for u in users for x in score_user(u)]
	labels = Counter(x["label"] for x in scored)
	q_status = Counter()
	for u in users:
		res, _ = check_user_records(u.manual)
		q_status.update(r["status"] for r in res)
	summary = {
		"scenario": args.scenario, "users": args.users, "weeks": args.weeks, "seed": args.seed,
		"assignments": len(answer_rows),
		"assignments_by_domain": dict(Counter(r[3] for r in answer_rows)),
		"answered": sum(1 for r in answer_rows if r[9]),
		"walk_type_assignments": sum(len(u.walk) for u in users),
		"users_with_walk_answer": sum(1 for u in users if any(w["answered"] for w in u.walk)),
		"answers_after_data_cut": n_censored,
		"step_snapshots": len(snap_rows),
		"manual_records": len(manual_rows),
		"manual_errors": dict(Counter(r[1] or "none" for r in manual_truth)),
		"draft_rule_labels_walk_answers": dict(labels),
		"input_check_status": dict(q_status),
		"routines_used": len(used_codes),
	}
	(out / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")
	print(json.dumps(summary, ensure_ascii=False, indent=1))
	print("written", out)


if __name__ == "__main__":
	main()
