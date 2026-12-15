"""VISTA reliability model: standalone nightly batch.

One call = one daily batch (local 06:00). It is meant to be started once a day by an
external scheduler (Airflow task, CronJob, crontab), outside the API process:

	python run_nightly.py                                    # batch at the latest 06:00 that has passed
	python run_nightly.py --as-of 2026-03-02T06:00:00+08:00  # catch up a batch after the last successful one

Input: one folder per dataset (VISTA_INPUT_DIR or --input-dir; default <VISTA_ROOT>/00_Data/inbox)
holding a complete, cumulative export in the model's CSV format (docs/MODEL_BUILD_PLAN.md section
4): users, routine_catalog, routine_answers, step_snapshots are required, manual_records optional.
The exporter writes the CSVs first and ``_manifest.json`` last; the manifest names one export
(``export_id``) and the sha256 of every file in it. Without a manifest, or when a file does not
match it, nothing is judged; the scorer also checks the bytes it read against the manifest before
it writes anything (--manifest), and the kept input copy is checked again afterwards.

While VISTA produces no operating data the folder is empty or missing: the night records
``no_input`` and ends with exit code 0, so the schedule can run every day before the data exists
and starts judging on the first night a complete export is there.

Judgment: scripts/run_scoring.py in batch mode. The night compares the export with the one the last
successful night judged. When the export only grew the way the model's own triggers handle (new
rows that arrive in this batch or concern assignments not judged yet, answers filled in), it runs
with --since = the last successful batch time, so only assignments with something new are judged
(late data is judged again and kept as a new row). Any other change (columns or extra cells,
routine definitions, a user changed or added after their data, a row removed or repeated, an
assignment changed other than by filling in its answer, a snapshot or manual record changed, a row
exported late with old times) makes the night judge every due assignment again with the data at
this batch, and the latest results are then this night's alone (``rejudge_all`` and
``rejudge_reason`` in the status). The combined latest results
keep only assignments that are in the current export. A failed or unusable night does not move the
point, so the next night covers the gap. The source-key check of run_scoring (it compares outputs
with the SiBC routine export used to build persona data) is turned off: operation data carries
real VISTA user ids.

Paths (VISTA_ROOT, default: this folder; point it at a writable volume in a deployment):
	01_Results/v1/<dataset>/runs/<run_id>/                   per-night results (run_scoring)
	01_Results/v1/<dataset>/latest_reliability_results.csv   latest row per assignment
	00_Data/runs/<dataset>/<run_id>/                         the input copy each night judged
	01_Results/nightly/<dataset>/state.json                  last successful batch time and export
	01_Results/nightly/<dataset>/status/, latest_status.json what each night did
<dataset> is the input folder name.

Exit codes: 0 ok / no_input / already_done, 1 failed or unusable, 2 input not usable
(no manifest, file mismatch, missing file, unsupported time zone, batch time in the future),
3 another nightly is still running (reported on stdout and in status/, not latest_status.json).
"""

from __future__ import annotations

import argparse
import csv
import fcntl
import hashlib
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
from datetime import date, datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

CODE_ROOT = Path(__file__).resolve().parent
ROOT = Path(os.environ.get("VISTA_ROOT", CODE_ROOT)).resolve()
SCORING = CODE_ROOT / "scripts" / "run_scoring.py"
sys.path.insert(0, str(CODE_ROOT))

from vista_reliability.contracts import SPECS, _value_issue, parse_ts  # noqa: E402

CUTOFF_HOUR = 6  # the model's daily batch time (vista_reliability.data.batch_time_on)
REQUIRED = ("users", "routine_catalog", "routine_answers", "step_snapshots")
OPTIONAL = ("manual_records",)
TABLES = REQUIRED + OPTIONAL
MANIFEST = "_manifest.json"
DEFAULT_TZ = "Asia/Shanghai"  # VISTA users are on +08:00; override with VISTA_NIGHTLY_TIMEZONE
ZONE = ZoneInfo(DEFAULT_TZ)  # the nightly zone of this run (set in main)
ANSWER_FIELDS = ("answered_at", "answer_value", "answer_raw")  # the only change allowed to a judged row


