"""Data formats of plan section 4 and the format checker (plan 5.2 step 1).

``read_raw`` reads the CSV files; ``build_dataset`` checks them and returns
typed records. Nothing is repaired:

- definitions (users, routine catalog): a bad or duplicated key is unusable,
  and every assignment that refers to it ends as ``format_error``;
- assignments: a bad row ends as ``do_not_use`` / ``format_error``;
- step snapshots: a bad row is dropped; a user-day with a bad row, a falling
  cumulative value or conflicting duplicates is unusable **from the time the
  problem exists** (the later arrival of the rows involved);
- manual records: a bad version, or two versions with the same
  (``record_id``, ``updated_at``) key but different content, is unusable from
  the time the problem exists.

Problems tied to rows carry ``effective_at``; a batch at time T only sees
problems with ``effective_at`` at or before T. Rows whose arrival time cannot
be read are dropped with a static issue and affect nothing else.

Persona truth files (plan 4.7) are never read. A truth or persona-assumption
column found in an input table is reported as ``truth_column_in_input``; other
unknown columns as ``unknown_column``. The model never reads either.
"""

from __future__ import annotations

import csv
import json
import re
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import numpy as np

from .data import Assignment, Dataset, ManualVersion, SnapshotDay, User, local_naive, minutes_from_midnight

BEHAVIOR_TYPES = "walk|stairs|aerobic_steps|aerobic_other|strength|stretching|balance|breathing|app_check|measure|other"

# Column specs: name -> (type, required). Types: str, enum:<a|b>, ts, date, int, float, json, yn
SPECS: dict[str, dict[str, tuple[str, bool]]] = {
	"routine_catalog": {
		"routine_code": ("str", True),
		"domain": ("enum:exercise|diet|sleep", True),
		"behavior_type": (f"enum:{BEHAVIOR_TYPES}", True),
		"title": ("str", True),
		"question_text": ("str", True),
		"answer_type": ("enum:binary", True),
		"answer_inputs": ("str", False),
		"duration_minutes": ("int", False),
		"window_minutes": ("int", False),
		"time_slot": ("str", False),
		"step_verifiable": ("yn", True),
		"active_yn": ("yn", True),
	},
	"routine_answers": {
		"routine_activity_id": ("str", True),
		"user_id": ("str", True),
		"routine_code": ("str", True),
		"domain": ("enum:exercise|diet|sleep", True),
		"assigned_date": ("date", True),
		"delivered_at": ("ts", False),
		"window_start_at": ("ts", False),
		"window_end_at": ("ts", False),
		"answered_at": ("ts", False),
		"answer_value": ("enum:Y|N", False),
		"answer_raw": ("json", False),
	},
	"step_snapshots": {
		"user_id": ("str", True),
		"date": ("date", True),
		"captured_at": ("ts", True),
		"cumulative_steps": ("int", True),
		"source": ("enum:phone|watch", False),
		"synced_at": ("ts", False),
	},
	"manual_records": {
		"record_id": ("str", True),
		"user_id": ("str", True),
		"item": ("enum:weight|bp|glucose", True),
		"measured_at": ("ts", False),
		"entered_at": ("ts", True),
		"value_1": ("float", True),
		"value_2": ("float", False),
		"pulse": ("int", False),
		"unit": ("enum:kg|斤|mmHg|mmol/L|mg/dL", True),
		"glucose_context": ("enum:fasting|post_meal|random|unknown", False),
		"input_method": ("enum:manual|device_sync", True),
		"edited_yn": ("yn", False),
		"updated_at": ("ts", False),
		"synced_at": ("ts", False),
	},
	"users": {
		"user_id": ("str", True),
		"timezone": ("str", True),
		"enrolled_at": ("ts", False),
		"step_source": ("enum:watch|phone", False),
		"step_granularity": ("enum:snapshot|hourly", True),
	},
}

ITEM_UNITS = {"weight": {"kg", "斤"}, "bp": {"mmHg"}, "glucose": {"mmol/L", "mg/dL"}}
# columns of the persona truth files (4.7), including persona_users assumptions
TRUTH_COLUMNS = {
	"did_true", "answer_behavior", "recorded_walk_steps", "injected_error", "true_value_1", "true_value_2",
	"scenario", "app_open_type", "phone_carry_type", "walk_day_share", "p_do", "p_respond", "mean_steps",
	"manual_habit", "unit_user", "round05_user",
}
# persona_users columns whose names are normal columns in another table (routine_catalog.answer_type)
USER_TRUTH_COLUMNS = {"answer_type"}
TS_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(:\d{2}(\.\d+)?)?([+-]\d{2}:\d{2}|Z)$")


