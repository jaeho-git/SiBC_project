"""Standalone nightly batch (run_nightly.py): runs in a temporary VISTA_ROOT, never in the repo."""

from __future__ import annotations

import csv
import fcntl
import hashlib
import json
import os
import signal
import subprocess
import sys
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from tests.test_v1 import D, plan_fixture, ts

CODE = Path(__file__).resolve().parents[1]
TZ = timezone(timedelta(hours=8))
FIRST = datetime(D.year, D.month, D.day, 6, 0, tzinfo=TZ) + timedelta(days=1)


def batch(days_after_first: int = 0) -> str:
	return (FIRST + timedelta(days=days_after_first)).isoformat()


def publish(folder: Path, export_id: str = "e1") -> None:
	"""What the exporter does last: declare the files of one export."""
	files = {p.name: {"sha256": hashlib.sha256(p.read_bytes()).hexdigest()} for p in sorted(folder.glob("*.csv"))}
	(folder / "_manifest.json").write_text(json.dumps({"export_id": export_id, "files": files}), encoding="utf-8")


def inbox(root: Path, name: str = "inbox") -> Path:
	folder = root / "00_Data" / name
	folder.mkdir(parents=True)
	plan_fixture(folder)
	publish(folder)
	return folder


def nightly(root: Path, *args: str, dataset: str = "inbox") -> tuple[int, dict]:
	proc = subprocess.run(
		[sys.executable, str(CODE / "run_nightly.py"), *args],
		env={**os.environ, "VISTA_ROOT": str(root)}, capture_output=True, text=True, cwd=root,
	)
	latest = root / "01_Results" / "nightly" / dataset / "latest_status.json"
	return proc.returncode, json.loads(latest.read_text(encoding="utf-8")) if latest.is_file() else {}


def state(root: Path, dataset: str = "inbox") -> dict:
	p = root / "01_Results" / "nightly" / dataset / "state.json"
	return json.loads(p.read_text(encoding="utf-8")) if p.is_file() else {}


def latest_ids(root: Path, st: dict) -> set[str]:
	with (root / st["latest_results"]).open(encoding="utf-8-sig", newline="") as h:
		return {r["routine_activity_id"] for r in csv.DictReader(h)}


def append(folder: Path, table: str, row: dict) -> None:
	with (folder / f"{table}.csv").open(encoding="utf-8", newline="") as h:
		cols = next(csv.reader(h))
	with (folder / f"{table}.csv").open("a", encoding="utf-8", newline="") as h:
		csv.DictWriter(h, fieldnames=cols).writerow({c: row.get(c, "") for c in cols})


def test_no_input_is_recorded_and_ends_cleanly(tmp_path: Path):
	code, st = nightly(tmp_path)  # inbox does not exist
	assert code == 0 and st["status"] == "no_input"
	(tmp_path / "00_Data" / "inbox").mkdir(parents=True)
	code, st = nightly(tmp_path)  # inbox exists but is empty
	assert code == 0 and st["status"] == "no_input"
	assert state(tmp_path) == {}
	assert len(list((tmp_path / "01_Results" / "nightly" / "inbox" / "status").iterdir())) == 2


def test_files_without_manifest_or_not_matching_it_are_not_judged(tmp_path: Path):
	folder = inbox(tmp_path)
	(folder / "_manifest.json").unlink()
	code, st = nightly(tmp_path, "--as-of", batch())
	assert code == 2 and st["status"] == "input_not_usable" and "manifest" in st["detail"]
	publish(folder)
	(folder / "routine_answers.csv").write_text("routine_activity_id\n", encoding="utf-8")  # truncated mid-write
	code, st = nightly(tmp_path, "--as-of", batch())
	assert code == 2 and "does not match" in st["detail"]
	assert not (tmp_path / "01_Results" / "v1").exists() and state(tmp_path) == {}


def test_missing_required_file_is_refused(tmp_path: Path):
	folder = inbox(tmp_path)
	(folder / "step_snapshots.csv").unlink()
	publish(folder)
	code, st = nightly(tmp_path, "--as-of", batch())
	assert code == 2 and "step_snapshots" in st["detail"]