def model_fingerprint() -> str:
	"""sha256 over the rule configuration and the judging code; a change re-judges everything."""
	h = hashlib.sha256()
	files = [CODE_ROOT / "config" / "domains.json", SCORING, *sorted((CODE_ROOT / "vista_reliability").glob("*.py"))]
	for f in files:
		h.update(f.relative_to(CODE_ROOT).as_posix().encode() + b"\0" + f.read_bytes() + b"\0")
	return h.hexdigest()


class InputError(Exception):
	"""The export cannot be judged as it is (exit code 2)."""


def latest_batch(now: datetime, zone: ZoneInfo) -> datetime:
	"""Latest local 06:00 at or before ``now``."""
	local = now.astimezone(zone)
	b = datetime.combine(local.date(), time(CUTOFF_HOUR), tzinfo=zone)
	return b if b <= local else datetime.combine(local.date() - timedelta(days=1), time(CUTOFF_HOUR), tzinfo=zone)


def _write_json(path: Path, data: dict) -> None:
	"""Write through a temporary file in the same folder, so a reader never sees half a file."""
	path.parent.mkdir(parents=True, exist_ok=True)
	fd, tmp = tempfile.mkstemp(prefix=".tmp-", suffix=".json", dir=path.parent)
	with os.fdopen(fd, "w", encoding="utf-8") as handle:
		json.dump(data, handle, ensure_ascii=False, indent=1)
	os.replace(tmp, path)


def sha256(path: Path) -> str:
	h = hashlib.sha256()
	with path.open("rb") as handle:
		for block in iter(lambda: handle.read(1 << 20), b""):
			h.update(block)
	return h.hexdigest()


# --- input -------------------------------------------------------------------------------------


def read_manifest(folder: Path) -> dict | None:
	"""The export's manifest, or None when the folder holds no export at all (no_input)."""
	present = [t for t in TABLES if (folder / f"{t}.csv").is_file()] if folder.is_dir() else []
	man_path = folder / MANIFEST
	if not man_path.is_file():
		if present:
			raise InputError("input files without _manifest.json (export not finished or not declared)")
		return None
	man = json.loads(man_path.read_text(encoding="utf-8"))
	files = man.get("files")
	if not isinstance(man.get("export_id"), str) or not man["export_id"] or not isinstance(files, dict):
		raise InputError("_manifest.json needs export_id and files")
	listed = {name.removesuffix(".csv") for name in files}
	missing = [t for t in REQUIRED if t not in listed]
	if missing:
		raise InputError(f"required files not in the export: {', '.join(missing)}")
	unknown = sorted(listed - set(TABLES))
	if unknown:
		raise InputError(f"files the model does not read are listed: {', '.join(unknown)}")
	stray = [t for t in present if t not in listed]
	if stray:
		raise InputError(f"files not in this export are in the folder: {', '.join(stray)}")
	return man


def check_files(folder: Path, man: dict) -> None:
	"""Every listed file is there and matches its sha256."""
	for name, info in man["files"].items():
		path = folder / (name if name.endswith(".csv") else f"{name}.csv")
		if not path.is_file():
			raise InputError(f"{path.name} is listed but missing")
		if sha256(path) != str((info or {}).get("sha256", "")).lower():
			raise InputError(f"{path.name} does not match the manifest (still being written or from another export)")


def check_time_zones(folder: Path, zone: ZoneInfo, as_of: datetime) -> None:
	"""One batch time serves every user only when they share the nightly zone's 06:00."""
	other = 0
	with (folder / "users.csv").open(encoding="utf-8-sig", newline="") as handle:
		for row in csv.DictReader(handle):
			row = {(k or "").strip(): v for k, v in row.items()}  # the model strips header names too
			name = (row.get("timezone") or "").strip()
			try:
				z = ZoneInfo(name)
			except Exception:  # noqa: BLE001 - an unreadable zone is a row format error for the model
				continue
			if any(z.utcoffset(t) != zone.utcoffset(t) for t in (as_of, as_of - timedelta(days=183))):
				other += 1
	if other:
		raise InputError(f"{other} user(s) in a time zone with another local 06:00; run them as a separate dataset")