@dataclass
class Issue:
	table: str
	row: int  # 1-based data row (0 = table level)
	column: str
	code: str
	detail: str = ""
	effective_at: datetime | None = None  # None: a static problem, present in every batch


@dataclass
class FormatReport:
	issues: list[Issue] = field(default_factory=list)
	bad_users: set[str] = field(default_factory=set)
	bad_routines: set[str] = field(default_factory=set)
	bad_assignments: set[str] = field(default_factory=set)

	def add(self, table: str, row: int, column: str, code: str, detail: str = "", at: datetime | None = None) -> None:
		self.issues.append(Issue(table, row, column, code, detail, at))

	def as_of(self, t: datetime | None) -> list[Issue]:
		return [i for i in self.issues if i.effective_at is None or t is None or i.effective_at <= t]

	def counts(self, t: datetime | None = None) -> dict[str, int]:
		out: dict[str, int] = {}
		for i in self.as_of(t):
			key = f"{i.table}:{i.code}"
			out[key] = out.get(key, 0) + 1
		return out


@dataclass
class RawData:
	tables: dict[str, list[dict]]
	headers: dict[str, list[str]]
	missing: set[str]
	duplicate_columns: dict[str, list[str]] = field(default_factory=dict)


EXTRA = ("extra_cells",)  # marker key on a row with extra cells; a tuple never collides with a CSV column name


def parse_ts(text: str) -> datetime:
	"""ISO 8601 with an explicit offset (plan 4 common rules)."""
	if not TS_RE.match(text):
		raise ValueError("timestamp without offset or not ISO 8601")
	return datetime.fromisoformat(text.replace("Z", "+00:00"))


INT_LIMIT = 10**9


def int_value(text: str) -> int:
	"""Integer of a checked cell. Leading zeros are dropped first: a very long
	zero-padded number is within the limit but beyond Python's digit limit."""
	sign = -1 if text.startswith("-") else 1
	return sign * int(text.lstrip("-").lstrip("0") or "0")


def _value_issue(kind: str, text: str) -> str | None:
	try:
		if kind == "str":
			return None
		if kind.startswith("enum:"):
			return None if text in kind[5:].split("|") else "bad_enum"
		if kind == "yn":
			return None if text in ("Y", "N") else "bad_enum"
		if kind == "ts":
			parse_ts(text)
		elif kind == "date":
			if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
				return "bad_date"
			date.fromisoformat(text)
		elif kind == "int":
			if not re.fullmatch(r"-?\d+", text):
				return "bad_int"
			# compare by digit count first: very long integers cannot even be converted
			digits = text.lstrip("-").lstrip("0") or "0"
			if len(digits) > len(str(INT_LIMIT)) or int(digits) > INT_LIMIT:  # far beyond any step count or pulse; keeps float conversion exact
				return "int_out_of_range"
		elif kind == "float":
			if not np.isfinite(float(text)):
				return "bad_number"
		elif kind == "json":
			json.loads(text)
	except ValueError:
		return {"ts": "bad_timestamp", "date": "bad_date", "float": "bad_number", "json": "bad_json"}.get(kind, "bad_value")
	return None


def read_raw(folder: Path) -> RawData:
	tables: dict[str, list[dict]] = {}
	headers: dict[str, list[str]] = {}
	missing: set[str] = set()
	duplicates: dict[str, list[str]] = {}
	for table in SPECS:
		path = folder / f"{table}.csv"
		if not path.exists():
			missing.add(table)
			tables[table], headers[table] = [], list(SPECS[table])
			continue
		with path.open(encoding="utf-8-sig", newline="") as handle:
			reader = csv.reader(handle)
			header = [h.strip() for h in next(reader, [])]
			rows = []
			for cells in reader:
				if not any(c.strip() for c in cells):  # a blank line is not a row
					continue
				row = {h: (cells[i].strip() if i < len(cells) else "") for i, h in enumerate(header)}
				if len(cells) > len(header) and any(c.strip() for c in cells[len(header):]):
					row[EXTRA] = "Y"
				rows.append(row)
		headers[table] = header
		dup = sorted({h for h in header if header.count(h) > 1})
		if dup:
			duplicates[table] = dup
		tables[table] = rows
	return RawData(tables, headers, missing, duplicates)


