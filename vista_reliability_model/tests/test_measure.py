"""Measurement-routine rule (plan 6.3): ready, switched off until VISTA adds measurement routines.

The plan fixture of ``test_v1`` is extended with measurement routines and their answers.
Its manual records give each input-quality status: MR0000001 / MR0000002 / MR0000003 ok,
MR0000004 / MR0000005 invalid, and the added MR0000006 suspect (systolic below diastolic).
"""

from __future__ import annotations

import copy
import csv
from datetime import date, datetime, timedelta
from pathlib import Path

import pytest

from test_v1 import ACTIVE, B1, D, TZ, by_id, plan_fixture, ts, write
from vista_reliability.contracts import check_dataset
from vista_reliability.data import load_dataset
from vista_reliability.input_quality import replay_input_quality
from vista_reliability.model import latest_rows, load_domains, run
from vista_reliability.routines import classify_behavior, measure_item
from vista_reliability.safety import run_checks

ON = ACTIVE | {"measure"}
D1 = D + timedelta(days=1)


def _routine(code: str, title: str, question: str) -> dict:
	return {"routine_code": code, "domain": "exercise", "behavior_type": "measure", "title": title, "question_text": question,
		"answer_type": "binary", "answer_inputs": "select_yn", "time_slot": "morning", "step_verifiable": "N", "active_yn": "Y"}


def _answer(rid: str, user: str, code: str, day: date, value: str) -> dict:
	return {"routine_activity_id": rid, "user_id": user, "routine_code": code, "domain": "exercise", "assigned_date": day.isoformat(),
		"delivered_at": ts(day, 6, 0), "answered_at": ts(day, 21, 0), "answer_value": value, "answer_raw": f'{{"answer": "{value}"}}'}


MEASURE_ANSWERS = [
	("RM01", "VU0001", "MS_WEIGHT", D, "Y"),  # MR0000001 ok -> use
	("RM02", "VU0001", "MS_WEIGHT", D1, "Y"),  # MR0000005 invalid -> recheck
	("RM03", "VU0003", "MS_GLUCOSE", D1, "Y"),  # MR0000004 invalid -> recheck
	("RM04", "VU0002", "MS_BP", D1, "Y"),  # MR0000006 suspect -> use_with_caution
	("RM05", "VU0002", "MS_BP", D, "Y"),  # no record -> recheck
	("RM06", "VU0002", "MS_BP", D, "N"),  # no record -> use_with_caution
	("RM07", "VU0001", "MS_BP", D, "N"),  # MR0000002 ok -> recheck
	("RM08", "VU0001", "MS_TWO", D, "Y"),  # two items named -> context_only
	("RM09", "VU0003", "MS_GLUCOSE", D, "Y"),  # MR0000003 ok -> use
]


@pytest.fixture()
def measure_data(tmp_path: Path) -> Path:
	plan_fixture(tmp_path)
	cat = list(csv.DictReader((tmp_path / "routine_catalog.csv").open(encoding="utf-8")))
	cat += [
		_routine("MS_WEIGHT", "아침 체중 측정하기", "오늘 아침 체중을 재셨나요?"),
		_routine("MS_BP", "혈압 측정하기", "오늘 혈압을 재셨나요?"),
		_routine("MS_GLUCOSE", "공복 혈당 측정하기", "오늘 공복 혈당을 재셨나요?"),
		_routine("MS_TWO", "체중·혈압 측정하기", "오늘 체중과 혈압을 재셨나요?"),
	]
	write(tmp_path, "routine_catalog", cat)
	ans = list(csv.DictReader((tmp_path / "routine_answers.csv").open(encoding="utf-8")))
	ans += [_answer(*x) for x in MEASURE_ANSWERS]
	write(tmp_path, "routine_answers", ans)
	recs = list(csv.DictReader((tmp_path / "manual_records.csv").open(encoding="utf-8")))
	recs.append({"record_id": "MR0000006", "user_id": "VU0002", "item": "bp", "measured_at": ts(D1, 7, 20), "entered_at": ts(D1, 7, 21),
		"value_1": "80", "value_2": "90", "unit": "mmHg", "input_method": "manual", "edited_yn": "N", "synced_at": ts(D1, 7, 21, 4)})
	write(tmp_path, "manual_records", recs)
	return tmp_path


def _final(folder: Path, active=ON) -> dict[str, dict]:
	return by_id(latest_rows(run(load_dataset(folder), "M", active=active)[0]))


