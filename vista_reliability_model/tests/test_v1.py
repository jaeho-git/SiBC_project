"""Format checker, V1 model and input-quality tests (plan 11.1 stages 4-5).

The fixture is built from the example rows of plan section 4 plus the history
that the 4.8 hand calculation assumes.
"""

from __future__ import annotations

import csv
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest

from vista_reliability.contracts import SPECS, check_dataset
from vista_reliability.data import first_judgment, load_dataset, local_time_at, minutes_from_midnight, next_batch
from vista_reliability.input_quality import run_input_quality
from vista_reliability.model import latest_rows, run, strong_walk_support
from vista_reliability.safety import CHECKS, run_checks

TZ = timezone(timedelta(hours=8))
ACTIVE = {"exercise"}
ROOT = Path(__file__).resolve().parents[1]


def ts(d: date, hh: int, mm: int, ss: int = 0) -> str:
	return datetime(d.year, d.month, d.day, hh, mm, ss, tzinfo=TZ).isoformat()


def write(folder: Path, table: str, rows: list[dict], extra: list[str] | None = None) -> None:
	cols = list(SPECS[table]) + (extra or [])
	with (folder / f"{table}.csv").open("w", encoding="utf-8", newline="") as h:
		w = csv.DictWriter(h, fieldnames=cols)
		w.writeheader()
		for r in rows:
			w.writerow({c: r.get(c, "") for c in cols})


BASE_X = [500, 600, 700, 800, 850, 900, 900, 900, 950, 1000, 1100, 1200, 1500, 2500]  # median 900, 13 of 14 <= 1870
D = date(2026, 1, 12)


def plan_fixture(folder: Path) -> None:
	write(folder, "users", [
		{"user_id": u, "timezone": "Asia/Shanghai", "enrolled_at": "2025-12-22T08:00:00+08:00", "step_source": "phone", "step_granularity": "snapshot"}
		for u in ("VU0001", "VU0002", "VU0003")
	])
	write(folder, "routine_catalog", [
		{"routine_code": "VR0025", "domain": "exercise", "behavior_type": "walk", "title": "10분 걷기", "question_text": "오늘 10분 걷기를 완료하셨나요?",
		 "answer_type": "binary", "answer_inputs": "select_yn|range:actual_minutes", "duration_minutes": "10", "window_minutes": "10",
		 "time_slot": "afternoon", "step_verifiable": "Y", "active_yn": "Y"},
		{"routine_code": "EX_CHAIR_SQUAT_10", "domain": "exercise", "behavior_type": "strength", "title": "의자 스쿼트 10회",
		 "question_text": "오늘 의자 스쿼트 10회를 하셨나요?", "answer_type": "binary", "answer_inputs": "select_yn", "time_slot": "evening",
		 "step_verifiable": "N", "active_yn": "Y"},
		{"routine_code": "DT_NO_SUGAR_DRINK", "domain": "diet", "behavior_type": "other", "title": "단 음료 안 마시기",
		 "question_text": "오늘 단 음료를 마시지 않으셨나요?", "answer_type": "binary", "answer_inputs": "select_yn", "step_verifiable": "N", "active_yn": "Y"},
	])
	win = {"window_start_at": ts(D, 18, 0), "window_end_at": ts(D, 18, 10)}
	write(folder, "routine_answers", [
		{"routine_activity_id": "RA0000101", "user_id": "VU0001", "routine_code": "VR0025", "domain": "exercise", "assigned_date": D.isoformat(),
		 "delivered_at": ts(D, 7, 0), **win, "answered_at": ts(D, 19, 40), "answer_value": "Y", "answer_raw": '{"answer": "Y", "actual_minutes": 10}'},
		{"routine_activity_id": "RA0000102", "user_id": "VU0001", "routine_code": "EX_CHAIR_SQUAT_10", "domain": "exercise", "assigned_date": D.isoformat(),
		 "delivered_at": ts(D, 7, 0), "answered_at": ts(D + timedelta(days=1), 8, 5), "answer_value": "Y", "answer_raw": '{"answer": "Y"}'},
		{"routine_activity_id": "RA0000103", "user_id": "VU0001", "routine_code": "DT_NO_SUGAR_DRINK", "domain": "diet", "assigned_date": D.isoformat(),
		 "delivered_at": ts(D, 7, 0), "answered_at": ts(D, 21, 42), "answer_value": "N", "answer_raw": '{"answer": "N"}'},
		{"routine_activity_id": "RA0000104", "user_id": "VU0002", "routine_code": "VR0025", "domain": "exercise", "assigned_date": D.isoformat(),
		 "delivered_at": ts(D, 7, 0), **win},
	])
	snaps = []
	for k in range(21):  # enrolment day .. day before target
		d = date(2025, 12, 22) + timedelta(days=k)
		if k < 7:  # app closed before 19:40: this bracket cannot be read
			snaps.append({"user_id": "VU0001", "date": d.isoformat(), "captured_at": ts(d, 12, 0), "cumulative_steps": "3000"})
			continue
		x = BASE_X[k - 7]
		snaps += [
			{"user_id": "VU0001", "date": d.isoformat(), "captured_at": ts(d, 17, 52), "cumulative_steps": "4000"},
			{"user_id": "VU0001", "date": d.isoformat(), "captured_at": ts(d, 19, 40), "cumulative_steps": str(4000 + x)},
		]
	for hh, mm, v in ((7, 31, 727), (17, 52, 4310), (19, 40, 6180)):
		snaps.append({"user_id": "VU0001", "date": D.isoformat(), "captured_at": ts(D, hh, mm), "cumulative_steps": str(v)})
	for s in snaps:
		s.update(source="phone", synced_at=s["captured_at"])
	write(folder, "step_snapshots", snaps)
	write(folder, "manual_records", [
		{"record_id": "MR0000001", "user_id": "VU0001", "item": "weight", "measured_at": ts(D, 7, 10), "entered_at": ts(D, 7, 12), "value_1": "68.4",
		 "unit": "kg", "input_method": "manual", "edited_yn": "N", "synced_at": ts(D, 7, 12, 5)},
		{"record_id": "MR0000002", "user_id": "VU0001", "item": "bp", "measured_at": ts(D, 7, 15), "entered_at": ts(D, 7, 16), "value_1": "128",
		 "value_2": "82", "pulse": "71", "unit": "mmHg", "input_method": "manual", "edited_yn": "N", "synced_at": ts(D, 7, 16, 4)},
		{"record_id": "MR0000003", "user_id": "VU0003", "item": "glucose", "measured_at": ts(D, 7, 5), "entered_at": ts(D, 7, 6), "value_1": "6.1",
		 "unit": "mmol/L", "glucose_context": "fasting", "input_method": "manual", "edited_yn": "N", "synced_at": ts(D, 7, 6, 3)},
		{"record_id": "MR0000004", "user_id": "VU0003", "item": "glucose", "measured_at": ts(D + timedelta(days=1), 7, 0),
		 "entered_at": ts(D + timedelta(days=1), 7, 1), "value_1": "110", "unit": "mmol/L", "glucose_context": "fasting", "input_method": "manual",
		 "edited_yn": "N", "synced_at": ts(D + timedelta(days=1), 7, 1, 2)},
		{"record_id": "MR0000005", "user_id": "VU0001", "item": "weight", "measured_at": ts(D + timedelta(days=1), 7, 8),
		 "entered_at": ts(D + timedelta(days=1), 7, 9), "value_1": "684", "unit": "kg", "input_method": "manual", "edited_yn": "N",
		 "synced_at": ts(D + timedelta(days=1), 7, 9, 3)},
	])


@pytest.fixture()
def plan_data(tmp_path: Path) -> Path:
	plan_fixture(tmp_path)
	return tmp_path


def by_id(rows: list[dict]) -> dict[str, dict]:
	return {r["routine_activity_id"]: r for r in rows}


# ---------------------------------------------------------------- format checker

def test_plan_examples_pass_format_check(plan_data: Path):
	assert check_dataset(plan_data).issues == []


def test_format_checker_catches_violations(plan_data: Path):
	path = plan_data / "routine_answers.csv"
	text = path.read_text(encoding="utf-8")
	text = text.replace("2026-01-12T19:40:00+08:00", "2026-01-12T19:40:00", 1)  # no offset
	text = text.replace("EX_CHAIR_SQUAT_10,exercise", "NO_SUCH_CODE,exercise", 1)
	path.write_text(text, encoding="utf-8")
	with (plan_data / "step_snapshots.csv").open("a", encoding="utf-8") as h:
		h.write(f"VU0001,{D.isoformat()},{ts(D, 20, 0)},5000,phone,{ts(D, 20, 0)}\n")  # cumulative falls
	with (plan_data / "manual_records.csv").open("a", encoding="utf-8") as h:
		h.write(f"MR0000001,VU0001,weight,{ts(D, 7, 10)},{ts(D, 7, 12)},70.0,,,kg,,manual,N,,{ts(D, 7, 12, 5)}\n")  # same key, other value
	rep = check_dataset(plan_data)
	codes = {(i.table, i.code) for i in rep.issues}
	assert ("routine_answers", "bad_timestamp") in codes
	assert ("routine_answers", "unknown_routine") in codes
	assert ("step_snapshots", "cumulative_decreases") in codes
	assert ("manual_records", "conflicting_duplicate") in codes
	# an unreadable answer time is an answer problem, not an assignment problem: the answer
	# never arrives and the assignment stays judgeable as missing_answer
	assert "RA0000102" in rep.bad_assignments and "RA0000101" not in rep.bad_assignments


def test_truth_column_in_input_is_flagged(plan_data: Path):
	rows = list(csv.DictReader((plan_data / "routine_answers.csv").open(encoding="utf-8")))
	for r in rows:
		r["did_true"] = "Y"
	write(plan_data, "routine_answers", rows, extra=["did_true"])
	ds = load_dataset(plan_data)
	rows_out, audits = run(ds, "T", active=ACTIVE)
	safety = run_checks(rows_out, audits, {}, ds.report, ACTIVE, set())
	assert safety["truth_leak"] == 1


# ---------------------------------------------------------------- V1 model