def test_nights_judge_then_skip_then_continue_from_last_success(tmp_path: Path):
	inbox(tmp_path)
	code, st = nightly(tmp_path, "--as-of", batch())
	assert code == 0 and st["status"] == "ok", st
	assert st["since"] is None and st["assignments_judged"] > 0 and st["source_key_check"] == "off"
	assert all(v == 0 for v in st["safety_checks"].values())
	assert state(tmp_path)["last_as_of"] == batch()

	code, st = nightly(tmp_path, "--as-of", batch())  # same batch again
	assert code == 0 and st["status"] == "already_done"

	code, st = nightly(tmp_path, "--as-of", batch(1))
	assert code == 0 and st["status"] == "ok" and st["since"] == batch() and "rejudge_all" not in st
	assert state(tmp_path)["last_as_of"] == batch(1)


def test_a_row_exported_late_with_old_times_is_still_judged(tmp_path: Path):
	folder = inbox(tmp_path)
	assert nightly(tmp_path, "--as-of", batch())[0] == 0
	append(folder, "routine_answers", {
		"routine_activity_id": "RA0000199", "user_id": "VU0003", "routine_code": "VR0025", "domain": "exercise",
		"assigned_date": D.isoformat(), "delivered_at": ts(D, 7, 0), "answered_at": ts(D, 20, 0), "answer_value": "Y",
		"answer_raw": '{"answer": "Y"}',
	})
	publish(folder, "e2")
	code, st = nightly(tmp_path, "--as-of", batch(1))
	assert code == 0 and st["status"] == "ok" and st.get("rejudge_all") is True and "late" in st["rejudge_reason"], st
	assert "RA0000199" in latest_ids(tmp_path, st)


def test_changed_routine_definition_judges_everything_again(tmp_path: Path):
	folder = inbox(tmp_path)
	assert nightly(tmp_path, "--as-of", batch())[0] == 0
	text = (folder / "routine_catalog.csv").read_text(encoding="utf-8").replace("10분 걷기,", "10분 산책,", 1)
	(folder / "routine_catalog.csv").write_text(text, encoding="utf-8")
	publish(folder, "e2")
	code, st = nightly(tmp_path, "--as-of", batch(1))
	assert code == 0 and st.get("rejudge_all") is True and st["assignments_judged"] == 4, st


def test_state_belongs_to_one_dataset(tmp_path: Path):
	inbox(tmp_path)
	inbox(tmp_path, "production")
	assert nightly(tmp_path, "--as-of", batch(1))[0] == 0
	code, st = nightly(tmp_path, "--as-of", batch(1), "--input-dir", str(tmp_path / "00_Data" / "production"), dataset="production")
	assert code == 0 and st["status"] == "ok" and st["since"] is None  # does not inherit inbox's point


def test_future_batch_and_other_time_zone_are_refused(tmp_path: Path):
	folder = inbox(tmp_path)
	code, st = nightly(tmp_path, "--as-of", "2999-01-01T06:00:00+08:00")
	assert code == 2 and "future" in st["detail"] and state(tmp_path) == {}
	text = (folder / "users.csv").read_text(encoding="utf-8").replace("Asia/Shanghai", "Asia/Tokyo", 1)
	(folder / "users.csv").write_text(text, encoding="utf-8")
	publish(folder)
	code, st = nightly(tmp_path, "--as-of", batch())
	assert code == 2 and "time zone" in st["detail"]


def test_a_left_over_folder_of_the_same_batch_gets_a_new_run_id(tmp_path: Path):
	inbox(tmp_path)
	stamp = FIRST.strftime("%Y%m%dT%H%M%z")
	(tmp_path / "01_Results" / "v1" / "inbox" / "runs" / f"nightly_{stamp}").mkdir(parents=True)  # a failed earlier attempt
	code, st = nightly(tmp_path, "--as-of", batch())
	assert code == 0 and st["run_id"] == f"nightly_{stamp}_r2"


