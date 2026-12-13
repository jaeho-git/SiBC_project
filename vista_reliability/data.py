"""Typed records, local-time helpers and the dataset loader (plan section 4).

Local times are handled as wall-clock time: minutes from the target day's
local midnight are computed on naive local times and turned back the same
way, so a daylight-saving change cannot shift a printed time.

Every time-dependent row keeps its arrival time (``available``). Format
problems that depend on rows keep the time from which they exist
(``bad_from``). A batch at time T only sees rows that arrived by T and only
the problems that existed by T, so rows arriving later can never change an
earlier judgment.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np


@dataclass
class User:
	user_id: str
	zone: ZoneInfo
	enrolled_at: datetime | None
	step_granularity: str


@dataclass
class Assignment:
	routine_activity_id: str
	user_id: str
	routine_code: str
	domain: str
	assigned_date: date | None  # None: unreadable, the row cannot be placed in time
	window_start: datetime | None
	window_end: datetime | None
	answered_at: datetime | None
	answer_value: str  # "Y" / "N" / ""
	format_ok: bool  # static checks of the row and of the user / routine it refers to
	answer_bad: bool = False  # the answer fields fail a check (effective from answered_at)


@dataclass
class SnapshotDay:
	"""Snapshots of one user-day, sorted by capture time."""

	minutes: np.ndarray  # wall-clock minutes from local midnight
	steps: np.ndarray
	captured: list[datetime]
	available: list[datetime]  # synced_at, or captured_at when blank
	bad_from: datetime | None = None  # the day is unusable in batches at or after this time

	def usable(self, as_of: datetime) -> bool:
		return self.bad_from is None or self.bad_from > as_of


@dataclass
class ManualVersion:
	record_id: str
	user_id: str
	item: str
	measured_at: datetime
	entered_at: datetime
	value_1: float
	value_2: float | None
	unit: str
	updated_at: datetime | None
	available: datetime
	key: tuple[str, str] = ("", "")  # (record_id, raw updated_at text): the version key of plan 4.5
	valid: bool = True  # False: the row failed a check; it still counts as the latest version
	bad_from: datetime | None = None  # conflict / identity problem: unusable from this time
	order_at: datetime | None = None  # version order: updated_at, else entered_at (arrival when unreadable)


@dataclass
class Dataset:
	users: dict[str, User]
	catalog: dict[str, dict]
	assignments: list[Assignment]
	snapshots: dict[tuple[str, date], SnapshotDay]
	manual: list[ManualVersion]
	report: "object"  # contracts.FormatReport
	source_folder: Path | None = None
	notes: dict = field(default_factory=dict)


def local_naive(ts: datetime, zone: ZoneInfo) -> datetime:
	return ts.astimezone(zone).replace(tzinfo=None)


def minutes_from_midnight(ts: datetime, day: date, zone: ZoneInfo) -> float:
	"""Wall-clock minutes from the local midnight of ``day``."""
	return (local_naive(ts, zone) - datetime.combine(day, time(0))).total_seconds() / 60.0


def local_time_at(day: date, minutes: float, zone: ZoneInfo) -> datetime:
	"""Inverse of ``minutes_from_midnight`` (wall clock)."""
	return (datetime.combine(day, time(0)) + timedelta(minutes=minutes)).replace(tzinfo=zone)


def offset_changes(day: date, zone: ZoneInfo) -> bool:
	"""True when the zone's UTC offset changes during the local day (DST)."""
	start = datetime.combine(day, time(0), tzinfo=zone)
	end = datetime.combine(day + timedelta(days=1), time(0), tzinfo=zone)
	return start.utcoffset() != end.utcoffset() or start.utcoffset() != datetime.combine(day, time(12), tzinfo=zone).utcoffset()


def batch_time_on(day: date, zone: ZoneInfo, cutoff_hour: int = 6) -> datetime:
	return datetime.combine(day, time(cutoff_hour), tzinfo=zone)


def next_batch(t: datetime, zone: ZoneInfo, cutoff_hour: int = 6) -> datetime:
	"""First daily batch (local ``cutoff_hour``) at or after ``t``."""
	b = batch_time_on(t.astimezone(zone).date(), zone, cutoff_hour)
	return b if b >= t else batch_time_on(t.astimezone(zone).date() + timedelta(days=1), zone, cutoff_hour)


def first_judgment(day: date, zone: ZoneInfo, cutoff_hour: int = 6) -> datetime:
	"""First batch after the target day's cut-off (next day, local 06:00)."""
	return batch_time_on(day + timedelta(days=1), zone, cutoff_hour)


def load_dataset(folder: Path) -> Dataset:
	from .contracts import build_dataset, read_raw

	return build_dataset(read_raw(folder), folder)