def test_hand_calculation_ra0000101(plan_data: Path):
	ds = load_dataset(plan_data)
	rows, _ = run(ds, "RUN01", active=ACTIVE)
	r = by_id(rows)["RA0000101"]
	assert r["evaluated_at"] == "2026-01-13T06:00:00+08:00"
	assert r["bracket_minutes"] == 108.0 and r["tight_window_yn"] == "N" and r["today_steps"] == 1870
	assert r["baseline_quality_label"] == "good_14d" and r["baseline_days"] == 14 and r["baseline_median_steps"] == 900.0
	assert r["baseline_rank"] == round(13 / 14, 4)
	assert r["change_index"] == 1.0 and r["evidence_strength_score"] == 1.0
	assert r["reliability_score"] == 1.0 and r["confidence"] == 1.0
	# 1,870 steps: above 13 of 14 baseline days (>= 0.90) and >= 2 x the 900 median -> strong support
	assert r["scoring_label"] == "use" and r["final_decision"] == "use"
	assert r["reason_code"] == "walk_strongly_supported" and r["decision_basis"] == "score"


def test_y_below_strong_support_stays_caution(plan_data: Path):
	rows = list(csv.DictReader((plan_data / "step_snapshots.csv").open(encoding="utf-8")))
	for r in rows:
		if r["captured_at"] == ts(D, 19, 40):
			r["cumulative_steps"] = str(4310 + 1500)  # 1,500 steps: high rank, but under 2 x 900
	write(plan_data, "step_snapshots", rows)
	r = by_id(run(load_dataset(plan_data), "RUN01", active=ACTIVE)[0])["RA0000101"]
	assert r["today_steps"] == 1500 and r["baseline_rank"] >= 0.90
	assert r["final_decision"] == "use_with_caution" and r["reason_code"] == "step_only_walk_supported"


def test_strong_walk_support_boundaries():
	assert strong_walk_support(0.90, 1800, 900)
	assert not strong_walk_support(0.8999, 1800, 900)
	assert not strong_walk_support(0.95, 1799, 900)
	assert not strong_walk_support(1.0, 500, 0)  # no usual steps to compare with
	assert not strong_walk_support(1.0, 0, 0)


def test_other_example_rows(plan_data: Path):
	rows = by_id(run(load_dataset(plan_data), "RUN01", active=ACTIVE)[0])
	assert (rows["RA0000102"]["final_decision"], rows["RA0000102"]["reason_code"]) == ("context_only", "not_step_verifiable_behavior")
	assert (rows["RA0000103"]["final_decision"], rows["RA0000103"]["reason_code"]) == ("context_only", "domain_not_active")
	assert (rows["RA0000104"]["final_decision"], rows["RA0000104"]["reason_code"]) == ("do_not_use", "missing_answer")
	assert rows["RA0000102"]["score_eligible_yn"] == "N" and rows["RA0000102"]["reliability_score"] is None


def test_safety_checks_are_zero(plan_data: Path):
	ds = load_dataset(plan_data)
	rows, audits = run(ds, "RUN01", active=ACTIVE)
	answered = {a.routine_activity_id: a.answered_at for a in ds.assignments}
	assert all(v == 0 for v in run_checks(rows, audits, answered, ds.report, ACTIVE, {"VU0001-raw-key"}, dataset=ds, run_id="RUN01").values())
	# without the input data the measurement check cannot run: the run is not usable
	assert run_checks(rows, audits, answered, ds.report, ACTIVE, {"VU0001-raw-key"})["measure_use_without_ok_record"] == 1


def test_batch_ignores_late_arriving_data_and_unentered_answers(plan_data: Path):
	path = plan_data / "step_snapshots.csv"
	rows = list(csv.DictReader(path.open(encoding="utf-8")))
	for r in rows:
		if r["date"] == D.isoformat() and r["captured_at"].startswith("2026-01-12T19:40"):
			r["synced_at"] = ts(D + timedelta(days=1), 9, 0)  # arrives after the 06:00 batch
	write(plan_data, "step_snapshots", rows)
	ds = load_dataset(plan_data)
	as_of = datetime(2026, 1, 13, 6, 0, tzinfo=TZ)
	out = by_id(run(ds, "B1", mode="batch", as_of=as_of, active=ACTIVE)[0])
	r = out["RA0000101"]
	assert r["evidence_status"] == "no_snapshot_after_window" and r["final_decision"] == "recheck"
	# RA0000102 was answered the next day at 08:05: not yet entered at 06:00
	assert out["RA0000102"]["response_polarity"] == "missing" and out["RA0000102"]["final_decision"] == "do_not_use"


def test_answer_inside_and_before_window(plan_data: Path):
	path = plan_data / "routine_answers.csv"
	rows = list(csv.DictReader(path.open(encoding="utf-8")))
	rows[0]["answered_at"] = ts(D, 18, 5)  # inside 18:00-18:10
	extra = dict(rows[0], routine_activity_id="RA0000105", answered_at=ts(D, 17, 0))  # before the window
	write(plan_data, "routine_answers", rows + [extra])
	snaps = list(csv.DictReader((plan_data / "step_snapshots.csv").open(encoding="utf-8")))
	for hh, mm, v in ((18, 5, 5000), (17, 0, 4100)):
		snaps.append({"user_id": "VU0001", "date": D.isoformat(), "captured_at": ts(D, hh, mm), "cumulative_steps": str(v), "source": "phone", "synced_at": ts(D, hh, mm)})
	write(plan_data, "step_snapshots", snaps)
	out = by_id(run(load_dataset(plan_data), "R", active=ACTIVE)[0])
	inside = out["RA0000101"]
	assert inside["bracket_end_at"] == ts(D, 18, 5) and inside["tight_window_yn"] == "Y"
	before = out["RA0000105"]
	assert before["bracket_start_at"] == ts(D, 0, 0) and before["bracket_end_at"] == ts(D, 17, 0) and before["tight_window_yn"] == "N"


def test_n_rule_zero_median_is_not_contradicted(plan_data: Path):
	path = plan_data / "routine_answers.csv"
	rows = list(csv.DictReader(path.open(encoding="utf-8")))
	rows[0]["answer_value"] = "N"
	rows[0]["answer_raw"] = '{"answer": "N"}'
	write(plan_data, "routine_answers", rows)
	snaps = list(csv.DictReader((plan_data / "step_snapshots.csv").open(encoding="utf-8")))
	for s in snaps:
		s["cumulative_steps"] = "0"  # no steps at all, any day
	write(plan_data, "step_snapshots", snaps)
	r = by_id(run(load_dataset(plan_data), "R", active=ACTIVE)[0])["RA0000101"]
	assert r["today_steps"] == 0 and r["baseline_rank"] == 0.0  # 0 steps never ranks high
	assert r["reason_code"] == "n_not_contradicted" and r["final_decision"] == "use_with_caution" and r["decision_basis"] == "rule"


def test_n_rule_clear_increase_is_contradicted(plan_data: Path):
	path = plan_data / "routine_answers.csv"
	rows = list(csv.DictReader(path.open(encoding="utf-8")))
	rows[0]["answer_value"] = "N"
	write(plan_data, "routine_answers", rows)
	r = by_id(run(load_dataset(plan_data), "R", active=ACTIVE)[0])["RA0000101"]
	# rank 13/14 = 0.93 >= 0.90 and 1870 >= 1.3 x 900
	assert r["reason_code"] == "n_contradicted" and r["final_decision"] == "recheck"
	assert r["reliability_score"] == round(0.25 - 0.10 * 1.0, 4)


def test_judgment_time_for_late_answer():
	zone = load_zone()
	assert first_judgment(D, zone).isoformat() == "2026-01-13T06:00:00+08:00"
	late = datetime(2026, 1, 14, 8, 5, tzinfo=TZ)
	assert next_batch(late, zone).isoformat() == "2026-01-15T06:00:00+08:00"


def load_zone():
	from zoneinfo import ZoneInfo

	return ZoneInfo("Asia/Shanghai")


# ---------------------------------------------------------------- input quality

def test_input_quality_examples_4_9(plan_data: Path):
	ds = load_dataset(plan_data)
	rows, patterns, _ = run_input_quality(ds, "RUN01", datetime(2026, 1, 14, 6, 0, tzinfo=TZ))
	q = {r["record_id"]: r for r in rows}
	assert (q["MR0000004"]["status"], q["MR0000004"]["reasons"]) == ("invalid", "glucose_mgdl_suspect|glucose_out_of_range")
	assert (q["MR0000004"]["history_n"], q["MR0000004"]["history_median"]) == (1, 6.1)
	assert (q["MR0000005"]["status"], q["MR0000005"]["reasons"]) == ("invalid", "digit_suspect|weight_out_of_range")
	assert (q["MR0000005"]["history_n"], q["MR0000005"]["history_median"]) == (1, 68.4)
	assert q["MR0000001"]["status"] == "ok" and len(patterns) == 2


def test_input_quality_converts_units_and_respects_batch_time(plan_data: Path):
	path = plan_data / "manual_records.csv"
	rows = list(csv.DictReader(path.open(encoding="utf-8")))
	rows[3]["unit"] = "mg/dL"  # MR0000004 entered in mg/dL explicitly
	write(plan_data, "manual_records", rows)
	ds = load_dataset(plan_data)
	q = {r["record_id"]: r for r in run_input_quality(ds, "R", datetime(2026, 1, 14, 6, 0, tzinfo=TZ))[0]}
	assert q["MR0000004"]["status"] == "ok" and q["MR0000004"]["normalized_value_1"] == round(110 / 18, 3)
	early = {r["record_id"] for r in run_input_quality(ds, "R", datetime(2026, 1, 13, 6, 0, tzinfo=TZ))[0] if r["status"] != "unusable"}
	assert early == {"MR0000001", "MR0000002", "MR0000003"}


# ---------------------------------------------------------------- generated persona data

PERSONA = ROOT / "00_Data" / "persona" / "base_200u_8w"


@pytest.mark.skipif(not PERSONA.exists(), reason="persona data not generated")
def test_persona_data_passes_format_check():
	assert check_dataset(PERSONA).issues == []