def test_second_nightly_waits_for_the_running_one(tmp_path: Path):
	night = tmp_path / "01_Results" / "nightly"
	night.mkdir(parents=True)
	with open(night / ".lock", "w") as lock:
		fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
		code, st = nightly(tmp_path)
	assert code == 3 and st == {}  # latest_status.json is left to the running night
	assert len(list((night / "inbox" / "status").glob("locked_*.json"))) == 1


def test_the_scorer_keeps_the_lock_while_it_runs(tmp_path: Path):
	"""The lock fd is passed to the scorer: a stuck scorer keeps it even after the parent is gone."""
	sleeper = tmp_path / "sleep.py"
	sleeper.write_text("import time\ntime.sleep(5)\n", encoding="utf-8")
	lock_path = tmp_path / ".lock"
	with open(lock_path, "w") as lock:
		fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
		child = subprocess.Popen([sys.executable, str(sleeper)], pass_fds=(lock.fileno(),))
	time.sleep(0.2)  # the parent's handle is closed now
	with open(lock_path, "w") as other:
		try:
			fcntl.flock(other, fcntl.LOCK_EX | fcntl.LOCK_NB)
			held = False
		except BlockingIOError:
			held = True
	child.send_signal(signal.SIGKILL)
	child.wait()
	assert held


def test_removed_past_row_and_new_definition_are_judged_again(tmp_path: Path):
	folder = inbox(tmp_path)
	assert nightly(tmp_path, "--as-of", batch())[0] == 0
	lines = (folder / "step_snapshots.csv").read_text(encoding="utf-8").splitlines(keepends=True)
	(folder / "step_snapshots.csv").write_text("".join(lines[:-1]), encoding="utf-8")  # a past snapshot withdrawn
	publish(folder, "e2")
	code, st = nightly(tmp_path, "--as-of", batch(1))
	assert code == 0 and st.get("rejudge_all") is True and "removed" in st["rejudge_reason"], st

	append(folder, "routine_catalog", {  # a definition that was missing before
		"routine_code": "EX_NEW", "domain": "exercise", "behavior_type": "walk", "title": "걷기", "question_text": "걸으셨나요?",
		"answer_type": "binary", "step_verifiable": "Y", "active_yn": "Y",
	})
	publish(folder, "e3")
	code, st = nightly(tmp_path, "--as-of", batch(2))
	assert code == 0 and st.get("rejudge_all") is True, st


def test_a_user_added_after_their_assignments_judges_everything_again(tmp_path: Path):
	folder = inbox(tmp_path)
	append(folder, "routine_answers", {
		"routine_activity_id": "RA0000299", "user_id": "VU0009", "routine_code": "VR0025", "domain": "exercise",
		"assigned_date": D.isoformat(), "delivered_at": ts(D, 7, 0),
	})
	publish(folder)
	assert nightly(tmp_path, "--as-of", batch())[0] == 0  # VU0009 unknown: a format_error row
	append(folder, "users", {"user_id": "VU0009", "timezone": "Asia/Shanghai", "step_granularity": "snapshot"})
	publish(folder, "e2")
	code, st = nightly(tmp_path, "--as-of", batch(1))
	assert code == 0 and st.get("rejudge_all") is True, st


def test_scorer_refuses_bytes_that_do_not_match_the_manifest(tmp_path: Path):
	folder = inbox(tmp_path)
	man = tmp_path / "manifest.json"
	man.write_text((folder / "_manifest.json").read_text(encoding="utf-8"), encoding="utf-8")
	(folder / "users.csv").write_text("user_id\n", encoding="utf-8")  # changed after the manifest was checked
	proc = subprocess.run(
		[sys.executable, str(CODE / "scripts" / "run_scoring.py"), "--data", str(folder), "--mode", "batch",
		 "--as-of", batch(), "--run-id", "x1", "--no-source-key-check", "--manifest", str(man)],
		env={**os.environ, "VISTA_ROOT": str(tmp_path)}, capture_output=True, text=True,
	)
	assert proc.returncode != 0 and "manifest" in proc.stderr
	assert not (tmp_path / "01_Results" / "v1" / "inbox" / "latest_reliability_results.csv").exists()