def test_measure_item_and_classification():
	assert measure_item("아침 체중 측정하기") == "weight"
	assert measure_item("혈압 재기") == "bp"
	assert measure_item("측정하기", "오늘 몸무게를 재셨나요?") == "weight"
	assert measure_item("공복 혈당 측정하기", "오늘 혈압도 재셨나요?") == "glucose"  # the title decides first
	assert measure_item("체중·혈압 측정하기") is None
	assert measure_item("10분 걷기") is None
	assert classify_behavior("혈압 측정하기", domain="diet") == "measure"


def test_measure_routines_pass_format_check(measure_data: Path):
	assert check_dataset(measure_data).issues == []


def test_measure_rule_is_off_by_default(measure_data: Path):
	assert "measure" not in load_domains()  # config/domains.json: rules.measure inactive
	rows = _final(measure_data, ACTIVE)
	for rid, *_ in MEASURE_ANSWERS:
		assert (rows[rid]["final_decision"], rows[rid]["reason_code"]) == ("context_only", "measure_rule_not_active"), rid
	# the walk example is unchanged
	assert rows["RA0000101"]["final_decision"] == "use"


def test_measure_rule_labels(measure_data: Path):
	rows = _final(measure_data)
	want = {
		"RM01": ("use", "measure_record_confirmed"),
		"RM02": ("recheck", "measure_record_invalid"),
		"RM03": ("recheck", "measure_record_invalid"),
		"RM04": ("use_with_caution", "measure_record_suspect"),
		"RM05": ("recheck", "measure_record_missing"),
		"RM06": ("use_with_caution", "measure_no_record"),
		"RM07": ("recheck", "measure_n_contradicted"),
		"RM08": ("context_only", "measure_item_unknown"),
		"RM09": ("use", "measure_record_confirmed"),
	}
	for rid, (label, reason) in want.items():
		assert (rows[rid]["final_decision"], rows[rid]["reason_code"]) == (label, reason), rid
	use = rows["RM01"]
	assert use["decision_basis"] == "rule" and use["score_eligible_yn"] == "N" and use["reliability_score"] is None
	assert use["available_evidence_roles"] == "manual" and use["evidence_status"] == "observed"
	assert rows["RM05"]["missing_evidence_roles"] == "manual" and rows["RM05"]["evidence_status"] == "no_record"
	# no measure answer is ever use without a Y answer
	assert all(r["final_decision"] != "use" for r in rows.values() if r["routine_id"].startswith("MS_") and r["completion_answer_parsed"] != "Y")


def test_measure_rule_safety_checks_are_zero(measure_data: Path):
	ds = load_dataset(measure_data)
	rows, audits = run(ds, "M", active=ON)
	q_rows, p_rows, q_audit = replay_input_quality(ds, "M", datetime(2026, 2, 1, tzinfo=TZ))
	answered = {a.routine_activity_id: a.answered_at for a in ds.assignments}
	result = run_checks(rows, audits, answered, ds.report, ON, {"VU0001-raw-key"}, q_rows, q_audit, p_rows, ds, "M")
	assert all(v == 0 for v in result.values()), {k: v for k, v in result.items() if v}


def test_late_record_changes_only_a_later_batch(measure_data: Path):
	path = measure_data / "manual_records.csv"
	recs = list(csv.DictReader(path.open(encoding="utf-8")))
	for r in recs:
		if r["record_id"] == "MR0000001":
			r["synced_at"] = ts(D1, 9, 0)  # arrives after the first judgment of RM01
	write(measure_data, "manual_records", recs)
	ds = load_dataset(measure_data)
	first = by_id(run(ds, "B", mode="batch", as_of=B1, active=ON)[0])["RM01"]
	assert first["reason_code"] == "measure_record_missing"
	rows = [r for r in run(ds, "R", active=ON)[0] if r["routine_activity_id"] == "RM01"]
	assert [r["reason_code"] for r in rows] == ["measure_record_missing", "measure_record_confirmed"]
	assert datetime.fromisoformat(rows[1]["evaluated_at"]) == datetime(2026, 1, 14, 6, 0, tzinfo=TZ)