# ---------------------------------------------------------------- review regressions

def append_rows(folder: Path, table: str, rows: list[dict]) -> None:
	old = list(csv.DictReader((folder / f"{table}.csv").open(encoding="utf-8")))
	write(folder, table, old + rows)


B1 = datetime(2026, 1, 13, 6, 0, tzinfo=TZ)


def test_rows_arriving_later_do_not_change_an_earlier_batch(plan_data: Path):
	before = by_id(run(load_dataset(plan_data), "B", mode="batch", as_of=B1, active=ACTIVE)[0])
	q_before = run_input_quality(load_dataset(plan_data), "B", B1)[0]
	late = ts(D + timedelta(days=2), 9, 0)
	append_rows(plan_data, "step_snapshots", [  # falling value for the target day, arriving two days later
		{"user_id": "VU0001", "date": D.isoformat(), "captured_at": ts(D, 21, 0), "cumulative_steps": "100", "source": "phone", "synced_at": late},
	])
	append_rows(plan_data, "manual_records", [  # conflicting copy of MR0000001, arriving later
		{"record_id": "MR0000001", "user_id": "VU0001", "item": "weight", "measured_at": ts(D, 7, 10), "entered_at": ts(D, 7, 12),
		 "value_1": "99.9", "unit": "kg", "input_method": "manual", "edited_yn": "N", "synced_at": late},
	])
	ds = load_dataset(plan_data)
	after = by_id(run(ds, "B", mode="batch", as_of=B1, active=ACTIVE)[0])
	assert after == before
	assert run_input_quality(ds, "B", B1)[0] == q_before
	# at a batch after the arrival the problems are visible
	later = datetime(2026, 1, 15, 6, 0, tzinfo=TZ)
	assert by_id(run(ds, "B", mode="batch", as_of=later, active=ACTIVE)[0])["RA0000101"]["evidence_status"] != "observed"
	assert "MR0000001" not in {r["record_id"] for r in run_input_quality(ds, "B", later)[0] if r["status"] != "unusable"}


def test_replay_rejudges_after_late_snapshot(plan_data: Path):
	rows = list(csv.DictReader((plan_data / "step_snapshots.csv").open(encoding="utf-8")))
	for r in rows:
		if r["captured_at"] == ts(D, 19, 40):
			r["synced_at"] = ts(D + timedelta(days=1), 9, 0)
	write(plan_data, "step_snapshots", rows)
	hist = [r for r in run(load_dataset(plan_data), "R", active=ACTIVE)[0] if r["routine_activity_id"] == "RA0000101"]
	assert [(r["evaluated_at"], r["evidence_status"]) for r in hist] == [
		("2026-01-13T06:00:00+08:00", "no_snapshot_after_window"), ("2026-01-14T06:00:00+08:00", "observed"),
	]
	assert by_id(latest_rows(hist))["RA0000101"]["final_decision"] == "use"


def test_bad_input_gives_issues_not_crashes(tmp_path: Path):
	plan_fixture(tmp_path)
	(tmp_path / "manual_records.csv").unlink()
	users = list(csv.DictReader((tmp_path / "users.csv").open(encoding="utf-8")))
	users[0]["enrolled_at"] = "2025-12-22 08:00"  # no offset
	users.append(dict(users[1]))  # duplicate VU0002
	write(tmp_path, "users", users)
	ds = load_dataset(tmp_path)
	codes = {(i.table, i.code) for i in ds.report.issues}
	assert ("manual_records", "missing_table") in codes and ("users", "bad_timestamp") in codes and ("users", "duplicate_key") in codes
	out = by_id(run(ds, "X", mode="batch", as_of=B1, active=ACTIVE)[0])
	assert out["RA0000101"]["reason_code"] == "format_error" and out["RA0000104"]["reason_code"] == "format_error"
	write(tmp_path, "routine_answers", [])
	assert run(load_dataset(tmp_path), "X", mode="batch", as_of=B1, active=ACTIVE)[0] == []


def test_bad_routine_definition_reaches_assignments(plan_data: Path):
	cat = list(csv.DictReader((plan_data / "routine_catalog.csv").open(encoding="utf-8")))
	cat[0]["answer_type"] = "scale"
	write(plan_data, "routine_catalog", cat)
	out = by_id(run(load_dataset(plan_data), "X", active=ACTIVE)[0])
	assert out["RA0000101"]["final_decision"] == "do_not_use" and out["RA0000101"]["reason_code"] == "format_error"


def test_manual_duplicate_with_other_user_drops_both(plan_data: Path):
	rows = list(csv.DictReader((plan_data / "manual_records.csv").open(encoding="utf-8")))
	write(plan_data, "manual_records", rows + [dict(rows[0], user_id="VU0003")])
	ds = load_dataset(plan_data)
	assert any(i.code == "conflicting_duplicate" for i in ds.report.issues)
	ids = {r["record_id"] for r in run_input_quality(ds, "Q", datetime(2026, 1, 14, 6, 0, tzinfo=TZ))[0] if r["status"] != "unusable"}
	assert "MR0000001" not in ids and "MR0000002" in ids


def test_manual_version_written_after_arrival_is_rejected(plan_data: Path):
	rows = list(csv.DictReader((plan_data / "manual_records.csv").open(encoding="utf-8")))
	rows[0]["updated_at"] = ts(D + timedelta(days=5), 8, 0)  # edited after the arrival it claims
	write(plan_data, "manual_records", rows)
	ds = load_dataset(plan_data)
	assert any(i.code == "synced_before_written" for i in ds.report.issues)
	ids = {r["record_id"] for r in run_input_quality(ds, "Q", datetime(2026, 1, 20, 6, 0, tzinfo=TZ))[0] if r["status"] != "unusable"}
	assert "MR0000001" not in ids


def test_walk_window_across_midnight_is_not_scored(plan_data: Path):
	rows = list(csv.DictReader((plan_data / "routine_answers.csv").open(encoding="utf-8")))
	rows[0]["window_start_at"], rows[0]["window_end_at"] = ts(D, 23, 50), ts(D + timedelta(days=1), 0, 10)
	rows[0]["answered_at"] = ts(D + timedelta(days=1), 0, 30)
	write(plan_data, "routine_answers", rows)
	r = by_id(run(load_dataset(plan_data), "X", active=ACTIVE)[0])["RA0000101"]
	assert r["reason_code"] == "window_crosses_midnight_not_supported" and r["score_eligible_yn"] == "N"


def test_unknown_input_columns_are_reported(plan_data: Path):
	users = list(csv.DictReader((plan_data / "users.csv").open(encoding="utf-8")))
	for u in users:
		u["p_do"], u["note"] = "0.5", "x"
	write(plan_data, "users", users, extra=["p_do", "note"])
	codes = {(i.column, i.code) for i in check_dataset(plan_data).issues}
	assert ("p_do", "truth_column_in_input") in codes and ("note", "unknown_column") in codes


def test_wall_clock_minutes_round_trip_on_dst_day():
	from zoneinfo import ZoneInfo

	ny = ZoneInfo("America/New_York")
	day = date(2026, 3, 8)  # clocks jump 02:00 -> 03:00
	t = datetime(2026, 3, 8, 3, 30, tzinfo=ny)
	m = minutes_from_midnight(t, day, ny)
	assert m == 210.0 and local_time_at(day, m, ny).strftime("%H:%M") == "03:30"


def test_bracket_factors_and_absolute_score_condition():
	import numpy as np

	from vista_reliability.windows import bracket

	times, steps = np.array([1072.0, 1085.0, 1180.0]), np.array([4310.0, 5000.0, 6180.0])
	inside = bracket(times, steps, (1080.0, 1090.0), True, 1085.0)
	assert (inside.window_factor, inside.pre_factor, inside.tight, inside.t2) == (0.95, 1.0, True, 1085.0)
	before = bracket(times, steps, (1080.0, 1090.0), True, 1075.0)
	assert (before.window_factor, before.fixed_window, before.t1, before.t2) == (0.85, False, 0.0, 1072.0)
	after = bracket(times, steps, (1080.0, 1090.0), True, 1180.0)
	assert (after.window_factor, after.pre_factor, after.tight) == (1.0, 1.0, False)
	late = bracket(times, steps, None, False, None)
	assert (late.t2, late.fixed_window, late.tight) == (1180.0, False, False)


def test_summary_lowers_only_score_based_labels():
	from vista_reliability.summary import add_summary

	base = {
		"available_evidence_roles": "step", "missing_evidence_roles": "", "score_eligible_yn": "Y", "target_domain": "exercise",
		"time_alignment_quality": "same_day_only", "evidence_strength_score": 0.4, "reliability_score": 0.1, "confidence": 0.2,
		"unreliability_score": 0.9, "anomaly_score": 0.9, "scoring_label": "use_with_caution", "reason_code": "x",
	}
	score = dict(base, decision_basis="score")
	add_summary(score, ACTIVE)
	assert score["decision_confidence_index"] < 0.40 and score["final_decision"] == "recheck"
	rule = dict(base, decision_basis="rule")
	add_summary(rule, ACTIVE)
	assert rule["final_decision"] == "use_with_caution"