def test_an_answer_filled_in_later_stays_incremental(tmp_path: Path):
	folder = inbox(tmp_path)
	assert nightly(tmp_path, "--as-of", batch())[0] == 0  # RA0000104 has no answer yet
	text = (folder / "routine_answers.csv").read_text(encoding="utf-8")
	old = next(line for line in text.splitlines() if line.startswith("RA0000104,"))
	parts = old.split(",")
	parts[8], parts[9], parts[10] = ts(D + timedelta(days=1), 9, 0), "Y", '"{""answer"": ""Y""}"'
	(folder / "routine_answers.csv").write_text(text.replace(old, ",".join(parts)), encoding="utf-8")
	publish(folder, "e2")
	code, st = nightly(tmp_path, "--as-of", batch(1))
	assert code == 0 and "rejudge_all" not in st and st["assignments_judged"] < 4, st  # not everything again


def test_deleted_assignment_leaves_the_latest_results(tmp_path: Path):
	folder = inbox(tmp_path)
	code, st = nightly(tmp_path, "--as-of", batch())
	assert "RA0000101" in latest_ids(tmp_path, st)
	text = (folder / "routine_answers.csv").read_text(encoding="utf-8")
	text = "".join(line for line in text.splitlines(keepends=True) if not line.startswith("RA0000101,"))
	(folder / "routine_answers.csv").write_text(text, encoding="utf-8")
	publish(folder, "e2")
	code, st = nightly(tmp_path, "--as-of", batch(1))
	assert code == 0 and st.get("rejudge_all") is True
	assert "RA0000101" not in latest_ids(tmp_path, st)


def test_repeated_row_and_overdue_answer_judge_everything_again(tmp_path: Path):
	folder = inbox(tmp_path)
	assert nightly(tmp_path, "--as-of", batch())[0] == 0
	line = (folder / "routine_catalog.csv").read_text(encoding="utf-8").splitlines()[1]
	with (folder / "routine_catalog.csv").open("a", encoding="utf-8") as h:
		h.write(line + "\n")  # the same definition twice makes both invalid
	publish(folder, "e2")
	code, st = nightly(tmp_path, "--as-of", batch(1))
	assert code == 0 and st.get("rejudge_all") is True, st

	folder2 = inbox(tmp_path, "other")
	assert nightly(tmp_path, "--as-of", batch(1), "--input-dir", str(folder2), dataset="other")[0] == 0
	append(folder2, "routine_answers", {  # exported late, answered only after the next batch
		"routine_activity_id": "RA0000399", "user_id": "VU0003", "routine_code": "VR0025", "domain": "exercise",
		"assigned_date": D.isoformat(), "delivered_at": ts(D, 7, 0), "answered_at": batch(2)[:11] + "06:10:00+08:00",
		"answer_value": "Y", "answer_raw": '{"answer": "Y"}',
	})
	publish(folder2, "e2")
	code, st = nightly(tmp_path, "--as-of", batch(2), "--input-dir", str(folder2), dataset="other")
	assert code == 0 and st.get("rejudge_all") is True and "RA0000399" in latest_ids(tmp_path, st), st


def _edit_answer(folder: Path, rid: str, change) -> None:
	text = (folder / "routine_answers.csv").read_text(encoding="utf-8")
	old = next(line for line in text.splitlines() if line.startswith(rid + ","))
	(folder / "routine_answers.csv").write_text(text.replace(old, change(old)), encoding="utf-8")