def _rows(path: Path) -> list[dict]:
	if not path.is_file():
		return []
	with path.open(encoding="utf-8-sig", newline="") as handle:
		# header names stripped as the model reads them; cells past the header stay under None
		return [{(k.strip() if k is not None else None): v for k, v in r.items()} for r in csv.DictReader(handle)]


def _key(row: dict) -> tuple:
	"""Comparable form of a row, including any cells past the header (the model flags those)."""
	extra = row.get(None) or []
	cells = tuple(sorted((k, (v or "").strip()) for k, v in row.items() if k is not None))
	return cells + ((("\x00extra", tuple(c.strip() for c in extra)),) if any(c.strip() for c in extra) else ())


def _header(path: Path) -> list[str] | None:
	if not path.is_file():
		return None
	with path.open(encoding="utf-8-sig", newline="") as handle:
		return [h.strip() for h in next(csv.reader(handle), [])]


def _parse(text: str, kind: str) -> datetime | date | None:
	text = (text or "").strip()
	if not text:
		return None
	if _value_issue(kind, text) is not None:  # exactly the model's format rules: what it rejects, we do not use
		return None
	return date.fromisoformat(text) if kind == "date" else parse_ts(text)


def _ts(text: str) -> datetime | None:
	t = _parse(text, "ts")
	return t if isinstance(t, datetime) and t.utcoffset() is not None else None


def _batch_after(t: datetime) -> datetime:
	"""First daily batch at or after ``t`` (vista_reliability.data.next_batch in the nightly zone)."""
	b = datetime.combine(t.astimezone(ZONE).date(), time(CUTOFF_HOUR), tzinfo=ZONE)
	return b if b >= t else b + timedelta(days=1)


def _first_judgment(text: str) -> datetime | None:
	d = _parse(text, "date")
	if not isinstance(d, date) or isinstance(d, datetime):
		return None
	return datetime.combine(d + timedelta(days=1), time(CUTOFF_HOUR), tzinfo=ZONE)


def _covered(table: str, r: dict, since: datetime, as_of: datetime) -> bool:
	"""True when the model's own triggers judge this new row correctly in this batch or a later one.

	A row is covered when the batch that it triggers falls in (since, as_of], or when the assignment
	it concerns has not had its first judgment yet (first judgment after since). Anything else (all
	triggers at or before since, or only after as_of while the first judgment has passed) is not.
	"""
	if table == "routine_answers":
		first = _first_judgment(r.get("assigned_date", ""))
		if first is None:
			return False
		if first > since:
			return True
		ans = _ts(r.get("answered_at", ""))
		return ans is not None and since < _batch_after(ans) <= as_of
	if table == "step_snapshots":
		first = _first_judgment(r.get("date", ""))
		arrival = _ts(r.get("synced_at", "")) or _ts(r.get("captured_at", ""))
		if first is None or arrival is None:
			return False
		return first > since or since < _batch_after(arrival) <= as_of
	# manual_records: input quality judges records that arrive in (since, as_of]
	written = [t for t in (_ts(r.get("entered_at", "")), _ts(r.get("updated_at", ""))) if t is not None]
	arrival = _ts(r.get("synced_at", "")) or (max(written) if written else None)
	return arrival is not None and since < arrival <= as_of