def test_every_safety_check_can_fail(plan_data: Path):
	ds = load_dataset(plan_data)
	rows, audits = run(ds, "S", active=ACTIVE)
	answered = {a.routine_activity_id: a.answered_at for a in ds.assignments}
	walk = next(r for r in rows if r["routine_activity_id"] == "RA0000101")
	key = (walk["routine_activity_id"], walk["evaluated_at"])
	ctx = next(r for r in rows if r["routine_activity_id"] == "RA0000102")
	diet = next(r for r in rows if r["routine_activity_id"] == "RA0000103")
	cases = {
		"baseline_includes_target_date": lambda r, a: a[key].update(baseline_days=[D]),
		"baseline_includes_future_date": lambda r, a: a[key].update(baseline_days=[D + timedelta(days=1)]),
		"data_after_judgment_used": lambda r, a: a[key].update(max_available_used=datetime(2027, 1, 1, tzinfo=TZ)),
		"answer_after_judgment_used": lambda r, a: answered.update(RA0000101=datetime(2027, 1, 1, tzinfo=TZ)),
		"inactive_domain_scored": lambda r, a: diet.update(score_eligible_yn="Y"),
		"step_use_without_strong_support": lambda r, a: walk.update(today_steps=1000),
		"summary_raised_label": lambda r, a: walk.update(scoring_label="use_with_caution"),
		"non_step_exercise_scored": lambda r, a: ctx.update(reliability_score=0.5),
		"audit_missing": lambda r, a: a.pop(key),
	}
	import copy

	for name, inject in cases.items():
		saved = (copy.deepcopy(rows), copy.deepcopy(audits), dict(answered))
		r2, a2 = copy.deepcopy(rows), copy.deepcopy(audits)
		walk, ctx, diet = (next(x for x in r2 if x["routine_activity_id"] == i) for i in ("RA0000101", "RA0000102", "RA0000103"))
		inject(r2, a2)
		result = run_checks(r2, a2, answered, ds.report, ACTIVE, set())
		assert result[name] > 0, name
		rows, audits, answered = saved
	assert run_checks(rows, audits, answered, ds.report, ACTIVE, {"RA0000101"})["source_user_key_exposed"] == 1
	q_rows, _, q_audit = run_input_quality(ds, "S", B1)
	q_audit = {k: datetime(2027, 1, 1, tzinfo=TZ) for k in q_audit}
	assert run_checks([], {}, {}, ds.report, ACTIVE, set(), q_rows, q_audit)["data_after_judgment_used"] > 0
	assert set(CHECKS) >= set(cases) | {"truth_leak", "source_user_key_exposed"}


# ---------------------------------------------------------------- second review regressions

def test_answer_problem_counts_only_after_the_answer_arrives(plan_data: Path):
	rows = list(csv.DictReader((plan_data / "routine_answers.csv").open(encoding="utf-8")))
	rows[0]["answered_at"] = ts(D + timedelta(days=3), 9, 0)
	rows[0]["answer_raw"] = "{not json"
	write(plan_data, "routine_answers", rows)
	ds = load_dataset(plan_data)
	early = by_id(run(ds, "A", mode="batch", as_of=B1, active=ACTIVE)[0])["RA0000101"]
	assert early["reason_code"] == "missing_answer"
	assert not any(i.code == "bad_json" or i.column == "answer_raw" for i in ds.report.as_of(B1))
	late = by_id(run(ds, "A", mode="batch", as_of=datetime(2026, 1, 16, 6, 0, tzinfo=TZ), active=ACTIVE)[0])["RA0000101"]
	assert late["reason_code"] == "answer_format_error"


def test_unreadable_date_and_unknown_user_keep_error_rows_in_every_batch(plan_data: Path):
	rows = list(csv.DictReader((plan_data / "routine_answers.csv").open(encoding="utf-8")))
	rows[0]["assigned_date"] = "2026-13-40"
	rows[1]["user_id"] = "VU9999"
	write(plan_data, "routine_answers", rows)
	ds = load_dataset(plan_data)
	full = by_id(run(ds, "E", mode="batch", as_of=B1, active=ACTIVE)[0])
	inc = by_id(run(ds, "E", mode="batch", as_of=B1, since=datetime(2026, 1, 12, 6, 0, tzinfo=TZ), active=ACTIVE)[0])
	for rid in (rows[0]["routine_activity_id"], rows[1]["routine_activity_id"]):
		assert full[rid]["reason_code"] == "format_error" and inc[rid]["reason_code"] == "format_error"
	replay = run(ds, "E", active=ACTIVE, as_of=B1)[0]
	assert run_checks(replay, run(ds, "E", active=ACTIVE, as_of=B1)[1], {}, ds.report, ACTIVE, set())["audit_missing"] == 0


def test_empty_audit_counts_as_missing(plan_data: Path):
	ds = load_dataset(plan_data)
	rows, audits = run(ds, "S", active=ACTIVE)
	walk = next(r for r in rows if r["routine_activity_id"] == "RA0000101")
	audits[(walk["routine_activity_id"], walk["evaluated_at"])] = {}
	answered = {a.routine_activity_id: a.answered_at for a in ds.assignments}
	assert run_checks(rows, audits, answered, ds.report, ACTIVE, set())["audit_missing"] == 1


def test_dst_day_is_not_scored_and_not_in_baseline():
	from zoneinfo import ZoneInfo

	from vista_reliability.data import offset_changes

	ny = ZoneInfo("America/New_York")
	assert offset_changes(date(2026, 11, 1), ny) and offset_changes(date(2026, 3, 8), ny)
	assert not offset_changes(date(2026, 3, 9), ny) and not offset_changes(date(2026, 1, 12), load_zone())


def test_enrolment_day_after_midnight_is_left_out_of_baseline():
	import numpy as np

	from vista_reliability.baseline import build_baseline
	from vista_reliability.data import SnapshotDay

	def day(d, pts):
		at = [datetime.combine(d, datetime.min.time(), tzinfo=TZ) + timedelta(minutes=m) for m, _ in pts]
		return SnapshotDay(minutes=np.array([m for m, _ in pts], float), steps=np.array([s for _, s in pts], float),
		                   captured=at, available=at)

	enrol = datetime(2026, 1, 1, 12, 0, tzinfo=TZ)
	days = {date(2026, 1, 1) + timedelta(days=i): day(date(2026, 1, 1) + timedelta(days=i), [(720, 8000), (1200, 9000)]) for i in range(8)}
	base = build_baseline(days, date(2026, 1, 8), 0, 1200, datetime(2026, 1, 9, tzinfo=TZ), enrol, date(2026, 1, 1), TZ)
	assert date(2026, 1, 1) not in base.days and len(base.days) == 6


def test_manual_edit_with_unreadable_time_is_not_replaced_by_older_version(plan_data: Path):
	rows = list(csv.DictReader((plan_data / "manual_records.csv").open(encoding="utf-8")))
	edit = dict(rows[0], value_1="71.0", updated_at="yesterday", synced_at=ts(D, 9, 0))
	write(plan_data, "manual_records", rows + [edit])
	ids = {r["record_id"] for r in run_input_quality(load_dataset(plan_data), "Q", datetime(2026, 1, 14, 6, 0, tzinfo=TZ))[0] if r["status"] != "unusable"}
	assert rows[0]["record_id"] not in ids


def test_identical_manual_copies_give_the_same_output_in_any_order(plan_data: Path):
	from vista_reliability.input_quality import replay_input_quality

	rows = list(csv.DictReader((plan_data / "manual_records.csv").open(encoding="utf-8")))
	copy_row = dict(rows[0], synced_at=ts(D + timedelta(days=2), 9, 0))
	outs = []
	for order in (rows + [copy_row], [copy_row] + rows):
		write(plan_data, "manual_records", order)
		q = replay_input_quality(load_dataset(plan_data), "Q", datetime(2026, 1, 20, 6, 0, tzinfo=TZ))[0]
		outs.append([(r["evaluated_at"], r["record_id"]) for r in q if r["record_id"] == rows[0]["record_id"]])
	assert outs[0] == outs[1] and len(outs[0]) == 1


def test_users_answer_type_is_a_truth_column(plan_data: Path):
	users = list(csv.DictReader((plan_data / "users.csv").open(encoding="utf-8")))
	for u in users:
		u["answer_type"] = "honest"
	write(plan_data, "users", users, extra=["answer_type"])
	assert any(i.column == "answer_type" and i.code == "truth_column_in_input" for i in check_dataset(plan_data).issues)


def test_input_quality_batches_follow_each_users_zone(plan_data: Path):
	from vista_reliability.input_quality import replay_input_quality

	users = list(csv.DictReader((plan_data / "users.csv").open(encoding="utf-8")))
	users.append(dict(users[0], user_id="VU0009", timezone="America/New_York", enrolled_at="2025-12-22T08:00:00-05:00"))
	write(plan_data, "users", users)
	rows = list(csv.DictReader((plan_data / "manual_records.csv").open(encoding="utf-8")))
	rows.append(dict(rows[0], record_id="MR0000009", user_id="VU0009", measured_at="2026-01-12T07:10:00-05:00",
	                 entered_at="2026-01-12T07:12:00-05:00", synced_at="2026-01-12T07:12:05-05:00"))
	write(plan_data, "manual_records", rows)
	q = replay_input_quality(load_dataset(plan_data), "Q", datetime(2026, 1, 20, 6, 0, tzinfo=TZ))[0]
	times = {r["record_id"]: r["evaluated_at"] for r in q}
	assert times["MR0000001"] == "2026-01-13T06:00:00+08:00"
	assert times["MR0000009"] == "2026-01-13T06:00:00-05:00"


def test_latest_aggregation_skips_failed_runs_and_prefers_later_runs(tmp_path: Path):
	import importlib.util
	import json

	spec = importlib.util.spec_from_file_location("run_scoring", Path(__file__).resolve().parents[1] / "scripts" / "run_scoring.py")
	rs = importlib.util.module_from_spec(spec)
	spec.loader.exec_module(rs)
	row = dict(dict.fromkeys(rs.OUTPUT_COLUMNS, ""), final_decision="recheck")
	row.update(routine_activity_id="RA1", evaluated_at="2026-01-13T06:00:00+08:00")

	def make(run_id, made, usable, decision):
		d = tmp_path / run_id
		d.mkdir()
		rs.write_csv(d / "reliability_results_history.csv", rs.OUTPUT_COLUMNS, [dict(row, run_id=run_id, final_decision=decision)])
		(d / "run_summary.json").write_text(json.dumps({"run_id": run_id, "generated_at": made, "usable": usable}))

	make("Z_OLD", "2026-01-13T07:00:00+09:00", True, "recheck")
	make("A_NEW", "2026-01-13T08:00:00+09:00", True, "use_with_caution")
	make("B_BAD", "2026-01-13T09:00:00+09:00", False, "use")
	latest = rs.aggregate_latest(tmp_path)
	assert [(r["run_id"], r["final_decision"]) for r in latest] == [("A_NEW", "use_with_caution")]