def test_extra_cells_and_rescheduled_assignment_judge_everything_again(tmp_path: Path):
	folder = inbox(tmp_path)
	assert nightly(tmp_path, "--as-of", batch())[0] == 0
	_edit_answer(folder, "RA0000101", lambda line: line + ",extra")  # a cell past the header
	publish(folder, "e2")
	code, st = nightly(tmp_path, "--as-of", batch(1))
	assert code == 0 and st.get("rejudge_all") is True, st

	_edit_answer(folder, "RA0000101", lambda line: line.removesuffix(",extra").replace(D.isoformat(), (D + timedelta(days=10)).isoformat()))
	publish(folder, "e3")
	code, st = nightly(tmp_path, "--as-of", batch(2))
	assert code == 0 and st.get("rejudge_all") is True, st
	assert "RA0000101" not in latest_ids(tmp_path, st)  # not due yet: its old judgment is gone
	code, st = nightly(tmp_path, "--as-of", batch(3))  # an unchanged export the next night
	assert code == 0 and "rejudge_all" not in st and "RA0000101" not in latest_ids(tmp_path, st), st


def test_a_user_added_after_their_manual_records_judges_everything_again(tmp_path: Path):
	folder = tmp_path / "00_Data" / "inbox"
	folder.mkdir(parents=True)
	plan_fixture(folder)
	text = (folder / "users.csv").read_text(encoding="utf-8")
	line = next(x for x in text.splitlines() if x.startswith("VU0003,"))
	(folder / "users.csv").write_text(text.replace(line + "\n", ""), encoding="utf-8")
	publish(folder)
	assert nightly(tmp_path, "--as-of", batch())[0] == 0
	(folder / "users.csv").write_text(text, encoding="utf-8")
	publish(folder, "e2")
	code, st = nightly(tmp_path, "--as-of", batch(1))
	assert code == 0 and st.get("rejudge_all") is True and "after their data" in st["rejudge_reason"], st


def test_a_repeated_assignment_id_judges_everything_again(tmp_path: Path):
	folder = inbox(tmp_path)
	assert nightly(tmp_path, "--as-of", batch())[0] == 0
	append(folder, "routine_answers", {
		"routine_activity_id": "RA0000101", "user_id": "VU0001", "routine_code": "VR0025", "domain": "exercise",
		"assigned_date": (D + timedelta(days=20)).isoformat(), "delivered_at": ts(D + timedelta(days=20), 7, 0),
	})
	publish(folder, "e2")
	code, st = nightly(tmp_path, "--as-of", batch(1))
	assert code == 0 and st.get("rejudge_all") is True and "more than once" in st["rejudge_reason"], st
	with (tmp_path / st["latest_results"]).open(encoding="utf-8-sig", newline="") as h:
		row = next(r for r in csv.DictReader(h) if r["routine_activity_id"] == "RA0000101")
	assert row["reason_code"] == "format_error"  # the due row stays, as an error, not hidden by the future copy


def test_merge_starts_from_the_accepted_results_not_the_public_file(tmp_path: Path):
	inbox(tmp_path)
	code, st = nightly(tmp_path, "--as-of", batch())
	public = tmp_path / st["latest_results"]
	public.write_text(public.read_text(encoding="utf-8-sig").splitlines()[0] + "\n", encoding="utf-8")  # emptied by someone
	code, st = nightly(tmp_path, "--as-of", batch(1))
	assert code == 0 and "rejudge_all" not in st, st
	assert {"RA0000101", "RA0000102", "RA0000103", "RA0000104"} <= latest_ids(tmp_path, st)
	accepted = tmp_path / "01_Results" / "nightly" / "inbox" / "accepted" / f"{st['run_id']}.csv"
	accepted.write_text("changed", encoding="utf-8")
	code, st = nightly(tmp_path, "--as-of", batch(2))
	assert code == 0 and st.get("rejudge_all") is True and "accepted" in st["rejudge_reason"], st


def test_blank_assignment_id_is_not_in_the_latest_results(tmp_path: Path):
	folder = inbox(tmp_path)
	append(folder, "routine_answers", {
		"routine_activity_id": "", "user_id": "VU0001", "routine_code": "VR0025", "domain": "exercise",
		"assigned_date": D.isoformat(), "delivered_at": ts(D, 7, 0),
	})
	publish(folder)
	code, st = nightly(tmp_path, "--as-of", batch())
	assert code == 0 and "" not in latest_ids(tmp_path, st), st


