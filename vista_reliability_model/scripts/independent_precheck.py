"""Pre-scoring check of the independent data sets (docs/INDEPENDENT_VALIDATION_PLAN.md 3, 4.3, 5).

Counts are taken from the generated files only (inputs and truth), never from model output.
Writes 01_Results/independent/precheck.json with the sample counts, the scenario
differences computed with the plan's formulas, pass/fail of each condition and the
SHA-256 of every data file. ``scripts/evaluate_independent.py`` refuses to give a
verdict unless this check passed and the files still have the recorded hashes.

Usage:
	uv run python scripts/independent_precheck.py [--root 00_Data/independent]
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import statistics
import sys
from collections import defaultdict
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WALK = {"walk", "stairs", "aerobic_steps"}
SCENARIOS = ["ind_core", "ind_partial", "ind_active_liar", "ind_irregular", "ind_sparse_late", "ind_low_active", "ind_phone_left"]
FILES = ["users.csv", "routine_catalog.csv", "routine_answers.csv", "step_snapshots.csv", "manual_records.csv",
         "persona_truth.csv", "persona_manual_truth.csv", "persona_users.csv"]
MIN = {"ind_core": (1500, 300, 200)}  # true walking Y, false walking Y, users with walking answers (plan 5)
MIN_OTHER = (400, 100, 60)
MIN_USERS = {"ind_core": 1000}  # others 300 (plan 4.3)


def read(path: Path) -> list[dict]:
	with path.open(encoding="utf-8-sig", newline="") as handle:
		return list(csv.DictReader(handle))


def sha256(path: Path) -> str:
	h = hashlib.sha256()
	with path.open("rb") as handle:
		for chunk in iter(lambda: handle.read(1 << 20), b""):
			h.update(chunk)
	return h.hexdigest()


def ts(s: str) -> datetime:
	return datetime.fromisoformat(s)


def integrity(folder: Path) -> dict:
	"""Plan 5: inputs must be well formed before anything is counted."""
	sys.path.insert(0, str(ROOT))
	from vista_reliability.data import load_dataset  # format checker of the model's input contract

	report = load_dataset(folder).report
	ans = read(folder / "routine_answers.csv")
	truth_rows = read(folder / "persona_truth.csv")
	users = {r["user_id"] for r in read(folder / "users.csv")}
	ids = [a["routine_activity_id"] for a in ans]
	truth_ids = [t["routine_activity_id"] for t in truth_rows]
	dates = sorted({a["assigned_date"] for a in ans})
	offsets = {a["answered_at"][-6:] for a in ans if a["answered_at"]} | {a["delivered_at"][-6:] for a in ans if a["delivered_at"]}
	return {
		"format_issues": len(report.issues),
		"duplicate_assignment_ids": len(ids) - len(set(ids)),
		"duplicate_truth_ids": len(truth_ids) - len(set(truth_ids)),
		"assignments_without_truth": len(set(ids) - set(truth_ids)),
		"assignments_unknown_user": sum(a["user_id"] not in users for a in ans),
		"answered_without_time": sum(bool(a["answer_value"]) != bool(a["answered_at"]) for a in ans),
		"data_days": len(dates),
		"first_date": dates[0] if dates else None,
		"last_date": dates[-1] if dates else None,
		"time_offsets": sorted(offsets),
	}


def stats(folder: Path) -> dict:
	cat = {r["routine_code"]: r for r in read(folder / "routine_catalog.csv")}
	ans = read(folder / "routine_answers.csv")
	truth = {r["routine_activity_id"]: r for r in read(folder / "persona_truth.csv")}
	snaps = read(folder / "step_snapshots.csv")

	# daily total per user-day = largest cumulative value captured that day
	daily: dict[tuple[str, str], int] = {}
	opens: dict[tuple[str, str], int] = defaultdict(int)
	late_sync = 0
	for s in snaps:
		k = (s["user_id"], s["date"])
		daily[k] = max(daily.get(k, 0), int(s["cumulative_steps"]))
		opens[k] += 1
		if s.get("synced_at") and (ts(s["synced_at"]) - ts(s["captured_at"])).total_seconds() >= 3600:
			late_sync += 1
	by_user: dict[str, list[int]] = defaultdict(list)
	for (u, _), v in daily.items():
		by_user[u].append(v)

	walk_ans = [a for a in ans if cat.get(a["routine_code"], {}).get("behavior_type") in WALK
	            and a["answer_value"] in ("Y", "N") and a["answered_at"]]
	true_y = [a for a in walk_ans if a["answer_value"] == "Y" and truth[a["routine_activity_id"]]["did_true"] == "Y"]
	false_y = [a for a in walk_ans if a["answer_value"] == "Y" and truth[a["routine_activity_id"]]["did_true"] == "N"]
	walk_done = [a for a in ans if cat.get(a["routine_code"], {}).get("behavior_type") in WALK
	             and truth[a["routine_activity_id"]]["did_true"] == "Y"]

	def rec(a):  # a blank or bad value is not "phone left": it makes the share undefined
		try:
			return float(truth[a["routine_activity_id"]]["recorded_walk_steps"])
		except (KeyError, TypeError, ValueError):
			return None

	walk_truth_blank = sum(rec(a) is None for a in walk_done)

	# active liar: over_report false walking Y on a day in the user's top 30% of daily totals
	over = [a for a in false_y if truth[a["routine_activity_id"]].get("answer_behavior") == "over_report"]
	top = 0
	for a in over:
		days = sorted(by_user.get(a["user_id"], []))
		v = daily.get((a["user_id"], a["assigned_date"]))
		if days and v is not None and sum(d < v for d in days) / len(days) >= 0.70:
			top += 1
	answered = [a for a in ans if a["answered_at"]]
	late_ans = [a for a in answered if ts(a["answered_at"]).date().isoformat() > a["assigned_date"]]
	users = {r["user_id"] for r in read(folder / "users.csv")}
	n_days = len({a["assigned_date"] for a in ans}) or 1  # the fixed data period, not days with snapshots
	total_opens: dict[str, int] = defaultdict(int)
	for (u, _), n in opens.items():
		total_opens[u] += n
	user_open_rate = {u: total_opens.get(u, 0) / n_days for u in users}  # app opens per data day

	def cv(v):
		return statistics.pstdev(v) / statistics.mean(v) if len(v) >= 7 and statistics.mean(v) > 0 else None

	cvs = [c for c in (cv(v) for v in by_user.values()) if c is not None]
	return {
		"users": len(users),
		"assignments": len(ans),
		"answered": len(answered),
		"exercise_answered": sum(a["domain"] == "exercise" for a in answered),
		"walk_answers": len(walk_ans),
		"walk_share_of_exercise_answers": len(walk_ans) / max(1, sum(a["domain"] == "exercise" for a in answered)),
		"true_walk_y": len(true_y),
		"false_walk_y": len(false_y),
		"users_with_walk_answers": len({a["user_id"] for a in walk_ans}),
		"answer_behavior_share": {b: n / len(answered) for b, n in _count(truth[a["routine_activity_id"]].get("answer_behavior", "") for a in answered).items()},
		# scenario differences (plan 4.3, formulas fixed here)
		"walk_truth_blank_recorded_steps": walk_truth_blank + sum(rec(a) is None for a in false_y),
		"false_y_with_recorded_steps_share": sum((rec(a) or 0) > 0 for a in false_y) / len(false_y) if false_y else None,
		"over_report_false_walk_y": len(over),
		"over_report_false_y_on_top30_day_share": top / len(over) if over else None,
		"mean_user_daily_cv": statistics.mean(cvs) if cvs else None,
		"users_open_le_1_per_day_share": sum(r <= 1 for r in user_open_rate.values()) / len(users) if users else None,
		"late_sync_share": late_sync / len(snaps) if snaps else None,
		"late_answer_share": len(late_ans) / len(answered) if answered else None,
		"mean_user_daily_steps": statistics.mean(statistics.mean(v) for v in by_user.values()) if by_user else None,
		"done_walk_unrecorded_share": sum(rec(a) == 0 for a in walk_done) / len(walk_done) if walk_done else None,
	}


def _count(it):
	out: dict[str, int] = defaultdict(int)
	for x in it:
		out[x] += 1
	return dict(out)


def conditions(name: str, s: dict, core: dict, integ: dict) -> dict:
	"""Plan 4.3 and 5 conditions; a missing value (empty denominator) or a missing or zero reference fails."""
	t, f, u = MIN.get(name, MIN_OTHER)
	c = {
		"format_issues==0": integ["format_issues"] == 0,
		"unique_ids_and_truth": integ["duplicate_assignment_ids"] == 0 and integ["duplicate_truth_ids"] == 0
		and integ["assignments_without_truth"] == 0 and integ["assignments_unknown_user"] == 0
		and integ["answered_without_time"] == 0,
		"data_days==56": integ["data_days"] == 56,
		"time_offset_+08:00": integ["time_offsets"] == ["+08:00"],
		f"users>={MIN_USERS.get(name, 300)}": s["users"] >= MIN_USERS.get(name, 300),
		"walk_truth_recorded_steps_present": s["walk_truth_blank_recorded_steps"] == 0,
		"min_true_walk_y": s["true_walk_y"] >= t, "min_false_walk_y": s["false_walk_y"] >= f,
		"min_users_with_walk_answers": s["users_with_walk_answers"] >= u,
	}

	def ge(x, y):
		return x is not None and y is not None and y > 0 and x >= y

	def le(x, y):
		return x is not None and y is not None and y > 0 and x <= y

	if name == "ind_partial":
		c["false_y_with_recorded_steps_share>=0.5"] = ge(s["false_y_with_recorded_steps_share"], 0.5)
	elif name == "ind_active_liar":
		c["over_report_false_walk_y>=30"] = s["over_report_false_walk_y"] >= 30
		c["over_report_false_y_on_top30_day_share>=0.5"] = ge(s["over_report_false_y_on_top30_day_share"], 0.5)
	elif name == "ind_irregular":
		c["mean_user_daily_cv>=1.5x_core"] = ge(s["mean_user_daily_cv"], None if core["mean_user_daily_cv"] is None else 1.5 * core["mean_user_daily_cv"])
	elif name == "ind_sparse_late":
		c["users_open_le_1_per_day_share>=0.5"] = ge(s["users_open_le_1_per_day_share"], 0.5)
		c["late_sync_share>=0.3"] = ge(s["late_sync_share"], 0.3)
		ref = core["late_answer_share"]
		c["late_answer_share>=2x_core_and>=0.2"] = ref is not None and ge(s["late_answer_share"], max(0.2, 2 * ref))
	elif name == "ind_low_active":
		c["mean_user_daily_steps<=0.6x_core"] = le(s["mean_user_daily_steps"], None if core["mean_user_daily_steps"] is None else 0.6 * core["mean_user_daily_steps"])
	elif name == "ind_phone_left":
		c["done_walk_unrecorded_share>=0.4"] = ge(s["done_walk_unrecorded_share"], 0.4)
	return c


def main() -> None:
	ap = argparse.ArgumentParser()
	ap.add_argument("--root", default="00_Data/independent")
	args = ap.parse_args()
	root = (ROOT / args.root).resolve()
	all_stats = {n: stats(root / n) for n in SCENARIOS}
	out = {"data_root": str(root), "checked_at": datetime.now().astimezone().isoformat(), "scenarios": {}, "all_pass": True}
	for n in SCENARIOS:
		integ = integrity(root / n)
		cond = conditions(n, all_stats[n], all_stats["ind_core"], integ)
		ok = all(cond.values())
		out["all_pass"] &= ok
		out["scenarios"][n] = {"integrity": integ, "stats": all_stats[n], "conditions": cond, "pass": ok,
		                       "sha256": {f: sha256(root / n / f) for f in FILES}}
		print(n, "PASS" if ok else "FAIL", {k: v for k, v in cond.items() if not v})
	dest = ROOT / "01_Results" / "independent"
	dest.mkdir(parents=True, exist_ok=True)
	text = json.dumps(out, ensure_ascii=False, indent=1)
	# keep every check: a new file per run, plus precheck.json as the latest
	(dest / f"precheck_{datetime.now().strftime('%Y%m%dT%H%M%S')}.json").write_text(text, encoding="utf-8")
	(dest / "precheck.json").write_text(text, encoding="utf-8")
	print("all_pass:", out["all_pass"])


if __name__ == "__main__":
	main()
