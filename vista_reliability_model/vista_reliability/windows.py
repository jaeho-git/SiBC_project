"""Time window and snapshot bracket (plan 5.2 steps 4-5).

All times are minutes from the target day's local midnight. Only snapshots of
the target day that were available at judgment time are passed in.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

TIGHT_EXTRA_MIN = 60.0  # bracket at most window + 60 min counts as the window itself
EPS = 1e-6


@dataclass
class Bracket:
	status: str  # observed / no_snapshot_after_window / no_snapshot
	t1: float = 0.0
	v1: float = 0.0
	t2: float = 0.0
	v2: float = 0.0
	tight: bool = False
	fixed_window: bool = False  # a fixed window was used (absolute score allowed when tight)
	window_factor: float = 1.0  # 1.0 / 0.95 answer inside window / 0.85 window replaced by whole day
	pre_factor: float = 1.0  # 1.0 bracket ends at or before the answer / 0.65 ends after a same-day answer

	@property
	def today(self) -> float:
		return self.v2 - self.v1

	@property
	def minutes(self) -> float:
		return self.t2 - self.t1


def _no_window(times: np.ndarray, values: np.ndarray, same_day: bool, ans: float | None, factor: float) -> Bracket:
	if not len(times):
		return Bracket("no_snapshot", window_factor=factor)
	if same_day:
		upto = times <= ans + EPS
		if not upto.any():
			return Bracket("no_snapshot", window_factor=factor)
		i = int(np.flatnonzero(upto)[-1])
	else:
		i = len(times) - 1
	return Bracket("observed", 0.0, 0.0, float(times[i]), float(values[i]), False, False, factor, 1.0)


def bracket(
	times: np.ndarray,
	values: np.ndarray,
	window: tuple[float, float] | None,
	same_day: bool,
	ans: float | None,
) -> Bracket:
	"""Comparison bracket for one assignment.

	``same_day``: the answer was entered on the target date; ``ans`` is its
	minute. A later answer uses the whole target day (``ans`` ignored).
	"""
	if window is None:
		return _no_window(times, values, same_day, ans, 1.0)
	ws, we = window
	factor = 1.0
	if same_day and ans is not None:
		if ans < ws - EPS:
			# answered before the window: SiBC replaces the window by the whole day (0.85)
			return _no_window(times, values, same_day, ans, 0.85)
		if ans < we - EPS:
			we, factor = ans, 0.95  # answered inside the window: look up to the answer
	before = times <= ws + EPS
	if before.any():
		i = int(np.flatnonzero(before)[-1])
		t1, v1 = float(times[i]), float(values[i])
	else:
		t1, v1 = 0.0, 0.0
	after = times >= we - EPS
	if not after.any():
		return Bracket("no_snapshot_after_window", window_factor=factor, fixed_window=True)
	j = int(np.flatnonzero(after)[0])
	t2, v2 = float(times[j]), float(values[j])
	tight = (t2 - t1) <= (we - ws) + TIGHT_EXTRA_MIN + EPS
	pre = 1.0 if (not same_day or ans is None or t2 <= ans + EPS) else 0.65
	return Bracket("observed", t1, v1, t2, v2, bool(tight), True, factor, pre)