def test_record_of_another_day_or_item_is_not_used(measure_data: Path):
	path = measure_data / "manual_records.csv"
	recs = list(csv.DictReader(path.open(encoding="utf-8")))
	for r in recs:
		if r["record_id"] == "MR0000001":  # the weight of the target day moves to the day before
			r["measured_at"] = ts(D - timedelta(days=1), 7, 10)
			r["entered_at"] = ts(D - timedelta(days=1), 7, 12)
			r["synced_at"] = ts(D - timedelta(days=1), 7, 12, 5)
	write(measure_data, "manual_records", recs)
	rows = _final(measure_data)
	assert rows["RM01"]["reason_code"] == "measure_record_missing"  # the bp record of that day does not count


def test_measure_safety_check_can_fail(measure_data: Path):
	ds = load_dataset(measure_data)
	rows, audits = run(ds, "M", active=ON)
	q_rows, p_rows, q_audit = replay_input_quality(ds, "M", datetime(2026, 2, 1, tzinfo=TZ))
	answered = {a.routine_activity_id: a.answered_at for a in ds.assignments}
	use = next(r for r in rows if r["routine_activity_id"] == "RM01" and r["final_decision"] == "use")
	key = (use["routine_activity_id"], use["evaluated_at"])

	def count(r2, a2, q=q_rows, active=ON, dataset=ds, run_id="M"):
		return run_checks(r2, a2, answered, ds.report, active, set(), q, q_audit, p_rows, dataset, run_id)

	assert count(rows, audits)["measure_use_without_ok_record"] == 0

	def with_rec(a2, **change):
		a2[key]["measure_records"] = [dict(x, **change) for x in a2[key]["measure_records"]]

	cases = {
		"suspect record": lambda r2, a2: with_rec(a2, status="suspect"),
		# the audit names a record the input data do not give as ok for that user, item and day
		"unregistered id": lambda r2, a2: with_rec(a2, record_id="MR9999999"),
		"another user's record": lambda r2, a2: with_rec(a2, record_id="MR0000003"),
		"another day's record": lambda r2, a2: with_rec(a2, record_id="MR0000005"),
		"another item's record": lambda r2, a2: with_rec(a2, record_id="MR0000002"),
		"no records": lambda r2, a2: a2[key].update(measure_records=[]),
		"audit item and record item changed together": lambda r2, a2: (a2[key].update(measure_item="bp"), with_rec(a2, item="bp")),
		"no record id": lambda r2, a2: with_rec(a2, record_id=""),
		"record id missing": lambda r2, a2: a2[key].update(measure_records=[
			{k: v for k, v in x.items() if k != "record_id"} for x in a2[key]["measure_records"]]),
		"row says walk": lambda r2, a2: next(x for x in r2 if (x["routine_activity_id"], x["evaluated_at"]) == key).update(
			behavior_type="walk"),
		"N answer": lambda r2, a2: next(x for x in r2 if x is not None and (x["routine_activity_id"], x["evaluated_at"]) == key).update(
			completion_answer_parsed="N"),
	}
	for name, inject in cases.items():
		r2, a2 = copy.deepcopy(rows), copy.deepcopy(audits)
		inject(r2, a2)
		assert count(r2, a2)["measure_use_without_ok_record"] > 0, name
	# the run's own input-quality result for that record disagrees, or exists only after the judgment
	q2 = [dict(q, status="suspect") if q["record_id"] == "MR0000001" else q for q in q_rows]
	assert count(rows, audits, q2)["measure_use_without_ok_record"] == 1
	q3 = [dict(q, item="bp") if q["record_id"] == "MR0000001" else q for q in q_rows]
	assert count(rows, audits, q3)["measure_use_without_ok_record"] == 1
	q4 = [dict(q, evaluated_at="2027-01-01T06:00:00+08:00") if q["record_id"] == "MR0000001" else q for q in q_rows]
	assert count(rows, audits, q4)["measure_use_without_ok_record"] == 1
	# a suspect record (RM04) promoted to use with an unregistered ok id, with any quality list
	sus = next(r for r in rows if r["routine_activity_id"] == "RM04" and r["reason_code"] == "measure_record_suspect")
	skey = (sus["routine_activity_id"], sus["evaluated_at"])
	r2, a2 = copy.deepcopy(rows), copy.deepcopy(audits)
	next(x for x in r2 if (x["routine_activity_id"], x["evaluated_at"]) == skey).update(
		final_decision="use", scoring_label="use", reason_code="measure_record_confirmed")
	a2[skey]["measure_records"] = [{"record_id": "MR7777777", "item": "bp", "measured_date": D1, "status": "ok",
		"available": a2[skey]["measure_records"][0]["available"]}]
	for q in (q_rows, [], None):
		assert count(r2, a2, q)["measure_use_without_ok_record"] == 1
	# the routine is a measurement but the row markers are changed, with the rule off
	r3 = copy.deepcopy(rows)
	next(x for x in r3 if (x["routine_activity_id"], x["evaluated_at"]) == key).update(
		behavior_type="walk", available_evidence_roles="", reason_code="walk_strongly_supported")
	assert count(r3, audits, active=ACTIVE)["measure_use_without_ok_record"] == 2
	# RM02 (invalid record) promoted to use, its date and audit moved to the day before (MR0000001 ok)
	inv = next(r for r in rows if r["routine_activity_id"] == "RM02")
	ikey = (inv["routine_activity_id"], inv["evaluated_at"])
	r4, a4 = copy.deepcopy(rows), copy.deepcopy(audits)
	next(x for x in r4 if (x["routine_activity_id"], x["evaluated_at"]) == ikey).update(
		final_decision="use", scoring_label="use", reason_code="measure_record_confirmed", routine_delivery_date=D.isoformat())
	a4[ikey]["measure_records"] = copy.deepcopy(audits[key]["measure_records"])
	assert count(r4, a4)["measure_use_without_ok_record"] == 1
	# quality results of another run are not compared
	other = [dict(q, run_id="OTHER", status="suspect") for q in q_rows if q["record_id"] == "MR0000001"]
	assert count(rows, audits, q_rows + other)["measure_use_without_ok_record"] == 0
	mine_bad = [dict(q, status="suspect") if q["record_id"] == "MR0000001" else q for q in q_rows]
	other_ok = [dict(q, run_id="OTHER") for q in q_rows if q["record_id"] == "MR0000001"]
	assert count(rows, audits, mine_bad + other_ok)["measure_use_without_ok_record"] == 1
	# the result row claims another run, so this run's quality results would not be compared
	r5 = copy.deepcopy(rows)
	next(x for x in r5 if (x["routine_activity_id"], x["evaluated_at"]) == key).update(run_id="OTHER")
	assert count(r5, audits)["measure_use_without_ok_record"] == 1
	assert count(rows, audits, run_id=None)["measure_use_without_ok_record"] == 1  # no run id: cannot verify, run not used
	# RM02 disguised as a walking row of another routine: the source assignment still says measurement
	r6 = copy.deepcopy(rows)
	next(x for x in r6 if (x["routine_activity_id"], x["evaluated_at"]) == ikey).update(
		final_decision="use", scoring_label="use", behavior_type="walk", available_evidence_roles="step",
		reason_code="walk_strongly_supported", routine_id="VR0025")
	assert count(r6, audits)["measure_use_without_ok_record"] == 1
	# the source assignment has a format or answer problem
	import dataclasses

	for change in ({"format_ok": False}, {"answer_bad": True}):
		ds2 = copy.copy(ds)
		ds2.assignments = [dataclasses.replace(x, **change) if x.routine_activity_id == "RM01" else x for x in ds.assignments]
		assert count(rows, audits, dataset=ds2)["measure_use_without_ok_record"] == 1, change
	# a duplicated assignment id is not trusted
	ds3 = copy.copy(ds)
	ds3.assignments = ds.assignments + [next(x for x in ds.assignments if x.routine_activity_id == "RM01")]
	assert count(rows, audits, dataset=ds3)["measure_use_without_ok_record"] == 1
	# a measurement use disguised as walking behind a repeated, blank or unknown id
	rm02 = next(x for x in ds.assignments if x.routine_activity_id == "RM02")
	for new_id, extra in (("RM02", [rm02]), ("", []), ("RX_UNKNOWN", [])):
		ds5 = copy.copy(ds)
		ds5.assignments = ds.assignments + extra
		r7 = copy.deepcopy(rows)
		next(x for x in r7 if (x["routine_activity_id"], x["evaluated_at"]) == ikey).update(
			routine_activity_id=new_id, final_decision="use", scoring_label="use", behavior_type="walk",
			available_evidence_roles="step", reason_code="walk_strongly_supported", routine_id="VR0025")
		assert count(r7, audits, dataset=ds5)["measure_use_without_ok_record"] == 1, new_id or "blank"
	# data changed after the run: the check reads the dataset as it is now (no stale cache)
	ds4 = copy.copy(ds)
	ds4.assignments = [dataclasses.replace(x, answer_value="N") if x.routine_activity_id == "RM01" else x for x in ds.assignments]
	assert count(rows, audits)["measure_use_without_ok_record"] == 0
	assert count(rows, audits, dataset=ds4)["measure_use_without_ok_record"] == 1
	# the rule is switched off, or the routine definitions are not given
	assert count(rows, audits, active=ACTIVE)["measure_use_without_ok_record"] == 2
	assert count(rows, audits, dataset=None)["measure_use_without_ok_record"] == 1  # no input data: run not used
	# an audit without the record list is a missing audit
	a2 = copy.deepcopy(audits)
	a2[key].pop("measure_records")
	assert count(rows, a2)["audit_missing"] == 1