# ---------------------------------------------------------------- third review regressions

def test_invalid_early_copy_never_makes_a_record_usable_early(plan_data: Path):
	rows = list(csv.DictReader((plan_data / "manual_records.csv").open(encoding="utf-8")))
	early_copy = dict(rows[0], synced_at=ts(D, 6, 0))  # synced before it was entered (07:12)
	batch = datetime(2026, 1, 12, 6, 30, tzinfo=TZ)
	for order in (rows + [early_copy], [early_copy] + rows):
		write(plan_data, "manual_records", order)
		ds = load_dataset(plan_data)
		assert rows[0]["record_id"] not in {r["record_id"] for r in run_input_quality(ds, "Q", batch)[0] if r["status"] != "unusable"}
		later = {r["record_id"] for r in run_input_quality(ds, "Q", datetime(2026, 1, 13, 6, 0, tzinfo=TZ))[0] if r["status"] != "unusable"}
		assert rows[0]["record_id"] in later


def test_late_answer_with_bad_value_is_rejudged(plan_data: Path):
	rows = list(csv.DictReader((plan_data / "routine_answers.csv").open(encoding="utf-8")))
	rows[0]["answered_at"] = ts(D + timedelta(days=2), 9, 0)
	rows[0]["answer_value"] = "maybe"
	write(plan_data, "routine_answers", rows)
	ds = load_dataset(plan_data)
	hist = [r for r in run(ds, "R", active=ACTIVE)[0] if r["routine_activity_id"] == "RA0000101"]
	assert hist[-1]["reason_code"] == "answer_format_error"
	inc = by_id(run(ds, "R", mode="batch", as_of=datetime(2026, 1, 15, 6, 0, tzinfo=TZ),
	                since=datetime(2026, 1, 14, 6, 0, tzinfo=TZ), active=ACTIVE)[0])
	assert inc["RA0000101"]["reason_code"] == "answer_format_error"


def test_snapshot_with_unreadable_capture_time_spoils_its_day(plan_data: Path):
	append_rows(plan_data, "step_snapshots", [
		{"user_id": "VU0001", "date": D.isoformat(), "captured_at": "noon", "cumulative_steps": "10", "source": "phone",
		 "synced_at": ts(D + timedelta(days=1), 9, 0)},
	])
	ds = load_dataset(plan_data)
	assert by_id(run(ds, "B", mode="batch", as_of=B1, active=ACTIVE)[0])["RA0000101"]["evidence_status"] == "observed"
	later = by_id(run(ds, "B", mode="batch", as_of=datetime(2026, 1, 14, 6, 0, tzinfo=TZ), active=ACTIVE)[0])
	assert later["RA0000101"]["evidence_status"] != "observed"


def test_manual_order_uses_real_time_on_dst_end_day():
	from zoneinfo import ZoneInfo

	from vista_reliability.input_quality import _abs_min

	ny = ZoneInfo("America/New_York")
	first = datetime(2026, 11, 1, 1, 50, tzinfo=ny)  # -04:00
	second = datetime(2026, 11, 1, 1, 10, fold=1, tzinfo=ny)  # -05:00, really 20 minutes later
	recs = [{"measured_abs": t.timestamp() / 60, "measured_day": 0, "measured_min": 0} for t in (first, second)]
	assert _abs_min(recs[1], "measured") - _abs_min(recs[0], "measured") == 20


def test_binomial_tail_is_stable_for_long_histories():
	from vista_reliability.input_quality import _binom_sf, check_user_records

	assert 0 <= _binom_sf(220, 1100, 0.2) <= 1 and _binom_sf(1100, 1100, 0.2) < 1e-300
	recs = [{"record_id": f"R{i}", "item": "bp", "value_1": 120.0 + i % 7, "value_2": 80.0 + i % 3,
	         "measured_day": i, "measured_min": 420, "entered_day": i, "entered_min": 421} for i in range(550)]
	results, _ = check_user_records(recs)
	assert len(results) == 550


def test_audit_that_does_not_match_the_row_is_missing(plan_data: Path):
	ds = load_dataset(plan_data)
	rows, audits = run(ds, "S", active=ACTIVE)
	walk = next(r for r in rows if r["routine_activity_id"] == "RA0000101")
	key = (walk["routine_activity_id"], walk["evaluated_at"])
	answered = {a.routine_activity_id: a.answered_at for a in ds.assignments}
	for bad in ({"baseline_days": [], "max_available_used": audits[key]["max_available_used"]},
	            dict(audits[key], max_available_used="2026-01-12")):
		a2 = dict(audits)
		a2[key] = bad
		assert run_checks(rows, a2, answered, ds.report, ACTIVE, set())["audit_missing"] == 1


# ---------------------------------------------------------------- fourth review regressions

def test_tied_copies_block_in_every_order(plan_data: Path):
	import itertools

	rows = list(csv.DictReader((plan_data / "manual_records.csv").open(encoding="utf-8")))
	good = dict(rows[0], synced_at=rows[0]["entered_at"])
	bad = dict(rows[0], synced_at=rows[0]["entered_at"], value_1="abc")  # same arrival, invalid content
	future = dict(rows[0], synced_at=ts(D + timedelta(days=3), 9, 0))
	batch = datetime(2026, 1, 13, 6, 0, tzinfo=TZ)
	results = set()
	for perm in itertools.permutations([good, bad, future]):
		write(plan_data, "manual_records", list(perm) + rows[1:])
		q = run_input_quality(load_dataset(plan_data), "Q", batch)[0]
		results.add(next(r["status"] for r in q if r["record_id"] == rows[0]["record_id"]))
	assert results == {"unusable"}


def test_late_middle_record_rewrites_an_earlier_result(plan_data: Path):
	from vista_reliability.input_quality import replay_input_quality

	def rec(i, day, value, synced_day):
		return {"record_id": f"MW{i}", "user_id": "VU0002", "item": "weight", "measured_at": ts(D + timedelta(days=day), 7, 0),
		        "entered_at": ts(D + timedelta(days=day), 7, 1), "value_1": str(value), "unit": "kg", "input_method": "manual",
		        "edited_yn": "N", "synced_at": ts(D + timedelta(days=synced_day), 7, 2)}

	write(plan_data, "manual_records", [rec(0, 0, 68.0, 0), rec(2, 2, 71.0, 2), rec(1, 1, 70.0, 4)])
	q = replay_input_quality(load_dataset(plan_data), "Q", datetime(2026, 1, 20, 6, 0, tzinfo=TZ))[0]
	mw2 = [(r["evaluated_at"], r["status"]) for r in q if r["record_id"] == "MW2"]
	assert mw2 == [("2026-01-15T06:00:00+08:00", "suspect"), ("2026-01-17T06:00:00+08:00", "ok")]


def test_conflict_after_ok_writes_an_unusable_row(plan_data: Path):
	from vista_reliability.input_quality import replay_input_quality

	rows = list(csv.DictReader((plan_data / "manual_records.csv").open(encoding="utf-8")))
	clash = dict(rows[0], value_1="99.9", synced_at=ts(D + timedelta(days=3), 9, 0))
	write(plan_data, "manual_records", rows + [clash])
	q = replay_input_quality(load_dataset(plan_data), "Q", datetime(2026, 1, 20, 6, 0, tzinfo=TZ))[0]
	mr1 = [r["status"] for r in q if r["record_id"] == rows[0]["record_id"]]
	assert mr1[0] != "unusable" and mr1[-1] == "unusable"


def test_naive_audit_time_counts_as_missing(plan_data: Path):
	ds = load_dataset(plan_data)
	rows, audits = run(ds, "S", active=ACTIVE)
	walk = next(r for r in rows if r["routine_activity_id"] == "RA0000101")
	key = (walk["routine_activity_id"], walk["evaluated_at"])
	audits[key] = dict(audits[key], max_available_used=datetime(2026, 1, 12, 20, 0))
	answered = {a.routine_activity_id: a.answered_at for a in ds.assignments}
	assert run_checks(rows, audits, answered, ds.report, ACTIVE, set())["audit_missing"] == 1
	q_rows, _, q_audit = run_input_quality(ds, "S", B1)
	q_audit = {k: v.replace(tzinfo=None) for k, v in q_audit.items()}
	assert run_checks([], {}, {}, ds.report, ACTIVE, set(), q_rows, q_audit)["audit_missing"] == len(q_rows)


def test_default_replay_keeps_rows_for_unknown_users(plan_data: Path):
	rows = list(csv.DictReader((plan_data / "routine_answers.csv").open(encoding="utf-8")))
	rows[1]["user_id"] = "VU9999"
	write(plan_data, "routine_answers", rows)
	out = by_id(run(load_dataset(plan_data), "R", active=ACTIVE)[0])
	assert out[rows[1]["routine_activity_id"]]["reason_code"] == "format_error"


# ---------------------------------------------------------------- fifth review regressions

def test_same_edit_time_in_other_offset_is_one_key(plan_data: Path):
	rows = list(csv.DictReader((plan_data / "manual_records.csv").open(encoding="utf-8")))
	edit_local = dict(rows[0], value_1="68.0", updated_at=ts(D, 8, 0), synced_at=ts(D, 8, 1))
	edit_utc = dict(rows[0], value_1="90.0", updated_at="2026-01-12T00:00:00Z", synced_at=ts(D, 8, 2))
	for order in ([edit_local, edit_utc], [edit_utc, edit_local]):
		write(plan_data, "manual_records", rows + order)
		ds = load_dataset(plan_data)
		assert any(i.code == "conflicting_duplicate" for i in ds.report.issues)
		q = run_input_quality(ds, "Q", datetime(2026, 1, 13, 6, 0, tzinfo=TZ))[0]
		assert next(r["status"] for r in q if r["record_id"] == rows[0]["record_id"]) == "unusable"


