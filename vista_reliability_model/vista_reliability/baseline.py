"""Own-history baseline over earlier valid days (plan 6.2).

Only days before the target date D and on or after the enrolment date are
used, and only snapshots available at judgment time and captured at or after
enrolment. A day is valid for a bracket [t1, t2] when its last snapshot is at
or after t2. Its value is read by straight lines between snapshots, starting
from 0 steps at midnight.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime

import numpy as np

from .data import SnapshotDay, offset_changes

TIERS = (
	("good_14d", 1.00),
	("moderate_7d", 0.88),
	("user_history_distribution", 0.82),
	("weak_user_history", 0.62),
	("unavailable", 0.30),
)


@dataclass
class Baseline:
	days: list[date]
	values: np.ndarray
	tier: str
	factor: float
	max_available: datetime | None = None  # latest arrival time among snapshots used (safety audit)

	@property
	def median(self) -> float:
		return float(np.median(self.values)) if len(self.values) else float("nan")


def tier_for(days: list[date], target: date) -> tuple[str, float]:
	gaps = [(target - d).days for d in days]
	n14 = sum(1 for g in gaps if 1 <= g <= 14)
	n7 = sum(1 for g in gaps if 1 <= g <= 7)
	n_all = sum(1 for g in gaps if g >= 1)
	if n14 >= 10:
		return TIERS[0]
	if n7 >= 5:
		return TIERS[1]
	if n_all >= 5:
		return TIERS[2]
	if n_all >= 2:
		return TIERS[3]
	return TIERS[4]


def day_view(day: SnapshotDay, as_of: datetime, enrolled_at: datetime | None) -> tuple[np.ndarray, np.ndarray, datetime | None]:
	"""Snapshots of a day that were available at ``as_of`` (and after enrolment).

	A day with a format problem that existed at ``as_of`` gives nothing.
	"""
	if not day.usable(as_of):
		return np.array([]), np.array([]), None
	keep = [
		i for i, (a, c) in enumerate(zip(day.available, day.captured))
		if a <= as_of and (enrolled_at is None or c >= enrolled_at)
	]
	latest = max((day.available[i] for i in keep), default=None)
	return day.minutes[keep], day.steps[keep], latest


def build_baseline(
	user_days: dict[date, SnapshotDay],
	target: date,
	t1: float,
	t2: float,
	as_of: datetime,
	enrolled_at: datetime | None,
	enrolled_date: date | None,
	zone=None,
) -> Baseline:
	"""Earlier valid days for the bracket [t1, t2].

	The enrolment day counts only when enrolment was at local midnight:
	otherwise its cumulative values include steps from before enrolment.
	Days with a DST change are left out (wall-clock minutes are ambiguous).
	"""
	from datetime import time as _time

	enrol_midnight = enrolled_at is not None and zone is not None and enrolled_at.astimezone(zone).time() == _time(0)
	days: list[date] = []
	values: list[float] = []
	latest: datetime | None = None
	for d in sorted(user_days):
		if d >= target or (enrolled_date is not None and d < enrolled_date):
			continue
		if enrolled_date is not None and d == enrolled_date and not enrol_midnight:
			continue
		if zone is not None and offset_changes(d, zone):
			continue
		times, steps, avail = day_view(user_days[d], as_of, enrolled_at)
		if not len(times) or times[-1] < t2 - 1e-6:
			continue
		latest = avail if latest is None or avail > latest else latest
		xs = np.r_[0.0, times]
		ys = np.r_[0.0, steps]
		v = float(np.interp(t2, xs, ys) - np.interp(t1, xs, ys))
		if np.isfinite(v):
			days.append(d)
			values.append(v)
	tier, factor = tier_for(days, target)
	return Baseline(days, np.array(values, dtype=float), tier, factor, latest)