def _row_problems(
	report: FormatReport, table: str, n: int, row: dict, at: datetime | None, cols: set[str] | None = None,
	row_level: bool = True,
) -> set[str]:
	bad: set[str] = set()
	if row_level and row.get(EXTRA):
		report.add(table, n, "row", "extra_cells", at=at)
		bad.add("row")
	for col, (kind, required) in SPECS[table].items():
		if cols is not None and col not in cols:
			continue
		text = row.get(col, "")
		if not text:
			if required:
				report.add(table, n, col, "missing_required", at=at)
				bad.add(col)
			continue
		code = _value_issue(kind, text)
		if code:
			report.add(table, n, col, code, text[:40], at=at)
			bad.add(col)
	return bad


def _ts_or_none(row: dict, col: str, bad: set[str]) -> datetime | None:
	return parse_ts(row[col]) if row.get(col) and col not in bad else None


def build_dataset(raw: RawData, folder: Path | None = None) -> Dataset:
	report = FormatReport()
	for table in sorted(raw.missing):
		report.add(table, 0, "", "missing_table")
	for table, header in raw.headers.items():
		for col in header:
			if col in SPECS[table]:
				continue
			truth = col in TRUTH_COLUMNS or (table == "users" and col in USER_TRUTH_COLUMNS)
			code = "truth_column_in_input" if truth else "unknown_column"
			report.add(table, 0, col, code)
		for col in SPECS[table]:
			if col not in header and table not in raw.missing:
				report.add(table, 0, col, "missing_column")

	# a repeated column name makes every value of that table ambiguous: the table is not used
	for table, cols in raw.duplicate_columns.items():
		for col in cols:
			report.add(table, 0, col, "duplicate_column")
		raw.tables[table] = []

	users = _build_users(raw, report)
	catalog = _build_catalog(raw, report)
	assignments = _build_assignments(raw, report, users, catalog)
	snapshots = _build_snapshots(raw, report, users)
	manual = _build_manual(raw, report, users)
	return Dataset(users, catalog, assignments, snapshots, manual, report, folder)


def _duplicates(rows: list[dict], key: str) -> set[str]:
	seen: set[str] = set()
	dups: set[str] = set()
	for r in rows:
		k = r.get(key, "")
		if k in seen:
			dups.add(k)
		seen.add(k)
	return dups


def _build_users(raw: RawData, report: FormatReport) -> dict[str, User]:
	rows = raw.tables["users"]
	dups = _duplicates(rows, "user_id")
	users: dict[str, User] = {}
	for n, r in enumerate(rows, start=1):
		uid = r.get("user_id", "")
		bad = _row_problems(report, "users", n, r, None)
		zone = None
		if "timezone" not in bad:
			try:
				zone = ZoneInfo(r["timezone"])
			except (ZoneInfoNotFoundError, ValueError):
				report.add("users", n, "timezone", "bad_timezone", r["timezone"])
				bad.add("timezone")
		if uid in dups:
			report.add("users", n, "user_id", "duplicate_key", uid)
		if bad or uid in dups or zone is None:
			report.bad_users.add(uid)
			continue
		users[uid] = User(uid, zone, _ts_or_none(r, "enrolled_at", bad), r["step_granularity"])
	for uid in report.bad_users:
		users.pop(uid, None)
	return users


def _build_catalog(raw: RawData, report: FormatReport) -> dict[str, dict]:
	rows = raw.tables["routine_catalog"]
	dups = _duplicates(rows, "routine_code")
	catalog: dict[str, dict] = {}
	for n, r in enumerate(rows, start=1):
		code = r.get("routine_code", "")
		bad = _row_problems(report, "routine_catalog", n, r, None)
		if code in dups:
			report.add("routine_catalog", n, "routine_code", "duplicate_key", code)
		if bad or code in dups:
			report.bad_routines.add(code)
			continue
		catalog[code] = r
	for code in report.bad_routines:
		catalog.pop(code, None)
	return catalog


ANSWER_COLUMNS = {"answered_at", "answer_value", "answer_raw"}