def test_edit_that_moves_a_record_away_is_judged_again(measure_data: Path):
	path = measure_data / "manual_records.csv"
	recs = list(csv.DictReader(path.open(encoding="utf-8")))
	first = next(r for r in recs if r["record_id"] == "MR0000001")
	# a later edit moves the weight of the target day to the day after
	recs.append(dict(first, measured_at=ts(D1, 7, 10), entered_at=ts(D1, 7, 12), edited_yn="Y", updated_at=ts(D + timedelta(days=2), 9, 0),
		synced_at=ts(D + timedelta(days=2), 9, 0, 5)))
	write(measure_data, "manual_records", recs)
	assert check_dataset(measure_data).issues == []
	ds = load_dataset(measure_data)
	rows = [r for r in run(ds, "R", active=ON)[0] if r["routine_activity_id"] == "RM01"]
	assert [r["reason_code"] for r in rows] == ["measure_record_confirmed", "measure_record_missing"]
	assert datetime.fromisoformat(rows[-1]["evaluated_at"]) == datetime(2026, 1, 15, 6, 0, tzinfo=TZ)
	# the incremental batch of that day judges it again too
	since = datetime(2026, 1, 14, 6, 0, tzinfo=TZ)
	inc = by_id(run(ds, "I", mode="batch", as_of=datetime(2026, 1, 15, 6, 0, tzinfo=TZ), since=since, active=ON)[0])
	assert inc["RM01"]["reason_code"] == "measure_record_missing"