def test_replay_follows_a_record_turning_unusable(plan_data: Path):
	from vista_reliability.input_quality import replay_input_quality

	rows = list(csv.DictReader((plan_data / "manual_records.csv").open(encoding="utf-8")))
	stray = dict(rows[0], user_id="VU9999", updated_at=ts(D + timedelta(days=3), 8, 0), synced_at=ts(D + timedelta(days=3), 8, 1))
	write(plan_data, "manual_records", rows + [stray])
	q = replay_input_quality(load_dataset(plan_data), "Q", datetime(2026, 1, 20, 6, 0, tzinfo=TZ))[0]
	mr1 = [(r["evaluated_at"], r["status"]) for r in q if r["record_id"] == rows[0]["record_id"]]
	assert mr1[-1] == ("2026-01-16T06:00:00+08:00", "unusable")


def test_pattern_clearing_is_written(plan_data: Path):
	def rec(i, measured_day, entered_min, synced_day, updated=None):
		r = {"record_id": f"MB{i}", "user_id": "VU0002", "item": "weight", "measured_at": ts(D + timedelta(days=measured_day), 7, 0),
		     "entered_at": ts(D + timedelta(days=4), 20, entered_min), "value_1": "68.0", "unit": "kg", "input_method": "manual",
		     "edited_yn": "N", "synced_at": ts(D + timedelta(days=synced_day), 21, 0)}
		if updated:
			r.update(edited_yn="Y", updated_at=updated)
		return r

	base = [rec(0, 1, 0, 4), rec(1, 2, 1, 4), rec(2, 3, 2, 4)]  # three days entered within 15 minutes
	fix = dict(base[2], measured_at=ts(D + timedelta(days=2), 7, 30), updated_at=ts(D + timedelta(days=6), 9, 0),
	           edited_yn="Y", synced_at=ts(D + timedelta(days=6), 9, 1))
	write(plan_data, "manual_records", base + [fix])
	ds = load_dataset(plan_data)
	first = run_input_quality(ds, "Q", datetime(2026, 1, 17, 6, 0, tzinfo=TZ))[1]
	assert any(p["user_id"] == "VU0002" and "batch_entry" in p["user_patterns"] for p in first)
	inc = run_input_quality(ds, "Q", datetime(2026, 1, 19, 6, 0, tzinfo=TZ), since=datetime(2026, 1, 17, 6, 0, tzinfo=TZ))[1]
	assert [p["user_patterns"] for p in inc if p["user_id"] == "VU0002"] == [""]


# ---------------------------------------------------------------- sixth review regressions

def test_record_moved_to_user_in_other_zone_stays_with_owner(plan_data: Path):
	from vista_reliability.input_quality import replay_input_quality

	users = list(csv.DictReader((plan_data / "users.csv").open(encoding="utf-8")))
	users.append(dict(users[0], user_id="VU0009", timezone="America/New_York", enrolled_at="2025-12-22T08:00:00-05:00"))
	write(plan_data, "users", users)
	rows = list(csv.DictReader((plan_data / "manual_records.csv").open(encoding="utf-8")))
	moved = dict(rows[0], user_id="VU0009", updated_at=ts(D + timedelta(days=3), 8, 0), synced_at=ts(D + timedelta(days=3), 8, 1))
	write(plan_data, "manual_records", rows + [moved])
	ds = load_dataset(plan_data)
	q = replay_input_quality(ds, "Q", datetime(2026, 1, 20, 6, 0, tzinfo=TZ))[0]
	mr1 = [(r["evaluated_at"], r["user_id"], r["status"]) for r in q if r["record_id"] == rows[0]["record_id"]]
	assert mr1[-1] == ("2026-01-16T06:00:00+08:00", "VU0001", "unusable")
	full = run_input_quality(ds, "Q", datetime(2026, 1, 16, 6, 0, tzinfo=TZ))[0]
	assert next(r["status"] for r in full if r["record_id"] == rows[0]["record_id"]) == "unusable"


def test_out_of_range_value_never_restarts_the_baseline():
	from vista_reliability.input_quality import check_user_records

	vals = [70.0] * 6 + [200.0, 250.5, 250.0]
	recs = [{"record_id": f"W{i}", "item": "weight", "value_1": v, "value_2": None, "measured_day": i, "measured_min": 420,
	         "entered_day": i, "entered_min": 421} for i, v in enumerate(vals)]
	res = {r["record_id"]: r["status"] for r in check_user_records(recs)[0]}
	assert res["W7"] == "invalid" and res["W8"] == "suspect"


def test_equal_numbers_in_other_notation_are_the_same_copy(plan_data: Path):
	rows = list(csv.DictReader((plan_data / "manual_records.csv").open(encoding="utf-8")))
	same = dict(rows[0], value_1=rows[0]["value_1"] + "000", synced_at=ts(D, 9, 0))
	write(plan_data, "manual_records", rows + [same])
	ds = load_dataset(plan_data)
	assert not any(i.code == "conflicting_duplicate" for i in ds.report.issues)
	q = run_input_quality(ds, "Q", datetime(2026, 1, 13, 6, 0, tzinfo=TZ))[0]
	assert next(r["status"] for r in q if r["record_id"] == rows[0]["record_id"]) != "unusable"


# ---------------------------------------------------------------- seventh review regressions

def test_range_is_checked_at_full_precision():
	from vista_reliability.input_quality import check_user_records

	def recs(item, vals):
		return [{"record_id": f"X{i}", "item": item, "value_1": v, "value_2": None, "measured_day": i, "measured_min": 420,
		         "entered_day": i, "entered_min": 421} for i, v in enumerate(vals)]

	for item, v in (("weight", 250.0004), ("weight", 24.9999), ("glucose", 1.4996)):
		assert check_user_records(recs(item, [v]))[0][0]["status"] == "invalid", (item, v)
	res = {r["record_id"]: r["status"] for r in check_user_records(recs("weight", [70.0] * 6 + [250.0, 250.0004]))[0]}
	assert res["X7"] == "invalid"


def test_signed_zero_and_large_integers_compare_exactly():
	from vista_reliability.contracts import _norm

	assert _norm("pulse", "0") == _norm("pulse", "-0")
	assert _norm("pulse", str(2**53)) != _norm("pulse", str(2**53 + 1))
	assert _norm("value_1", "-0.0") == _norm("value_1", "0") and _norm("value_1", "68.4") == _norm("value_1", "6.84e1")


# ---------------------------------------------------------------- eighth review regressions

def test_huge_step_count_spoils_only_its_day(plan_data: Path):
	append_rows(plan_data, "step_snapshots", [
		{"user_id": "VU0002", "date": D.isoformat(), "captured_at": ts(D, 12, 0), "cumulative_steps": str(10**310),
		 "source": "phone", "synced_at": ts(D, 12, 0)},
	])
	ds = load_dataset(plan_data)
	assert any(i.code == "int_out_of_range" for i in ds.report.issues)
	assert ds.snapshots[("VU0002", D)].bad_from is not None
	out = by_id(run(ds, "B", mode="batch", as_of=B1, active=ACTIVE)[0])
	assert out["RA0000101"]["evidence_status"] == "observed"  # other users are unaffected


def test_boundary_values_through_the_batch_path(plan_data: Path):
	rows = list(csv.DictReader((plan_data / "manual_records.csv").open(encoding="utf-8")))
	edge = [
		dict(rows[0], record_id="MP1", value_1="500.0008", unit="斤"),  # 250.0004 kg
		dict(rows[0], record_id="MP2", user_id="VU0002", value_1="49.9998", unit="斤"),  # 24.9999 kg
		dict(rows[2], record_id="MP3", user_id="VU0002", value_1="26.9928", unit="mg/dL"),  # 1.4996 mmol/L
	]
	write(plan_data, "manual_records", edge)
	q = {r["record_id"]: r for r in run_input_quality(load_dataset(plan_data), "Q", datetime(2026, 1, 13, 6, 0, tzinfo=TZ))[0]}
	assert all(q[k]["status"] == "invalid" for k in ("MP1", "MP2", "MP3"))
	assert q["MP1"]["normalized_value_1"] == 250.0 and q["MP3"]["normalized_value_1"] == 1.5


def test_pattern_rows_are_checked_for_source_keys(plan_data: Path):
	ds = load_dataset(plan_data)
	patterns = [{"run_id": "Q", "evaluated_at": B1.isoformat(), "user_id": "SRCKEY01", "user_patterns": ""}]
	assert run_checks([], {}, {}, ds.report, ACTIVE, {"SRCKEY01"}, [], {}, patterns)["source_user_key_exposed"] == 1


# ---------------------------------------------------------------- tenth review regressions

def test_source_keys_are_redacted_from_every_output_cell():
	from vista_reliability.safety import redact_source_keys

	key = "0f1e2d3c-aaaa-bbbb-cccc-1234567890ab"
	issues = [{"table": "routine_answers", "detail": f"user {key} unknown"}]
	rows = [{"routine_id": key, "question_text": f"q {key}", "run_id": "R1"}]
	patterns = [{"run_id": f"R_{key}", "user_id": ""}]
	assert redact_source_keys([issues, rows, patterns], {key.upper() + "  "}) == 4  # case and spaces ignored
	assert key not in str(issues + rows + patterns) and issues[0]["detail"] == ""
	nums = [{"v": 1234567890123, "n": {"k": "redacted-key"}}]
	assert redact_source_keys([nums], {"1234567890123", "redacted-key"}) == 2 and nums == [{"v": "", "n": ""}]


def test_missing_source_key_reference_blocks_the_run(plan_data: Path):
	ds = load_dataset(plan_data)
	rows, audits = run(ds, "S", active=ACTIVE)
	answered = {a.routine_activity_id: a.answered_at for a in ds.assignments}
	assert run_checks(rows, audits, answered, ds.report, ACTIVE, set())["source_key_reference_missing"] == 1
	assert run_checks(rows, audits, answered, ds.report, ACTIVE, {"x"})["source_key_reference_missing"] == 1  # too short
	assert run_checks(rows, audits, answered, ds.report, ACTIVE, {"abcdefgh-key"})["source_key_reference_missing"] == 0


def test_very_long_integer_is_out_of_range():
	from vista_reliability.contracts import _value_issue

	assert _value_issue("int", "9" * 5000) == "int_out_of_range"
	assert _value_issue("int", "-" + "1" * 11) == "int_out_of_range"
	assert _value_issue("int", str(10**9)) is None