def _build_assignments(raw: RawData, report: FormatReport, users: dict[str, User], catalog: dict) -> list[Assignment]:
	"""Assignment rows.

	Problems of the assignment itself (ids, references, dates, window) are
	static. Problems of the answer fields only exist once the answer has
	arrived: they take effect at ``answered_at``. An answer whose time cannot
	be read is treated as not arrived (the row stays ``missing_answer``).
	"""
	rows = raw.tables["routine_answers"]
	dups = _duplicates(rows, "routine_activity_id")
	out: list[Assignment] = []
	for n, r in enumerate(rows, start=1):
		rid = r.get("routine_activity_id", "")
		bad = _row_problems(report, "routine_answers", n, r, None, set(SPECS["routine_answers"]) - ANSWER_COLUMNS)
		if rid in dups:
			report.add("routine_answers", n, "routine_activity_id", "duplicate_key", rid)
			bad.add("routine_activity_id")
		uid = r.get("user_id", "")
		if uid in report.bad_users:
			report.add("routine_answers", n, "user_id", "user_definition_invalid")
			bad.add("user_id")
		elif uid not in users:
			report.add("routine_answers", n, "user_id", "unknown_user")
			bad.add("user_id")
		code = r.get("routine_code", "")
		if code in report.bad_routines:
			report.add("routine_answers", n, "routine_code", "routine_definition_invalid")
			bad.add("routine_code")
		elif code not in catalog:
			report.add("routine_answers", n, "routine_code", "unknown_routine")
			bad.add("routine_code")
		elif catalog[code]["domain"] != r.get("domain"):
			report.add("routine_answers", n, "domain", "domain_mismatch")
			bad.add("domain")
		ws, we = _ts_or_none(r, "window_start_at", bad), _ts_or_none(r, "window_end_at", bad)
		if bool(r.get("window_start_at")) != bool(r.get("window_end_at")):
			report.add("routine_answers", n, "window_end_at", "half_window")
			bad.add("window_end_at")
		elif ws and we and we <= ws:
			report.add("routine_answers", n, "window_end_at", "window_end_not_after_start")
			bad.add("window_end_at")
		day = date.fromisoformat(r["assigned_date"]) if "assigned_date" not in bad else None
		user = users.get(uid)
		if user and ws and day and local_naive(ws, user.zone).date() != day:
			report.add("routine_answers", n, "window_start_at", "window_not_on_assigned_date")
			bad.add("window_start_at")

		# answer fields: effective when the answer arrives
		ans_at = None
		answer_bad = False
		if r.get("answered_at"):
			try:
				ans_at = parse_ts(r["answered_at"])
			except ValueError:
				report.add("routine_answers", n, "answered_at", "bad_timestamp", r["answered_at"][:40])
		if ans_at is not None:
			ab = _row_problems(report, "routine_answers", n, r, ans_at, ANSWER_COLUMNS - {"answered_at"}, row_level=False)
			if not r.get("answer_value"):
				report.add("routine_answers", n, "answer_value", "answer_time_mismatch", at=ans_at)
				ab.add("answer_value")
			if user and day and local_naive(ans_at, user.zone).date() < day:
				report.add("routine_answers", n, "answered_at", "answered_before_assigned_date", at=ans_at)
				ab.add("answered_at")
			answer_bad = bool(ab)
		elif r.get("answer_value"):
			report.add("routine_answers", n, "answer_value", "answer_without_time")
		if bad:
			report.bad_assignments.add(rid)
		out.append(Assignment(
			routine_activity_id=rid, user_id=uid, routine_code=code, domain=r.get("domain", ""), assigned_date=day,
			window_start=ws, window_end=we, answered_at=ans_at,
			answer_value=r.get("answer_value", "") if ans_at is not None else "", format_ok=not bad,
			answer_bad=answer_bad,
		))
	return out


