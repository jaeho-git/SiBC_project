"""Persona generator for routine answers, app-synced step snapshots and manual records.

Every number here is an assumption for the first build, not a measurement.
The defaults are listed in ``ScenarioConfig`` and in the sample-size report.

Time is local clock minutes from midnight (0-1440), kept at 0.1-minute precision
for every event (app opens, answers, manual entries) so that boundary comparisons
are exact. Days are integer offsets
from the user's first day. Steps are generated in 10-minute bins.

Step sync assumption (variant A): when the app is opened, it stores the
cumulative step count of the current day at that moment. Opening the app the
next day does not update the previous day. A routine answer or a manual entry
made in the app also opens the app, so it also creates a snapshot.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np

BIN = 10  # minutes per step bin
NB = 1440 // BIN  # bins per day
EDGES = np.arange(NB + 1) * BIN  # bin edges in minutes


@dataclass
class ScenarioConfig:
	name: str = "base"
	weeks: int = 12
	# share of days with a step-verifiable routine per user: "empirical" resamples
	# the per-user shares of the source file; "even" gives every user the mean share
	walk_assignment: str = "empirical"
	answer_mix: dict = field(default_factory=lambda: {"honest": 0.60, "over": 0.30, "all_y": 0.10})
	app_open_mix: dict = field(
		default_factory=lambda: {"frequent": 0.25, "normal": 0.40, "night_once": 0.20, "rare": 0.15}
	)
	carry_mix: dict = field(default_factory=lambda: {"always": 0.60, "usually": 0.30, "often_left": 0.10})
	walk_effect_scale: float = 1.0
	walk_substitution: float = 0.0  # share of routine walking that replaces walking done anyway
	manual_habit_mix: dict = field(
		default_factory=lambda: {
			"alarm_prompt": 0.25,
			"alarm_delayed": 0.15,
			"twice_daily": 0.10,
			"random_time": 0.15,
			"few_per_week": 0.10,
			"dropout": 0.10,
			"batch_entry": 0.05,
			"fabricate": 0.05,
			"copy_repeat": 0.05,
		}
	)


CARRY_P = {"always": 0.95, "usually": 0.80, "often_left": 0.50}
OVER_REPORT_P = 0.5  # over-reporters say Y on half of the days they did not walk
HONEST_FLIP_P = 0.03  # honest users misremember
RESPONSE_TIMING = (0.80, 0.15, 0.05)  # same day, next day, later


def _choice(rng: np.random.Generator, mix: dict) -> str:
	keys = list(mix)
	p = np.array([mix[k] for k in keys], dtype=float)
	return keys[rng.choice(len(keys), p=p / p.sum())]


def _hour_shape() -> np.ndarray:
	shape = np.array(
		[0.02, 0.01, 0.01, 0.01, 0.02, 0.10, 0.45, 0.90, 1.00, 0.75, 0.65, 0.75,
		 1.00, 0.85, 0.65, 0.65, 0.75, 0.95, 1.00, 0.90, 0.65, 0.40, 0.20, 0.07]
	)
	return shape / shape.sum()


@dataclass
class WalkTemplate:
	routine_id: str
	title: str
	behavior_type: str
	duration_minutes: int | None
	window_minutes: int | None
	start_hours: list[float]
	weight: float


@dataclass
class RoutinePlan:
	"""Full routine assignment for the persona dataset (not used by the sample-size run).

	``templates`` maps a group (``exercise:other``, ``diet:other``, ``sleep:other``)
	to (templates, weights); ``day_counts`` maps the group to (counts, probabilities)
	of routines per user-day taken from the routine file.
	"""

	templates: dict
	day_counts: dict
	rng: np.random.Generator


@dataclass
class UserSim:
	user_id: str
	traits: dict
	walk: list[dict]
	other_exercise_answers: list[tuple[int, float]]  # (target day, absolute entry minute)
	snap_times: list[np.ndarray]
	snap_values: list[np.ndarray]
	grid: np.ndarray  # observed cumulative steps at bin edges, NaN where unknown
	last_snap: np.ndarray  # last snapshot minute per day (-1 if none)
	manual: list[dict]
	true_bins: np.ndarray | None = None
	other_rows: list[dict] = field(default_factory=list)


def _parse_walk_minutes(template: WalkTemplate, rng: np.random.Generator) -> tuple[int, bool]:
	"""Return (walk minutes, is_daily_step_target)."""
	if "10,000" in template.title or "만보" in template.title or "10000" in template.title:
		return 0, True
	if template.duration_minutes:
		return int(template.duration_minutes), False
	for token in ("30", "20", "10", "5"):
		if token + "분" in template.title:
			return int(token), False
	return int(rng.choice([10, 20, 30])), False


def simulate_user(
	index: int,
	rng: np.random.Generator,
	cfg: ScenarioConfig,
	templates: list[WalkTemplate],
	walk_shares: np.ndarray,
	other_ex_rate: float,
	keep_true_bins: bool = False,
	plan: RoutinePlan | None = None,
) -> UserSim:
	days = cfg.weeks * 7
	answer_type = _choice(rng, cfg.answer_mix)
	app_type = _choice(rng, cfg.app_open_mix)
	carry_type = _choice(rng, cfg.carry_mix)
	carry_p = CARRY_P[carry_type]
	walk_share = float(rng.choice(walk_shares)) if cfg.walk_assignment == "empirical" else float(walk_shares.mean())
	p_do = float(rng.uniform(0.30, 0.90))
	p_resp = float(np.clip(rng.beta(7, 3), 0.05, 1.0))
	mean_steps = float(np.clip(rng.normal(7000, 2000), 2500, 15000))
	weekend_mult = float(rng.uniform(0.80, 1.15))
	user_shape = _hour_shape() * rng.lognormal(0, 0.35, 24)
	user_shape /= user_shape.sum()

	# --- baseline recorded steps in 10-minute bins
	dow = np.arange(days) % 7
	day_total = mean_steps * rng.lognormal(-0.045, 0.30, days) * np.where(dow >= 5, weekend_mult, 1.0)
	hour_w = user_shape[None, :] * rng.lognormal(0, 0.55, (days, 24))
	hour_w /= hour_w.sum(axis=1, keepdims=True)
	hour_steps = hour_w * day_total[:, None]
	# carrying the phone, decided in 2-hour blocks
	carry_block = rng.random((days, 12)) < carry_p
	hour_steps *= np.repeat(carry_block, 2, axis=1)
	split = rng.dirichlet(np.full(6, 2.0), size=(days, 24))
	bins = (hour_steps[:, :, None] * split).reshape(days, NB)

	# --- routine assignments and answers
	weights = np.array([t.weight for t in templates], dtype=float)
	weights /= weights.sum()
	walk_rows: list[dict] = []
	answer_events: list[tuple[int, float]] = []  # (day, minute) that open the app
	other_days: list[tuple[int, float]] = []
	other_rows: list[dict] = []
	for d in range(days):
		if plan is not None:
			_plan_day(plan, d, days, answer_type, p_do, p_resp, other_rows, other_days, answer_events)
		# non-step exercise routines: only counted (they are context_only)
		k_other = rng.poisson(other_ex_rate) if plan is None else 0
		for _ in range(k_other):
			if rng.random() < p_resp:
				u = rng.random()
				lag = 0 if u < RESPONSE_TIMING[0] else (1 if u < RESPONSE_TIMING[0] + RESPONSE_TIMING[1] else int(rng.integers(2, 4)))
				t = round(float(rng.uniform(18 * 60, 23.5 * 60) if lag == 0 else rng.uniform(7 * 60, 23 * 60)), 1)
				other_days.append((d, (d + lag) * 1440 + t))
				if d + lag < days:
					answer_events.append((d + lag, t))  # answering opens the app
		if rng.random() >= walk_share:
			continue
		tpl = templates[rng.choice(len(templates), p=weights)]
		minutes, daily_target = _parse_walk_minutes(tpl, rng)
		if tpl.window_minutes and tpl.start_hours and not daily_target:
			ws = float(rng.choice(tpl.start_hours)) * 60
			we = ws + float(tpl.window_minutes)
			window = (ws, min(we, 1439.0))
		else:
			window = None
		did = rng.random() < p_do
		walk_start = None
		recorded_walk = 0.0
		if did:
			walk_carried = rng.random() < carry_p
			if daily_target:
				extra = max(0.0, 10000 - day_total[d]) * rng.uniform(0.8, 1.1)
				extra = max(extra, 1500.0)
				segs = [(float(rng.uniform(7 * 60, 20 * 60)), extra / 2), (float(rng.uniform(7 * 60, 20 * 60)), extra / 2)]
				dur_each = 30.0
			else:
				cadence = rng.uniform(85, 115)
				if window is not None and rng.random() < 0.85:
					start = window[0] + rng.uniform(-10, 10)
				elif window is not None:
					start = float(rng.uniform(7 * 60, 21 * 60))  # did it at another time
				else:
					start = float(rng.uniform(7 * 60, 21 * 60))
				segs = [(start, minutes * cadence)]
				dur_each = float(minutes)
			walk_start = segs[0][0]
			for s0, amount in segs:
				amount *= cfg.walk_effect_scale
				s0 = float(np.clip(s0, 0, 1440 - dur_each - 1))
				b0, b1 = int(s0 // BIN), int(math.ceil((s0 + dur_each) / BIN))
				add = np.zeros(NB)
				add[b0:b1] = amount / max(1, b1 - b0)
				if walk_carried:
					bins[d] += add
					recorded_walk += amount
					if cfg.walk_substitution > 0:
						# part of the walk replaces walking the user would have done anyway
						rest = bins[d].copy()
						rest[b0:b1] = 0
						total_rest = rest.sum()
						if total_rest > 0:
							bins[d] -= rest / total_rest * min(total_rest * 0.5, amount * cfg.walk_substitution)
		answered = rng.random() < p_resp
		answer = None
		ans_day = None
		ans_time = None
		if answered:
			if answer_type == "honest":
				answer = did if rng.random() >= HONEST_FLIP_P else not did
			elif answer_type == "over":
				answer = True if did else (rng.random() < OVER_REPORT_P)
			else:
				answer = True
			u = rng.random()
			lag = 0 if u < RESPONSE_TIMING[0] else (1 if u < RESPONSE_TIMING[0] + RESPONSE_TIMING[1] else int(rng.integers(2, 4)))
			ans_day = d + lag
			if lag == 0:
				if window is not None:
					if rng.random() < 0.10:
						ans_time = float(rng.uniform(max(0.0, window[0] - 60), window[0]))  # answered before doing
					else:
						ans_time = float(min(window[1] + rng.exponential(90), 23.9 * 60))
				else:
					ans_time = float(rng.uniform(18 * 60, 23.9 * 60))
				ans_time = round(ans_time, 1)
				answer_events.append((d, ans_time))
			else:
				ans_time = round(float(rng.uniform(7 * 60, 23 * 60)), 1)
				if ans_day < days:
					answer_events.append((ans_day, ans_time))
		walk_rows.append({
			"day": d,
			"routine_id": tpl.routine_id,
			"title": tpl.title,
			"behavior_type": tpl.behavior_type,
			"window": window,
			"daily_target": daily_target,
			"did": bool(did),
			"walk_start": walk_start,
			"recorded_walk_steps": recorded_walk,
			"answered": answered,
			"answer": answer,
			"answer_lag": None if ans_day is None else ans_day - d,
			"answer_time": ans_time,
		})

	# --- manual records (they also open the app)
	manual = simulate_manual_records(rng, cfg, days)
	for rec in manual:
		answer_events.append((rec["entered_day"], rec["entered_min"]))

	# --- app opens and snapshots
	opens: list[list[float]] = [[] for _ in range(days)]
	for d in range(days):
		if app_type == "frequent":
			k = 1 + rng.poisson(5)
			opens[d].extend(rng.uniform(7 * 60, 23.5 * 60, k).tolist())
		elif app_type == "normal":
			k = rng.poisson(2.2)
			opens[d].extend(rng.uniform(7 * 60, 23 * 60, k).tolist())
		elif app_type == "night_once":
			if rng.random() < 0.9:
				opens[d].append(float(rng.uniform(20 * 60, 23.5 * 60)))
		else:
			if rng.random() < 0.35:
				opens[d].append(float(rng.uniform(8 * 60, 23 * 60)))
	for d, t in answer_events:
		if 0 <= d < days:
			opens[d].append(float(t))

	cum = np.concatenate([np.zeros((days, 1)), np.cumsum(bins, axis=1)], axis=1)
	snap_times: list[np.ndarray] = []
	snap_values: list[np.ndarray] = []
	grid = np.full((days, NB + 1), np.nan)
	last_snap = np.full(days, -1.0)
	for d in range(days):
		t = np.unique(np.round(np.array(opens[d], dtype=float), 1))
		t = t[(t > 0) & (t < 1440)]
		v = np.interp(t, EDGES, cum[d])
		v = np.round(v)
		snap_times.append(t)
		snap_values.append(v)
		if len(t):
			last_snap[d] = t[-1]
			xs = np.concatenate([[0.0], t])
			ys = np.concatenate([[0.0], v])
			valid = EDGES <= t[-1]
			grid[d, valid] = np.interp(EDGES[valid], xs, ys)
		else:
			grid[d, 0] = 0.0

	traits = {
		"answer_type": answer_type,
		"app_type": app_type,
		"carry_type": carry_type,
		"walk_share": walk_share,
		"p_do": p_do,
		"p_resp": p_resp,
		"mean_steps": mean_steps,
		"manual_habit": manual[0]["habit"] if manual else None,
	}
	return UserSim(
		user_id=f"VU{index:05d}",
		traits=traits,
		walk=walk_rows,
		other_exercise_answers=other_days,
		snap_times=snap_times,
		snap_values=snap_values,
		grid=grid,
		last_snap=last_snap,
		manual=manual,
		true_bins=bins if keep_true_bins else None,
		other_rows=other_rows,
	)


def _answer_for(answer_type: str, did: bool, rng: np.random.Generator) -> bool:
	if answer_type == "honest":
		return did if rng.random() >= HONEST_FLIP_P else not did
	if answer_type == "over":
		return True if did else bool(rng.random() < OVER_REPORT_P)
	return True


def _plan_day(plan: RoutinePlan, d: int, days: int, answer_type: str, p_do: float, p_resp: float,
              rows: list[dict], other_days: list, answer_events: list) -> None:
	"""Assign and answer the non-walk routines of one day.

	Uses the plan's own generator. In plan mode the Poisson draw for other
	exercise routines is skipped, so the walk stream differs from the
	sample-size run unless ``other_ex_rate`` is 0."""
	rng = plan.rng
	for group, (counts, probs) in plan.day_counts.items():
		k = int(rng.choice(counts, p=probs))
		templates, weights = plan.templates[group]
		for _ in range(k):
			tpl = templates[int(rng.choice(len(templates), p=weights))]
			window = None
			if tpl.window_minutes and tpl.start_hours:
				ws = float(rng.choice(tpl.start_hours)) * 60
				ws = round(ws, 1)
				window = (ws, ws + float(tpl.window_minutes))  # may run past midnight (sleep)
			did = bool(rng.random() < p_do)
			answered = bool(rng.random() < p_resp)
			answer = lag = ans_time = None
			if answered:
				answer = _answer_for(answer_type, did, rng)
				u = rng.random()
				lag = 0 if u < RESPONSE_TIMING[0] else (1 if u < RESPONSE_TIMING[0] + RESPONSE_TIMING[1] else int(rng.integers(2, 4)))
				if lag == 0 and window is not None:
					ans_abs = window[1] + rng.exponential(90)  # minutes from the assigned day's 00:00
				elif lag == 0:
					ans_abs = float(rng.uniform(18 * 60, 23.9 * 60))
				else:
					ans_abs = lag * 1440 + float(rng.uniform(7 * 60, 23 * 60))
					if window is not None:
						ans_abs = max(ans_abs, window[1] + 1.0)
				ans_abs = round(ans_abs, 1)
				lag = int(ans_abs // 1440)
				ans_time = round(ans_abs - lag * 1440, 1)
				if d + lag < days:
					answer_events.append((d + lag, ans_time))
				if group == "exercise:other":
					other_days.append((d, (d + lag) * 1440 + ans_time))
			rows.append({
				"day": d, "routine_id": tpl.routine_id, "title": tpl.title, "behavior_type": tpl.behavior_type,
				"window": window, "daily_target": False, "did": did, "answered": answered, "answer": answer,
				"answer_lag": lag, "answer_time": ans_time,
			})


# ----------------------------------------------------------------------------
# Manual records (weight, blood pressure, glucose)
# ----------------------------------------------------------------------------

ITEM_SHARE = {"weight": 1.00, "bp": 0.70, "glucose": 0.50}
RECORD_ERROR_P = {"digit_typo": 0.02, "decimal_shift": 0.01, "unit_slip": 0.01}
SWAP_BP_P = 0.01
UNIT_USER_P = 0.03
ROUND05_USER_P = 0.15


def _true_value(item: str, base: dict, rng: np.random.Generator, day: int, minute: float) -> tuple[float, float | None]:
	if item == "weight":
		evening = 0.4 if minute >= 17 * 60 else 0.0
		return base["w"] + base["w_trend"][day] + evening + rng.normal(0, 0.35), None
	if item == "bp":
		evening = -3.0 if minute >= 17 * 60 else 0.0
		return base["sbp"] + evening + rng.normal(0, 8), base["dbp"] + evening * 0.6 + rng.normal(0, 6)
	return max(3.0, base["glu"] + rng.normal(0, 0.5 * base["glu"] / 6.0)), None


def _round(item: str, v1: float, v2: float | None, round05: bool) -> tuple[float, float | None]:
	if item == "weight":
		return round(v1, 1), None
	if item == "bp":
		if round05:
			return float(5 * round(v1 / 5)), float(5 * round(v2 / 5))
		return float(round(v1)), float(round(v2))
	return round(v1, 1), None


def _digit_typo(x: float, rng: np.random.Generator) -> float:
	s = f"{x:.1f}" if x != int(x) else str(int(x))
	digits = [i for i, c in enumerate(s) if c.isdigit()]
	if len(digits) >= 2 and rng.random() < 0.5:
		i = int(rng.integers(0, len(digits) - 1))
		a, b = digits[i], digits[i + 1]
		chars = list(s)
		chars[a], chars[b] = chars[b], chars[a]
		out = "".join(chars)
	else:
		i = digits[int(rng.integers(0, len(digits)))]
		chars = list(s)
		chars[i] = str((int(chars[i]) + int(rng.integers(1, 9))) % 10)
		out = "".join(chars)
	try:
		val = float(out)
	except ValueError:
		val = x
	return val if val != x else x + (1.0 if x == int(x) else 0.1) * 10


def simulate_manual_records(rng: np.random.Generator, cfg: ScenarioConfig, days: int) -> list[dict]:
	habit = _choice(rng, cfg.manual_habit_mix)
	items = [k for k, p in ITEM_SHARE.items() if rng.random() < p]
	unit_user = rng.random() < UNIT_USER_P
	round05 = rng.random() < ROUND05_USER_P
	alarm = float(rng.uniform(6.5 * 60, 8.5 * 60))
	base = {
		"w": float(np.clip(rng.normal(68, 12), 42, 130)),
		"w_trend": np.cumsum(rng.normal(0, 0.05, days)),
		"sbp": float(np.clip(rng.normal(130, 15), 95, 180)),
		"glu": float(np.clip(rng.normal(6.0, 1.2), 4.2, 12.0)),
	}
	base["dbp"] = float(np.clip(base["sbp"] * 0.6 + rng.normal(2, 6), 55, 110))
	dropout_day = int(rng.integers(7, 29)) if habit == "dropout" else days
	week_days = set(rng.choice(7, size=int(rng.integers(2, 4)), replace=False).tolist())
	records: list[dict] = []
	last_entered: dict[str, tuple[float, float | None]] = {}
	pending_batch: list[dict] = []
	next_batch_day = int(rng.integers(2, 6))
	for d in range(days):
		if d >= dropout_day:
			break
		for item in items:
			times: list[float] = []
			if habit in ("alarm_prompt", "dropout", "alarm_delayed", "batch_entry", "copy_repeat"):
				if rng.random() < 0.85:
					times.append(alarm + rng.exponential(15))
			elif habit == "twice_daily":
				if rng.random() < 0.80:
					times.append(alarm + rng.exponential(15))
					if item != "glucose":
						times.append(float(rng.uniform(19 * 60, 22.5 * 60)))
			elif habit == "random_time":
				if rng.random() < 0.60:
					times.append(float(rng.uniform(7 * 60, 22 * 60)))
			elif habit == "few_per_week":
				if d % 7 in week_days:
					times.append(alarm + rng.exponential(30))
			elif habit == "fabricate":
				if rng.random() < 0.50:
					times.append(float(rng.uniform(8 * 60, 22 * 60)))
			for t in times:
				t = float(min(t, 23.5 * 60))
				true1, true2 = _true_value(item, base, rng, d, t)
				t1r, t2r = _round(item, true1, true2, False)
				error = "none"
				if habit == "fabricate":
					if item == "weight":
						v1, v2 = round(base["w"] + rng.normal(0, 0.15), 1), None
					elif item == "bp":
						v1, v2 = float(round(base["sbp"] + rng.normal(0, 2))), float(round(base["dbp"] + rng.normal(0, 2)))
					else:
						v1, v2 = round(base["glu"] + rng.normal(0, 0.15), 1), None
					error = "fabricated"
				elif habit == "copy_repeat" and item in last_entered and rng.random() < 0.5:
					v1, v2 = last_entered[item]
					error = "copied" if (v1, v2) != (t1r, t2r) else "none"
				else:
					v1, v2 = _round(item, true1, true2, round05 and item == "bp")
					if unit_user and item in ("weight", "glucose"):
						v1 = round(v1 * 2, 1) if item == "weight" else float(round(v1 * 18))
						error = "unit_user"
					else:
						u = rng.random()
						if u < RECORD_ERROR_P["digit_typo"]:
							v1 = _digit_typo(v1, rng)
							error = "digit_typo"
						elif u < RECORD_ERROR_P["digit_typo"] + RECORD_ERROR_P["decimal_shift"]:
							v1 = round(v1 * 10, 1) if rng.random() < 0.5 else round(v1 / 10, 2)
							error = "decimal_shift"
						elif u < sum(RECORD_ERROR_P.values()) and item in ("weight", "glucose"):
							v1 = round(v1 * 2, 1) if item == "weight" else float(round(v1 * 18))
							error = "unit_slip"
						elif item == "bp" and rng.random() < SWAP_BP_P:
							v1, v2 = v2, v1
							error = "swap_bp"
				rec = {
					"habit": habit,
					"item": item,
					"measured_day": d,
					"measured_min": t,
					"value_1": v1,
					"value_2": v2,
					"true_1": t1r,
					"true_2": t2r,
					"error": error,
					"round05_user": round05,
				}
				last_entered[item] = (v1, v2)
				if habit == "batch_entry":
					pending_batch.append(rec)
				else:
					delay = rng.uniform(6, 360) if habit == "alarm_delayed" else rng.uniform(0.5, 4)
					entered = t + delay
					rec["entered_day"] = d + int(entered // 1440)
					rec["entered_min"] = round(float(entered % 1440), 1)
					records.append(rec)
		if habit == "batch_entry" and (d >= next_batch_day or d == days - 1) and pending_batch:
			when = float(rng.uniform(19 * 60, 23 * 60))
			for j, rec in enumerate(pending_batch):
				rec["entered_day"] = d
				rec["entered_min"] = round(when + j * 0.4, 1)
				records.append(rec)
			pending_batch = []
			next_batch_day = d + int(rng.integers(3, 6))
	for i, rec in enumerate(records):
		rec["record_id"] = f"R{i:05d}"
	return records