# ---------------------------------------------------------------- eleventh review regressions

def _script(tmp_root: Path):
	import importlib.util

	spec = importlib.util.spec_from_file_location("run_scoring", Path(__file__).resolve().parents[1] / "scripts" / "run_scoring.py")
	rs = importlib.util.module_from_spec(spec)
	spec.loader.exec_module(rs)
	return rs


def test_run_id_must_be_one_safe_folder_name(tmp_path: Path):
	rs = _script(tmp_path)
	for bad in ("../x", "/tmp/x", "..", "a/b", ""):
		assert not rs.RUN_ID_RE.fullmatch(bad)
	assert rs.RUN_ID_RE.fullmatch("V1_base_200u_8w_replay_20260302T0600+0800")


def test_aggregation_rechecks_past_runs_for_keys(tmp_path: Path):
	import json

	rs = _script(tmp_path)
	key = "0f1e2d3c-aaaa-bbbb-cccc-1234567890ab"
	row = dict(dict.fromkeys(rs.OUTPUT_COLUMNS, ""), final_decision="recheck")
	row.update(routine_activity_id="RA1", evaluated_at="2026-01-13T06:00:00+08:00")
	for name, made, uid in (("OLD", "2026-01-13T07:00:00+09:00", key.upper()), ("BAD_META", "not-a-time", "VU1")):
		d = tmp_path / name
		d.mkdir()
		rs.write_csv(d / "reliability_results_history.csv", rs.OUTPUT_COLUMNS, [dict(row, run_id=name, user_id=uid)])
		(d / "run_summary.json").write_text(json.dumps({"run_id": name, "generated_at": made, "usable": True}))
	assert rs.aggregate_latest(tmp_path, {key}) == []


def test_input_files_with_keys_are_found(plan_data: Path):
	from vista_reliability.safety import files_with_source_keys

	key = "0f1e2d3c-aaaa-bbbb-cccc-1234567890ab"
	rows = list(csv.DictReader((plan_data / "routine_answers.csv").open(encoding="utf-8")))
	rows[0]["answer_raw"] = '{"note": "%s"}' % key.upper()
	write(plan_data, "routine_answers", rows)
	assert files_with_source_keys(sorted(plan_data.glob("*.csv")), {key}) == [plan_data / "routine_answers.csv"]


def test_leading_zeros_do_not_count_towards_the_limit():
	from vista_reliability.contracts import _value_issue

	assert _value_issue("int", "00000000001") is None and _value_issue("int", "-0001000000000") is None


# ---------------------------------------------------------------- twelfth review regressions (CLI)

CLI_KEY = "0f1e2d3c-aaaa-bbbb-cccc-1234567890ab"


def _cli_root(tmp_path: Path) -> Path:
	root = tmp_path / "root"
	plan_fixture(_mk(root / "00_Data" / "ds1"))
	src = _mk(root / "00_Data" / "source")
	(src / "daily_routine_activities.csv").write_text(f"1,2026-01-01,{CLI_KEY},x\n", encoding="utf-8")
	return root


def _mk(p: Path) -> Path:
	p.mkdir(parents=True, exist_ok=True)
	return p


def _cli(root: Path, *args: str):
	import os
	import subprocess

	script = Path(__file__).resolve().parents[1] / "scripts" / "run_scoring.py"
	env = dict(os.environ, VISTA_ROOT=str(root))
	return subprocess.run([sys.executable, str(script), "--data", "00_Data/ds1", *args], env=env, capture_output=True, text=True)


def test_cli_existing_run_is_refused_and_kept(tmp_path: Path):
	root = _cli_root(tmp_path)
	first = _cli(root, "--run-id", "R1")
	assert first.returncode == 0, first.stderr[-300:]
	run_dir = root / "01_Results" / "v1" / "ds1" / "runs" / "R1"
	before = sorted(p.name for p in run_dir.iterdir())
	second = _cli(root, "--run-id", "R1")
	assert second.returncode != 0 and "already exists" in second.stderr
	assert sorted(p.name for p in run_dir.iterdir()) == before
	assert not [p for p in (root / "00_Data" / "runs" / "ds1").iterdir() if p.name.startswith(".staging")]


def test_cli_refuses_linked_result_area(tmp_path: Path):
	root = _cli_root(tmp_path)
	outside = _mk(tmp_path / "outside")
	(outside / "keep.txt").write_text("x")
	(root / "01_Results").symlink_to(outside, target_is_directory=True)
	res = _cli(root, "--run-id", "R1")
	assert res.returncode != 0 and "symbolic link" in res.stderr
	assert sorted(p.relative_to(outside).as_posix() for p in outside.rglob("*")) == ["keep.txt"]
	assert (outside / "keep.txt").read_text() == "x"


def test_cli_errors_never_echo_values(tmp_path: Path):
	root = _cli_root(tmp_path)
	for args in (("--mode", CLI_KEY), ("--run-id", "../" + CLI_KEY), (f"--{CLI_KEY}",)):
		res = _cli(root, *args)
		assert res.returncode != 0 and CLI_KEY not in res.stderr + res.stdout


def test_cli_input_with_key_is_not_run_or_kept(tmp_path: Path):
	root = _cli_root(tmp_path)
	ds_dir = root / "00_Data" / "ds1"
	rows = list(csv.DictReader((ds_dir / "routine_answers.csv").open(encoding="utf-8")))
	rows[0]["answer_raw"] = '{"answer": "Y", "k": "%s"}' % CLI_KEY.replace("-", "").upper()
	write(ds_dir, "routine_answers", rows)
	res = _cli(root, "--run-id", "R1")
	assert res.returncode != 0 and "source user key" in res.stderr
	assert not (root / "00_Data" / "runs" / "ds1" / "R1").exists() and not (root / "01_Results" / "v1" / "ds1" / "runs" / "R1").exists()


def test_cli_aggregation_survives_a_broken_past_run(tmp_path: Path):
	root = _cli_root(tmp_path)
	assert _cli(root, "--run-id", "R1").returncode == 0
	broken = _mk(root / "01_Results" / "v1" / "ds1" / "runs" / "BROKEN")
	(broken / "run_summary.json").write_text('{"run_id": "B", "generated_at": "2026-01-01T00:00:00", "usable": true}')
	(broken / "reliability_results_history.csv").write_text("not,a,history\n")
	res = _cli(root, "--run-id", "R2")
	assert res.returncode == 0, res.stderr[-300:]
	assert (root / "01_Results" / "v1" / "ds1" / "latest_reliability_results.csv").exists()


def test_zero_padded_steps_load():
	from vista_reliability.contracts import int_value

	assert int_value("0" * 5000 + "1") == 1 and int_value("-00012") == -12


def test_zero_padded_int_copies_are_the_same(plan_data: Path):
	from vista_reliability.contracts import _norm

	assert _norm("pulse", "0" * 5000 + "71") == _norm("pulse", "71")


def test_aggregation_skips_runs_with_bad_rows(tmp_path: Path):
	import json

	rs = _script(tmp_path)
	row = dict(dict.fromkeys(rs.OUTPUT_COLUMNS, ""), final_decision="recheck")
	for name, ev in (("GOOD", "2026-01-13T06:00:00+08:00"), ("NAIVE", "2026-01-14T06:00:00")):
		d = _mk(tmp_path / "runs" / name)
		rs.write_csv(d / "reliability_results_history.csv", rs.OUTPUT_COLUMNS, [dict(row, routine_activity_id="RA1", evaluated_at=ev, run_id=name)])
		(d / "run_summary.json").write_text(json.dumps({"run_id": name, "generated_at": "2026-01-13T07:00:00+09:00", "usable": True}))
	assert [r["run_id"] for r in rs.aggregate_latest(tmp_path / "runs")] == ["GOOD"]


# ---------------------------------------------------------------- fourteenth review regressions

def test_duplicate_column_makes_the_table_unusable(plan_data: Path):
	path = plan_data / "routine_answers.csv"
	lines = path.read_text(encoding="utf-8").splitlines()
	lines = [lines[0] + ",answer_value"] + [line + ",N" for line in lines[1:]]
	path.write_text("\n".join(lines) + "\n", encoding="utf-8")
	ds = load_dataset(plan_data)
	assert any(i.code == "duplicate_column" and i.column == "answer_value" for i in ds.report.issues)
	assert ds.assignments == []


def test_extra_cells_make_the_row_bad(plan_data: Path):
	path = plan_data / "routine_answers.csv"
	lines = path.read_text(encoding="utf-8").splitlines()
	lines[1] = lines[1] + ",N"
	path.write_text("\n".join(lines) + "\n", encoding="utf-8")
	ds = load_dataset(plan_data)
	assert any(i.code == "extra_cells" and i.row == 1 for i in ds.report.issues)
	assert by_id(run(ds, "X", active=ACTIVE)[0])["RA0000101"]["reason_code"] == "format_error"


# ---------------------------------------------------------------- fifteenth review regressions

def test_blank_line_is_not_a_row(plan_data: Path):
	path = plan_data / "routine_answers.csv"
	before = len(load_dataset(plan_data).assignments)
	lines = path.read_text(encoding="utf-8").splitlines()
	lines.insert(2, "")
	lines.append(",,,")
	path.write_text("\n".join(lines) + "\n", encoding="utf-8")
	ds = load_dataset(plan_data)
	assert len(ds.assignments) == before
	assert all(a.routine_activity_id for a in ds.assignments)


def test_column_named_like_the_marker_is_not_extra(plan_data: Path):
	path = plan_data / "routine_answers.csv"
	lines = path.read_text(encoding="utf-8").splitlines()
	lines = [lines[0] + ",__extra_cells__,extra_cells"] + [line + ",Y,Y" for line in lines[1:]]
	path.write_text("\n".join(lines) + "\n", encoding="utf-8")
	ds = load_dataset(plan_data)
	assert not any(i.code == "extra_cells" for i in ds.report.issues)