def _build_snapshots(raw: RawData, report: FormatReport, users: dict[str, User]) -> dict[tuple[str, date], SnapshotDay]:
	rows = raw.tables["step_snapshots"]
	groups: dict[tuple[str, date], list[tuple[datetime, int, datetime, int]]] = {}
	day_bad: dict[tuple[str, date], datetime] = {}

	def mark(key: tuple[str, date], at: datetime) -> None:
		if key not in day_bad or at < day_bad[key]:
			day_bad[key] = at

	for n, r in enumerate(rows, start=1):
		probe: set[str] = set()
		cap = synced = None
		try:
			cap = parse_ts(r.get("captured_at", ""))
		except ValueError:
			pass
		sync_bad = False
		try:
			synced = parse_ts(r["synced_at"]) if r.get("synced_at") else None
		except ValueError:
			sync_bad = True  # written but unreadable: the arrival is unknown, not "use the capture time"
		avail = synced or cap
		if avail is None or sync_bad:
			_row_problems(report, "step_snapshots", n, r, None)
			report.add("step_snapshots", n, "synced_at", "arrival_time_unreadable")
			continue
		probe = _row_problems(report, "step_snapshots", n, r, avail)
		uid = r.get("user_id", "")
		if uid not in users:
			report.add("step_snapshots", n, "user_id", "unknown_or_invalid_user", at=avail)
			continue
		if "date" in probe:
			continue
		key = (uid, date.fromisoformat(r["date"]))
		if probe:
			mark(key, avail)
			continue
		if cap is None:  # arrival known, capture time not: the day is bad from the arrival
			mark(key, avail)
			continue
		if avail < cap:
			report.add("step_snapshots", n, "synced_at", "synced_before_captured", at=avail)
			mark(key, avail)
			continue
		zone = users[uid].zone
		if local_naive(cap, zone).date() != key[1]:
			report.add("step_snapshots", n, "date", "date_not_local_date_of_capture", at=avail)
			mark(key, avail)
			continue
		steps = int_value(r["cumulative_steps"])
		if steps < 0:
			report.add("step_snapshots", n, "cumulative_steps", "negative_steps", at=avail)
			mark(key, avail)
			continue
		groups.setdefault(key, []).append((cap, steps, avail, n))

	out: dict[tuple[str, date], SnapshotDay] = {}
	for key, items in groups.items():
		items.sort()
		# earliest time at which any falling or conflicting pair is visible together
		for i in range(len(items)):
			for j in range(i + 1, len(items)):
				(ci, vi, ai, _), (cj, vj, aj, nj) = items[i], items[j]
				if vj < vi or (cj == ci and vj != vi):
					at = max(ai, aj)
					code = "cumulative_decreases" if cj != ci else "conflicting_duplicate"
					report.add("step_snapshots", nj, "cumulative_steps", code, at=at)
					mark(key, at)
		zone = users[key[0]].zone
		out[key] = SnapshotDay(
			minutes=np.array([minutes_from_midnight(c, key[1], zone) for c, _, _, _ in items], dtype=float),
			steps=np.array([v for _, v, _, _ in items], dtype=float),
			captured=[c for c, _, _, _ in items],
			available=[a for _, _, a, _ in items],
		)
	for key, at in day_bad.items():
		if key in out:
			out[key].bad_from = at
		else:
			out[key] = SnapshotDay(np.array([]), np.array([]), [], [], at)
	return out


CONTENT_COLS = [c for c in SPECS["manual_records"] if c != "synced_at"]
TIME_COLS = {c for c, (kind, _) in SPECS["manual_records"].items() if kind == "ts"}


INT_COLS = {c for c, (kind, _) in SPECS["manual_records"].items() if kind == "int"}
FLOAT_COLS = {c for c, (kind, _) in SPECS["manual_records"].items() if kind == "float"}


def _norm(col: str, value: str) -> str:
	"""Comparable form of a cell: the same instant or number written another way is equal."""
	if not value:
		return value
	try:
		if col in TIME_COLS:
			return parse_ts(value).astimezone(timezone.utc).isoformat()
		if col in INT_COLS:
			return str(int_value(value.strip()))  # same rule as the check; -0 and 0 are the same
		if col in FLOAT_COLS:
			return repr(float(value) + 0.0)  # + 0.0 turns -0.0 into 0.0
	except ValueError:
		pass
	return value


def _content(r: dict) -> tuple:
	return tuple(_norm(c, r.get(c, "")) for c in CONTENT_COLS)