def test_measure_rows_do_not_enter_the_walking_metrics():
	from vista_reliability.evaluation import model_metrics

	def row(walk: bool, measure: bool, correct: bool) -> dict:
		return {"walk": walk, "measure": measure, "answer": "Y", "did": "Y" if correct else "N", "correct": correct,
			"v1_label": "use", "v1_scored": walk}

	rows = [row(True, False, False)] + [row(False, True, True) for _ in range(20)]
	m = model_metrics(rows, "v1")
	assert m["answers"] == 1 and m["use_agreement"] == 0.0  # the walking criterion sees the walking row only
	assert m["measure_answers"] == 20 and m["measure_use_agreement"] == 1.0 and m["measure_use_rate"] == 1.0


def test_rule_off_does_not_add_manual_triggers(measure_data: Path):
	from vista_reliability.model import _index, trigger_batches

	path = measure_data / "manual_records.csv"
	recs = list(csv.DictReader(path.open(encoding="utf-8")))
	for r in recs:
		if r["record_id"] == "MR0000001":
			r["synced_at"] = ts(D1, 9, 0)  # arrives after the first judgment of RM01
	write(measure_data, "manual_records", recs)
	ds = load_dataset(measure_data)
	idx = _index(ds)
	a = next(x for x in ds.assignments if x.routine_activity_id == "RM01")
	assert len(trigger_batches(a, ds, idx, ACTIVE)) == 1  # rule off: the late record does not re-judge
	assert len(trigger_batches(a, ds, idx, ON)) == 2


def test_model_reads_the_dataset_as_it_is_now(measure_data: Path):
	import dataclasses

	ds = load_dataset(measure_data)
	assert by_id(latest_rows(run(ds, "A", active=ON)[0]))["RM01"]["reason_code"] == "measure_record_confirmed"
	v = next(x for x in ds.manual if x.record_id == "MR0000001")
	later = v.available + timedelta(minutes=5)
	ds.manual.append(dataclasses.replace(v, value_1=684.0, order_at=later, updated_at=later, available=later))
	assert by_id(latest_rows(run(ds, "B", active=ON)[0]))["RM01"]["reason_code"] == "measure_record_invalid"