def test_a_full_night_states_every_users_patterns(tmp_path: Path):
	folder = inbox(tmp_path)
	assert nightly(tmp_path, "--as-of", batch())[0] == 0
	(folder / "manual_records.csv").unlink()  # all records withdrawn: earlier patterns must clear
	publish(folder, "e2")
	code, st = nightly(tmp_path, "--as-of", batch(1))
	assert code == 0 and st.get("rejudge_all") is True, st
	with (tmp_path / st["results_dir"] / "input_quality_user_patterns.csv").open(encoding="utf-8-sig", newline="") as h:
		rows = list(csv.DictReader(h))
	assert {r["user_id"] for r in rows} == {"VU0001", "VU0002", "VU0003"} and all(r["user_patterns"] == "" for r in rows)


def test_padded_header_does_not_hide_another_time_zone(tmp_path: Path):
	folder = inbox(tmp_path)
	text = (folder / "users.csv").read_text(encoding="utf-8").replace("timezone", " timezone ", 1).replace("Asia/Shanghai", "Asia/Tokyo")
	(folder / "users.csv").write_text(text, encoding="utf-8")
	publish(folder)
	code, st = nightly(tmp_path, "--as-of", batch())
	assert code == 2 and "time zone" in st["detail"], st


def test_padded_headers_still_find_a_user_added_after_their_assignments(tmp_path: Path):
	folder = inbox(tmp_path)
	for table in ("users", "routine_answers"):
		text = (folder / f"{table}.csv").read_text(encoding="utf-8")
		(folder / f"{table}.csv").write_text(text.replace("user_id", " user_id ", 1), encoding="utf-8")
	append(folder, "routine_answers", {
		" user_id ": "VU0009", "routine_activity_id": "RA0000299", "routine_code": "VR0025", "domain": "exercise",
		"assigned_date": D.isoformat(), "delivered_at": ts(D, 7, 0),
	})
	publish(folder)
	assert nightly(tmp_path, "--as-of", batch())[0] == 0
	append(folder, "users", {" user_id ": "VU0009", "timezone": "Asia/Shanghai", "step_granularity": "snapshot"})
	publish(folder, "e2")
	code, st = nightly(tmp_path, "--as-of", batch(1))
	assert code == 0 and st.get("rejudge_all") is True and "after their data" in st["rejudge_reason"], st


def test_a_time_the_model_rejects_does_not_count_as_a_trigger(tmp_path: Path):
	folder = inbox(tmp_path)
	assert nightly(tmp_path, "--as-of", batch())[0] == 0
	append(folder, "routine_answers", {  # exported late; the answer time has a space instead of T
		"routine_activity_id": "RA0000499", "user_id": "VU0003", "routine_code": "VR0025", "domain": "exercise",
		"assigned_date": D.isoformat(), "delivered_at": ts(D, 7, 0),
		"answered_at": (FIRST + timedelta(hours=3)).isoformat().replace("T", " "), "answer_value": "Y",
	})
	publish(folder, "e2")
	code, st = nightly(tmp_path, "--as-of", batch(1))
	assert code == 0 and st.get("rejudge_all") is True and "RA0000499" in latest_ids(tmp_path, st), st


def test_a_changed_model_fingerprint_judges_everything_again(tmp_path: Path):
	inbox(tmp_path)
	assert nightly(tmp_path, "--as-of", batch())[0] == 0
	state_path = tmp_path / "01_Results" / "nightly" / "inbox" / "state.json"
	st = json.loads(state_path.read_text(encoding="utf-8"))
	assert len(st["model_sha256"]) == 64
	st["model_sha256"] = "0" * 64  # as if config/domains.json or the model code had changed since
	state_path.write_text(json.dumps(st), encoding="utf-8")
	code, st = nightly(tmp_path, "--as-of", batch(1))
	assert code == 0 and st.get("rejudge_all") is True and "configuration" in st["rejudge_reason"], st