def export_change(new: Path, old: Path, since: datetime, as_of: datetime) -> tuple[str, str]:
	"""("incremental", "") when the export only grew the way --since handles, else ("full", reason).

	Incremental needs: the same routine definitions; users only added, and only users without
	earlier assignments; no duplicate rows; no row removed; a routine answer or snapshot changed only
	by a new version of the same assignment or capture; manual records only added; and every new row
	covered by the model's own triggers (``_covered``). Anything else re-judges every assignment.
	"""
	from collections import Counter

	def count(folder: Path, table: str) -> Counter:
		return Counter(_key(r) for r in _rows(folder / f"{table}.csv"))

	for table in TABLES:
		if _header(old / f"{table}.csv") != _header(new / f"{table}.csv"):
			return "full", f"the columns of {table} changed"
	if count(old, "routine_catalog") != count(new, "routine_catalog"):
		return "full", "routine definitions changed"
	u_old, u_new = count(old, "users"), count(new, "users")
	if any(u_new[k] < n for k, n in u_old.items()) or any(n > 1 for n in u_new.values()):
		return "full", "a user row was changed, removed or repeated"
	seen_before = {
		(r.get("user_id") or "").strip()
		for t in ("routine_answers", "step_snapshots", "manual_records") for r in _rows(old / f"{t}.csv")
	}
	for k in u_new.keys() - u_old.keys():
		if dict(k).get("user_id", "") in seen_before:
			return "full", "a user was added after their data"
	ids = Counter((r.get("routine_activity_id") or "").strip() for r in _rows(new / "routine_answers.csv"))
	if any(n > 1 for n in ids.values()):
		return "full", "an assignment id appears more than once"
	for table in ("routine_answers", "step_snapshots", "manual_records"):
		rows_new = _rows(new / f"{table}.csv")
		c_old, c_new = count(old, table), Counter(_key(r) for r in rows_new)
		if any(n > 1 for n in c_new.values()) or any(0 < c_new[k] < n for k, n in c_old.items()):
			return "full", f"repeated rows in {table}"
		by_key = {_key(r): r for r in rows_new}
		added = [by_key[k] for k in c_new.keys() - c_old.keys()]
		removed = [dict(k) for k in c_old.keys() - c_new.keys()]
		if removed:
			if table != "routine_answers":
				return "full", f"rows changed or removed in {table}"
			# allowed: an unanswered assignment whose answer was filled in, nothing else changed
			fill = lambda r: tuple((k, v) for k, v in sorted(r.items()) if k not in ANSWER_FIELDS)  # noqa: E731
			new_by_id = {(r.get("routine_activity_id") or "").strip(): r for r in added}
			for r in removed:
				n = new_by_id.get((r.get("routine_activity_id") or "").strip())
				if n is None or any((r.get(f) or "").strip() for f in ANSWER_FIELDS) or fill(r) != fill(dict(_key(n))):
					return "full", "rows changed or removed in routine_answers"
		for r in added:
			if not _covered(table, r, since, as_of):
				return "full", f"a row in {table} is not covered by this batch (exported late or out of order)"
	return "incremental", ""


# --- one night ---------------------------------------------------------------------------------


def free_run_id(base: str, res_area: Path, inp_area: Path) -> str:
	"""``base``, or ``base_r2``, ``base_r3`` ... when an earlier attempt of the same batch left a folder."""
	run_id, n = base, 1
	while (res_area / run_id).exists() or (inp_area / run_id).exists():
		n += 1
		run_id = f"{base}_r{n}"
	return run_id


_child: subprocess.Popen | None = None


def _stop(signum, _frame):  # the scheduler cancels the night: stop the scorer too, then exit
	if _child is not None and _child.poll() is None:
		_child.terminate()
		try:
			_child.wait(timeout=30)
		except subprocess.TimeoutExpired:
			_child.kill()
			_child.wait()
	raise SystemExit(128 + signum)