def test_aggregation_skips_runs_with_short_rows(tmp_path: Path):
	import json

	rs = _script(tmp_path)
	cols = rs.OUTPUT_COLUMNS
	short = cols.index("evaluated_at") + 1
	for name, ev in (("GOOD", "2026-01-13T06:00:00+08:00"), ("SHORT", "2026-01-14T06:00:00+08:00")):
		d = _mk(tmp_path / "runs" / name)
		row = dict(dict.fromkeys(cols, ""), final_decision="recheck", routine_activity_id="RA1", evaluated_at=ev, run_id=name)
		cells = [row[c] for c in cols]
		if name == "SHORT":
			cells = cells[:short]
		with (d / "reliability_results_history.csv").open("w", encoding="utf-8", newline="") as h:
			import csv as _csv
			w = _csv.writer(h)
			w.writerow(cols)
			w.writerow(cells)
		(d / "run_summary.json").write_text(json.dumps({"run_id": name, "generated_at": "2026-01-13T07:00:00+09:00", "usable": True}))
	assert [r["run_id"] for r in rs.aggregate_latest(tmp_path / "runs")] == ["GOOD"]


# ---------------------------------------------------------------- sixteenth review regressions

def test_y_answer_with_zero_steps_is_not_supported(plan_data: Path):
	snaps = list(csv.DictReader((plan_data / "step_snapshots.csv").open(encoding="utf-8")))
	for s in snaps:
		s["cumulative_steps"] = "0"
	write(plan_data, "step_snapshots", snaps)
	r = by_id(run(load_dataset(plan_data), "R", active=ACTIVE)[0])["RA0000101"]
	assert r["today_steps"] == 0 and r["baseline_rank"] == 0.0
	assert r["final_decision"] == "recheck" and r["reason_code"] == "low_step_support"


def test_unreadable_sync_time_excludes_only_that_row(plan_data: Path):
	before = by_id(run(load_dataset(plan_data), "R", active=ACTIVE)[0])["RA0000101"]
	snaps = list(csv.DictReader((plan_data / "step_snapshots.csv").open(encoding="utf-8")))
	write(plan_data, "step_snapshots", snaps + [dict(snaps[-1], synced_at="later", cumulative_steps="1")])
	ds = load_dataset(plan_data)
	assert any(i.code == "arrival_time_unreadable" and i.table == "step_snapshots" for i in ds.report.issues)
	after = by_id(run(ds, "R", active=ACTIVE)[0])["RA0000101"]
	assert (after["final_decision"], after["reason_code"]) == (before["final_decision"], before["reason_code"])


def test_week_date_is_not_a_date():
	from vista_reliability.contracts import _value_issue

	assert _value_issue("date", "2026-W03-2") == "bad_date"
	assert _value_issue("date", "2026-01-13") is None


def test_aggregation_rejects_blank_decision(tmp_path: Path):
	import json

	rs = _script(tmp_path)
	row = dict(dict.fromkeys(rs.OUTPUT_COLUMNS, ""), routine_activity_id="RA1")
	for name, ev, dec in (("GOOD", "2026-01-13T06:00:00+08:00", "recheck"), ("BLANK", "2026-01-14T06:00:00+08:00", " ")):
		d = _mk(tmp_path / "runs" / name)
		rs.write_csv(d / "reliability_results_history.csv", rs.OUTPUT_COLUMNS, [dict(row, evaluated_at=ev, run_id=name, final_decision=dec)])
		(d / "run_summary.json").write_text(json.dumps({"run_id": name, "generated_at": "2026-01-13T07:00:00+09:00", "usable": True}))
	assert [r["run_id"] for r in rs.aggregate_latest(tmp_path / "runs")] == ["GOOD"]


# ---------------------------------------------------------------- seventeenth review regressions

def test_aggregation_keeps_runs_with_an_id_less_format_error_row(tmp_path: Path):
	import json

	rs = _script(tmp_path)
	row = dict(dict.fromkeys(rs.OUTPUT_COLUMNS, ""), evaluated_at="2026-01-13T06:00:00+08:00", run_id="R")
	good = [dict(row, routine_activity_id=f"RA{i}", final_decision="recheck", reason_code="low_step_support") for i in range(4)]
	no_id = dict(row, routine_activity_id="", final_decision="do_not_use", reason_code="format_error")
	d = _mk(tmp_path / "runs" / "R")
	rs.write_csv(d / "reliability_results_history.csv", rs.OUTPUT_COLUMNS, good + [no_id])
	(d / "run_summary.json").write_text(json.dumps({"run_id": "R", "generated_at": "2026-01-13T07:00:00+09:00", "usable": True}))
	assert sorted(r["routine_activity_id"] for r in rs.aggregate_latest(tmp_path / "runs")) == ["RA0", "RA1", "RA2", "RA3"]


def test_aggregation_accepts_only_final_labels(tmp_path: Path):
	import json

	rs = _script(tmp_path)
	row = dict(dict.fromkeys(rs.OUTPUT_COLUMNS, ""), routine_activity_id="RA1")
	for name, ev, dec in (("GOOD", "2026-01-13T06:00:00+08:00", "do_not_use"), ("INTERNAL", "2026-01-14T06:00:00+08:00", "exclude")):
		d = _mk(tmp_path / "runs" / name)
		rs.write_csv(d / "reliability_results_history.csv", rs.OUTPUT_COLUMNS, [dict(row, evaluated_at=ev, run_id=name, final_decision=dec)])
		(d / "run_summary.json").write_text(json.dumps({"run_id": name, "generated_at": "2026-01-13T07:00:00+09:00", "usable": True}))
	assert [r["run_id"] for r in rs.aggregate_latest(tmp_path / "runs")] == ["GOOD"]


def test_result_csv_has_bom_and_reads_back(tmp_path: Path):
	import importlib.util

	spec = importlib.util.spec_from_file_location("run_scoring", Path(__file__).resolve().parents[1] / "scripts" / "run_scoring.py")
	mod = importlib.util.module_from_spec(spec)
	spec.loader.exec_module(mod)
	path = tmp_path / "out.csv"
	mod.write_csv(path, ["a", "b"], [{"a": "걸음", "b": None}])
	assert path.read_bytes().startswith(b"\xef\xbb\xbf")  # Excel reads Korean text with the BOM
	assert mod.read_csv(path) == [{"a": "걸음", "b": ""}]


def test_strong_row_check_uses_audit_inputs():
	from vista_reliability.safety import _strong_row

	inputs = {"rank": 0.9, "today": 1800.4, "median": 900.04, "reliability": 0.9, "confidence": 0.8}
	row = {"completion_answer_parsed": "Y", "reason_code": "walk_strongly_supported", "decision_basis": "score",
		"score_eligible_yn": "Y", "evidence_status": "observed", "baseline_quality_label": "good_14d",
		"baseline_rank": 0.9, "today_steps": 1800, "baseline_median_steps": 900.0, "reliability_score": 0.9, "confidence": 0.8,
		"evidence_strength_score": 1.0, "unreliability_score": 0.0, "anomaly_score": 0.0, "qa_score": 0.9,
		"decision_confidence_index": 0.9, "change_index": 1.0}
	audit = {"y_decision_inputs": inputs}
	assert _strong_row(row, audit)
	assert not _strong_row(row, {})  # no audit inputs: cannot be checked
	for change in ({"completion_answer_parsed": "N"}, {"reason_code": "step_only_walk_supported"}, {"decision_basis": "rule"},
		{"score_eligible_yn": "N"}, {"evidence_status": "no_snapshot"}, {"baseline_quality_label": "unavailable"},
		{"reliability_score": 0.1}, {"today_steps": 1700}):
		assert not _strong_row(dict(row, **change), audit), change
	# consistent row and audit, but under the thresholds
	low = dict(inputs, reliability=0.5)
	assert not _strong_row(dict(row, reliability_score=0.5), {"y_decision_inputs": low})
	zero = dict(inputs, today=0.0, median=0.1)  # positivity is checked on the unrounded values
	assert not _strong_row(dict(row, today_steps=0, baseline_median_steps=0.1), {"y_decision_inputs": zero})
	tiny = dict(inputs, today=50.0, median=0.00695)  # median shown as 0.0 but positive: a valid use
	assert _strong_row(dict(row, today_steps=50, baseline_median_steps=0.0), {"y_decision_inputs": tiny})
	# non-finite numbers never pass, in the row or in the audit
	for k in ("baseline_rank", "today_steps", "baseline_median_steps", "reliability_score", "confidence"):
		assert not _strong_row(dict(row, **{k: "nan"}), audit), k
	for k in ("evidence_strength_score", "unreliability_score", "anomaly_score", "qa_score", "decision_confidence_index", "change_index"):
		assert not _strong_row(dict(row, **{k: "nan"}), audit), k
		assert not _strong_row(dict(row, **{k: 1.5}), audit), k
		assert not _strong_row({kk: vv for kk, vv in row.items() if kk != k}, audit), k
	# out-of-range or boolean values agreed between row and audit still fail
	assert not _strong_row(dict(row, reliability_score=1e308), {"y_decision_inputs": dict(inputs, reliability=1e308)})
	assert not _strong_row(dict(row, baseline_rank=True), {"y_decision_inputs": dict(inputs, rank=True)})
	inf = dict(inputs, reliability=float("inf"))
	assert not _strong_row(dict(row, reliability_score="inf"), {"y_decision_inputs": inf})
	# only the usable baseline grades are accepted
	assert not _strong_row(dict(row, baseline_quality_label="invalid_label"), audit)
	for label in ("good_14d", "moderate_7d", "user_history_distribution", "weak_user_history"):
		assert _strong_row(dict(row, baseline_quality_label=label), audit), label


def test_audit_baseline_days_not_a_number_is_incomplete():
	from datetime import date as _d, datetime as _dt, timezone as _tz

	from vista_reliability.safety import _audit_complete

	audit = {"baseline_days": [_d(2026, 1, 1)], "max_available_used": _dt(2026, 1, 2, tzinfo=_tz.utc)}
	assert _audit_complete(audit, {"baseline_days": "1", "evidence_status": "observed"})
	for bad in ("nan", "inf", "x"):
		assert not _audit_complete(audit, {"baseline_days": bad, "evidence_status": "observed"}), bad