def _build_manual(raw: RawData, report: FormatReport, users: dict[str, User]) -> list[ManualVersion]:
	rows = raw.tables["manual_records"]
	versions: list[ManualVersion] = []
	by_key: dict[tuple[str, str], list[tuple[dict, ManualVersion]]] = {}
	for n, r in enumerate(rows, start=1):
		times: dict[str, datetime | None] = {}
		unreadable: set[str] = set()
		for col in ("entered_at", "updated_at", "synced_at", "measured_at"):
			try:
				times[col] = parse_ts(r[col]) if r.get(col) else None
			except ValueError:
				times[col] = None
				unreadable.add(col)
		# arrival: synced_at; without it the latest of entry / edit time. A version whose
		# arrival cannot be placed is reported and left out (it never arrived for any batch).
		if "synced_at" in unreadable:  # written but unreadable: the arrival is unknown
			_row_problems(report, "manual_records", n, r, None)
			report.add("manual_records", n, "synced_at", "arrival_time_unreadable")
			continue
		if times["synced_at"] is not None:
			avail = times["synced_at"]
		elif times["entered_at"] is not None and "updated_at" not in unreadable:
			avail = max(t for t in (times["entered_at"], times["updated_at"]) if t is not None)
		else:
			_row_problems(report, "manual_records", n, r, None)
			report.add("manual_records", n, "synced_at", "arrival_time_unreadable")
			continue
		bad = _row_problems(report, "manual_records", n, r, avail)
		key = (r.get("record_id", ""), _norm("updated_at", r.get("updated_at", "")))
		written = [t for t in (times["entered_at"], times["updated_at"]) if t is not None]
		if written and times["synced_at"] is not None and times["synced_at"] < max(written):
			report.add("manual_records", n, "synced_at", "synced_before_written", at=avail)
			bad.add("synced_at")
		if times["measured_at"] is not None and times["entered_at"] is not None and times["measured_at"] > times["entered_at"]:
			report.add("manual_records", n, "measured_at", "measured_after_entered", at=avail)
			bad.add("measured_at")
		if times["updated_at"] is not None and times["entered_at"] is not None and times["updated_at"] < times["entered_at"]:
			report.add("manual_records", n, "updated_at", "updated_before_entered", at=avail)
			bad.add("updated_at")
		item = r.get("item", "")
		if r.get("user_id") not in users:
			report.add("manual_records", n, "user_id", "unknown_or_invalid_user", at=avail)
			bad.add("user_id")
		if item in ITEM_UNITS and r.get("unit") and r["unit"] not in ITEM_UNITS[item]:
			report.add("manual_records", n, "unit", "unit_not_for_item", at=avail)
			bad.add("unit")
		if item == "bp" and not r.get("value_2"):
			report.add("manual_records", n, "value_2", "bp_without_diastolic", at=avail)
			bad.add("value_2")
		if item in ("weight", "glucose") and r.get("value_2"):
			report.add("manual_records", n, "value_2", "value_2_not_for_item", at=avail)
			bad.add("value_2")
		# a valid identical copy (only synced_at differs) is the same version: it keeps the
		# earliest valid arrival. An invalid copy stays a version of its own, so it can only
		# block the record, never make it usable earlier.
		if not bad:
			same = next(
				(v for (rr, v) in by_key.get(key, []) if v.valid and _content(rr) == _content(r)),
				None,
			)
			if same is not None:
				same.available = min(same.available, avail)
				continue
		entered = times["entered_at"] or avail
		version = ManualVersion(
			record_id=key[0], user_id=r.get("user_id", ""), item=item,
			measured_at=times["measured_at"] or entered, entered_at=entered,
			value_1=float(r["value_1"]) if "value_1" not in bad else float("nan"),
			value_2=float(r["value_2"]) if r.get("value_2") and "value_2" not in bad else None,
			unit=r.get("unit", ""), updated_at=times["updated_at"], available=avail, key=key, valid=not bad,
			order_at=avail if "updated_at" in unreadable else (times["updated_at"] or entered),
		)
		versions.append(version)
		by_key.setdefault(key, []).append((r, version))

	def mark(v: ManualVersion, at: datetime) -> None:
		v.bad_from = at if v.bad_from is None else min(v.bad_from, at)

	# same (record_id, updated_at) with different content: every row of the key is unusable (plan 4.5)
	for key, items in by_key.items():
		for i in range(len(items)):
			for j in range(i + 1, len(items)):
				(ri, vi), (rj, vj) = items[i], items[j]
				if _content(ri) != _content(rj):
					at = max(vi.available, vj.available)  # final arrival times, after merging copies
					report.add("manual_records", 0, "record_id", "conflicting_duplicate", key[0], at=at)
					for _, v in items:
						mark(v, at)
	# versions of one record must keep the same user and item
	by_record: dict[str, list[ManualVersion]] = {}
	for v in versions:
		by_record.setdefault(v.record_id, []).append(v)
	for rid, vs in by_record.items():
		for i in range(len(vs)):
			for j in range(i + 1, len(vs)):
				if (vs[i].user_id, vs[i].item) != (vs[j].user_id, vs[j].item):
					at = max(vs[i].available, vs[j].available)
					report.add("manual_records", 0, "record_id", "version_identity_changed", rid, at=at)
					for v in vs:
						mark(v, at)
	return versions


def check_dataset(folder: Path) -> FormatReport:
	"""Format check of a folder (every issue, whatever its effective time)."""
	return build_dataset(read_raw(folder), folder).report