def nightly(as_of: datetime, input_dir: Path, zone: ZoneInfo, lock_fd: int, now: datetime) -> tuple[int, dict, dict | None]:
	"""Run one nightly batch: (exit code, status record, new state to keep or None)."""
	global _child
	night = ROOT / "01_Results" / "nightly" / input_dir.name
	state_path = night / "state.json"
	state = json.loads(state_path.read_text(encoding="utf-8")) if state_path.is_file() else {}
	status = {"started_at": now.isoformat(timespec="seconds"), "as_of": as_of.isoformat(), "dataset": input_dir.name}
	if state and state.get("dataset") != input_dir.name:
		raise InputError("the state file belongs to another dataset")
	last = datetime.fromisoformat(state["last_as_of"]) if state.get("last_as_of") else None
	status["since"] = last.isoformat() if last else None

	if as_of > now:
		raise InputError("the batch time is in the future")
	if last is not None and as_of <= last:
		return 0, {**status, "status": "already_done", "detail": "this batch time is not after the last successful one"}, None

	man = read_manifest(input_dir)
	if man is None:
		return 0, {**status, "status": "no_input", "detail": "no VISTA export yet; nothing judged"}, None
	status["export_id"] = man["export_id"]
	check_files(input_dir, man)
	check_time_zones(input_dir, zone, as_of)

	res_area = ROOT / "01_Results" / "v1" / input_dir.name / "runs"
	inp_area = ROOT / "00_Data" / "runs" / input_dir.name
	since = last
	fingerprint = model_fingerprint()
	status["model_sha256"] = fingerprint
	accepted_dir = night / "accepted"  # the latest results as each successful night left them
	base = accepted_dir / f"{state.get('last_run_id', '')}.csv"
	if last is not None and state.get("last_run_id"):
		kind, reason = export_change(input_dir, inp_area / state["last_run_id"], last, as_of)
		if kind == "incremental" and (not base.is_file() or sha256(base) != state.get("accepted_sha256")):
			kind, reason = "full", "the accepted latest results of the last successful night are missing or changed"
		if kind == "incremental" and state.get("model_sha256") != fingerprint:
			kind, reason = "full", "the rule configuration or the model code changed"
		if kind == "full":
			since = None
			status.update(rejudge_all=True, rejudge_reason=reason)

	run_id = free_run_id(f"nightly_{as_of.strftime('%Y%m%dT%H%M%z')}", res_area, inp_area)
	man_copy = night / "manifest_in_use.json"  # the manifest as checked, even if the folder changes meanwhile
	_write_json(man_copy, man)
	cmd = [sys.executable, str(SCORING), "--data", str(input_dir), "--mode", "batch", "--as-of", as_of.isoformat(),
		"--run-id", run_id, "--no-source-key-check", "--manifest", str(man_copy), "--only-current-assignments"]
	if since is not None:
		cmd += ["--since", since.isoformat(), "--merge-latest", str(base)]
	else:  # every due assignment is judged now: the latest results are this run's, nothing older
		cmd += ["--latest-from-this-run"]
	# the scorer inherits the lock: it stays held until the scorer ends, even if this process dies
	_child = subprocess.Popen(cmd, env={**os.environ, "VISTA_ROOT": str(ROOT)}, pass_fds=(lock_fd,),
		stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
	_, err = _child.communicate()
	code, _child = _child.returncode, None
	status.update(run_id=run_id, returncode=code)
	summary_path = res_area / run_id / "run_summary.json"
	if code != 0 or not summary_path.is_file():
		lines = (err or "").strip().splitlines()  # run_scoring prints no input values in its error lines
		return 1, {**status, "status": "failed", "detail": lines[-1] if lines else "no run summary"}, None

	summary = json.loads(summary_path.read_text(encoding="utf-8"))
	status.update(
		rows_written=summary.get("rows_written"),
		assignments_judged=summary.get("assignments_judged"),
		final_decision_latest=summary.get("final_decision_latest"),
		format_issue_counts=summary.get("format_issue_counts"),
		safety_checks=summary.get("safety_checks"),
		source_key_check=summary.get("source_key_check"),
		results_dir=(res_area / run_id).relative_to(ROOT).as_posix(),
		latest_results=(res_area.parent / "latest_reliability_results.csv").relative_to(ROOT).as_posix(),
	)
	try:  # the copy the scorer judged must be the declared export, byte for byte
		check_files(inp_area / run_id, man)
	except InputError as exc:
		return 1, {**status, "status": "failed", "detail": f"judged copy is not the declared export: {exc}"}, None
	if summary.get("usable") is not True:
		return 1, {**status, "status": "unusable", "detail": "a safety check was not 0; results kept but not used"}, None
	# keep the published latest results of this night as the accepted base of the next one,
	# after checking that it holds this run's results (nothing else may write it meanwhile)
	published = res_area.parent / "latest_reliability_results.csv"
	with published.open(encoding="utf-8-sig", newline="") as handle:
		pub = {r["routine_activity_id"]: r for r in csv.DictReader(handle)}
	with (res_area / run_id / "reliability_results.csv").open(encoding="utf-8-sig", newline="") as handle:
		mine = [r for r in csv.DictReader(handle) if r["routine_activity_id"].strip()]
	if any(pub.get(r["routine_activity_id"]) != r for r in mine):  # every row of this run, as written
		return 1, {**status, "status": "failed", "detail": "the published latest results do not hold this run's results"}, None
	accepted_dir.mkdir(parents=True, exist_ok=True)
	fd, tmp = tempfile.mkstemp(prefix=".tmp-", suffix=".csv", dir=accepted_dir)
	os.close(fd)
	shutil.copyfile(published, tmp)
	os.replace(tmp, accepted_dir / f"{run_id}.csv")
	new_state = {
		"dataset": input_dir.name, "last_as_of": as_of.isoformat(), "last_run_id": run_id, "export_id": man["export_id"],
		"accepted_sha256": sha256(accepted_dir / f"{run_id}.csv"), "model_sha256": fingerprint,
	}
	return 0, {**status, "status": "ok"}, new_state


def main(argv: list[str] | None = None) -> int:
	global ZONE
	ap = argparse.ArgumentParser(description="VISTA reliability model nightly batch")
	ap.add_argument("--as-of", default=None, help="batch time, ISO 8601 with offset (default: latest local 06:00)")
	ap.add_argument("--input-dir", default=os.environ.get("VISTA_INPUT_DIR"), help="dataset folder of input CSVs")
	ap.add_argument("--timezone", default=os.environ.get("VISTA_NIGHTLY_TIMEZONE", DEFAULT_TZ))
	args = ap.parse_args(argv)
	input_dir = Path(args.input_dir).resolve() if args.input_dir else ROOT / "00_Data" / "inbox"
	night = ROOT / "01_Results" / "nightly" / input_dir.name
	night.mkdir(parents=True, exist_ok=True)
	stamp = datetime.now().astimezone().strftime("%Y%m%dT%H%M%S%f%z")

	with open(ROOT / "01_Results" / "nightly" / ".lock", "w") as lock:
		try:
			fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
		except BlockingIOError:
			status = {"status": "locked", "dataset": input_dir.name, "detail": "another nightly is running"}
			_write_json(night / "status" / f"locked_{stamp}.json", status)  # latest_status.json stays the running night's
			print(json.dumps(status))
			return 3
		signal.signal(signal.SIGTERM, _stop)
		new_state = None
		try:
			zone = ZONE = ZoneInfo(args.timezone)
			now = datetime.now(zone)
			if args.as_of:
				as_of = datetime.fromisoformat(args.as_of)
				if as_of.utcoffset() is None:
					raise InputError("--as-of needs a UTC offset")
			else:
				as_of = latest_batch(now, zone)
			code, status, new_state = nightly(as_of, input_dir, zone, lock.fileno(), now)
		except SystemExit as exc:  # cancelled (SIGTERM): the scorer was stopped; the state does not move
			code, status = int(exc.code or 1), {"status": "cancelled", "dataset": input_dir.name, "detail": "stopped by a signal"}
		except InputError as exc:
			code, status = 2, {"status": "input_not_usable", "dataset": input_dir.name, "detail": str(exc)}
		except Exception as exc:  # noqa: BLE001 - record the failure; no traceback (paths or values could hold keys)
			code, status = 1, {"status": "failed", "dataset": input_dir.name, "detail": f"nightly error: {type(exc).__name__}"}
		status["finished_at"] = datetime.now().astimezone().isoformat(timespec="seconds")
		name = status.get("run_id") or f"{status['status']}_{stamp}"
		try:
			_write_json(night / "status" / f"{name}.json", status)
			_write_json(night / "latest_status.json", status)
			if new_state is not None:  # the state moves last: a night is done only once its status is kept
				_write_json(night / "state.json", new_state)
		except OSError as exc:
			code = 1
			status = {**status, "status": "failed", "detail": f"status or state not written: {type(exc).__name__}"}
	print(json.dumps(status, ensure_ascii=False, indent=1))
	return code


if __name__ == "__main__":
	sys.exit(main())
