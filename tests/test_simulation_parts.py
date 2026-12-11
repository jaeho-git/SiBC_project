import numpy as np

from vista_reliability.input_quality import check_user_records
from vista_reliability.persona import EDGES, NB, UserSim
from vista_reliability.routines import classify_behavior
from vista_reliability.scoring import baseline_tier, score_user


def test_classify_walk_and_non_step_types():
	assert classify_behavior("20분 빠른 걷기") == "walk"
	assert classify_behavior("체중 부하 걷기") == "walk"
	assert classify_behavior("하루 10,000보 걷기") == "walk"
	assert classify_behavior("체중 스쿼트") == "strength"
	assert classify_behavior("복식호흡") == "breathing"
	assert classify_behavior("한 발로 서기") == "balance"
	assert classify_behavior("중강도 유산소 운동") == "aerobic_other"
	assert classify_behavior("제자리 걷기") == "aerobic_steps"


def test_classify_other_domains_keep_only_step_or_measure():
	assert classify_behavior("균형 잡힌 식단 구성", domain="diet") == "other"
	assert classify_behavior("오메가-3 보충제 먹기", "오메가-3 보충제 1캡슐 섭취", domain="diet") == "other"
	assert classify_behavior("일정한 시각에 일어나기", domain="sleep") == "other"
	assert classify_behavior("[UI] 숫자 직접 입력") == "test_row"


def test_baseline_tier_uses_days_before_target_only():
	assert baseline_tier(np.arange(4, 14), 14)[0] == "good_14d"
	assert baseline_tier(np.array([10, 11, 12, 13, 9]), 14)[0] == "moderate_7d"
	assert baseline_tier(np.array([1]), 14)[0] == "unavailable"


def _user_with(days: int, snaps: dict[int, list[tuple[float, float]]], walk: list[dict]) -> UserSim:
	times, values = [], []
	grid = np.full((days, NB + 1), np.nan)
	last = np.full(days, -1.0)
	for d in range(days):
		pts = snaps.get(d, [])
		t = np.array([p[0] for p in pts], dtype=float)
		v = np.array([p[1] for p in pts], dtype=float)
		times.append(t)
		values.append(v)
		if len(t):
			last[d] = t[-1]
			valid = EDGES <= t[-1]
			grid[d, valid] = np.interp(EDGES[valid], np.r_[0.0, t], np.r_[0.0, v])
		else:
			grid[d, 0] = 0.0
	return UserSim("VU1", {}, walk, [], times, values, grid, last, [])


def test_score_uses_only_earlier_days_and_bracket():
	days = 12
	# every day: 2,000 steps by 12:00 and 6,000 by 20:00; target day 11 has a big evening walk
	snaps = {d: [(720.0, 2000.0), (1200.0, 6000.0)] for d in range(days)}
	snaps[11] = [(720.0, 2000.0), (1200.0, 9500.0)]
	walk = [{
		"day": 11, "routine_id": "VR1", "title": "30분 걷기", "behavior_type": "walk", "window": (1080.0, 1110.0),
		"daily_target": False, "did": True, "walk_start": 1080.0, "recorded_walk_steps": 3000.0,
		"answered": True, "answer": True, "answer_lag": 0, "answer_time": 1200.0,
	}]
	res = score_user(_user_with(days, snaps, walk))[0]
	assert res["scored"]
	assert res["t1"] == 720.0 and res["t2"] == 1200.0
	assert res["n_base"] == 11  # days 0-10 only
	assert res["today"] == 7500.0
	assert res["change_index"] == 1.0
	assert res["label"] == "use_with_caution"


def test_no_snapshot_after_window_gives_no_evidence():
	days = 3
	snaps = {d: [(600.0, 1000.0)] for d in range(days)}
	walk = [{
		"day": 2, "routine_id": "VR1", "title": "10분 걷기", "behavior_type": "walk", "window": (1080.0, 1090.0),
		"daily_target": False, "did": True, "walk_start": 1080.0, "recorded_walk_steps": 1000.0,
		"answered": True, "answer": True, "answer_lag": 1, "answer_time": 600.0,
	}]
	res = score_user(_user_with(days, snaps, walk))[0]
	assert not res["scored"] and res["reason"] == "no_evidence"


def _rec(i, item, v1, v2=None, day=None, minute=480.0, entered_day=None, entered_min=None):
	day = i if day is None else day
	return {
		"record_id": f"R{i:03d}", "item": item, "value_1": v1, "value_2": v2, "measured_day": day,
		"measured_min": minute, "entered_day": day if entered_day is None else entered_day,
		"entered_min": minute + 2 if entered_min is None else entered_min, "error": "none",
	}


def test_input_checks_flag_typical_errors():
	recs = [_rec(i, "weight", 68.0 + 0.1 * (i % 3)) for i in range(8)]
	recs.append(_rec(8, "weight", 680.0))  # decimal shift / out of range
	recs.append(_rec(9, "weight", 136.2))  # jin
	recs.append(_rec(10, "glucose", 110.0))  # mg/dL into mmol/L
	recs.append(_rec(11, "bp", 80.0, 130.0))  # swapped
	res = {r["record_id"]: r for r in check_user_records(recs)[0]}
	assert all(res[f"R{i:03d}"]["status"] == "ok" for i in range(8))
	assert res["R008"]["status"] == "invalid"
	assert "weight_jin_suspect" in res["R009"]["reasons"]
	assert "glucose_mgdl_suspect" in res["R010"]["reasons"]
	assert "sbp_le_dbp" in res["R011"]["reasons"]


def test_batch_entry_pattern():
	recs = [_rec(i, "weight", 70.0 + 0.1 * i, day=i, entered_day=5, entered_min=1200.0 + i) for i in range(4)]
	_, patterns = check_user_records(recs)
	assert patterns["batch_entry"]


def _walk(day, answer=True, lag=0, ans_time=1200.0, window=None, did=True):
	return {
		"day": day, "routine_id": "VR1", "title": "걷기", "behavior_type": "walk", "window": window,
		"daily_target": False, "did": did, "walk_start": None, "recorded_walk_steps": 0.0,
		"answered": True, "answer": answer, "answer_lag": lag, "answer_time": ans_time,
	}


def test_same_day_answer_uses_its_own_snapshot_and_finite_baseline():
	days = 8
	# snapshots at non-grid minutes; the answer snapshot is the last one of the day
	snaps = {d: [(500.3, 1500.0), (1203.7, 6100.0)] for d in range(days)}
	res = score_user(_user_with(days, snaps, [_walk(7, ans_time=1203.7)]))[0]
	assert res["scored"]
	assert res["t2"] == 1203.7
	assert res["n_base"] == 7
	assert np.isfinite(res["median_base"])


def test_history_features_use_only_answers_entered_before_judgment():
	days = 10
	snaps = {d: [(600.0, 2000.0), (1200.0, 6000.0)] for d in range(days)}
	walk = [
		_walk(2, answer=True, lag=3, ans_time=600.0),  # entered on day 5
		_walk(3, answer=False, lag=0, ans_time=1200.0),  # judged next morning (day 4, 06:00)
	]
	rows = {r["day"]: r for r in score_user(_user_with(days, snaps, walk))}
	assert rows[3]["prior_n_answers"] == 0  # the day-2 answer arrives later
	assert rows[2]["prior_n_answers"] == 1  # judged on day 5, after the day-3 answer


def test_window_boundary_counts_as_tight():
	days = 8
	# 30-minute window 600-630; snapshots exactly 60 minutes outside in total (bracket 90 min)
	snaps = {d: [(570.0, 1000.0), (660.0, 3000.0), (1200.0, 6000.0)] for d in range(days)}
	res = score_user(_user_with(days, snaps, [_walk(7, ans_time=1200.0, window=(600.0, 630.0))]))[0]
	assert res["scored"] and res["tight"]


def test_suspect_bp_does_not_reset_baseline():
	recs = [_rec(i, "bp", 120.0, 80.0) for i in range(6)]
	recs.append(_rec(6, "bp", 165.0, 80.0))
	recs.append(_rec(7, "bp", 170.0, 115.0))
	recs.append(_rec(8, "bp", 120.0, 80.0))
	res = {r["record_id"]: r for r in check_user_records(recs)[0]}
	assert res["R006"]["status"] == "suspect"
	assert res["R007"]["status"] == "suspect"
	assert res["R008"]["status"] == "ok"


def test_routine_plan_adds_rows_and_keeps_walk_stream_when_rate_zero():
	from vista_reliability.persona import RoutinePlan, ScenarioConfig, WalkTemplate, simulate_user

	walk = [WalkTemplate("VR1", "10분 걷기", "walk", 10, 10, [18.0], 1.0)]
	other = [WalkTemplate("VR2", "스쿼트", "strength", None, None, [], 1.0)]
	cfg = ScenarioConfig(weeks=2)
	shares = np.array([0.5])
	base = simulate_user(1, np.random.default_rng(3), cfg, walk, shares, 0.0)
	plan = RoutinePlan(
		templates={"exercise:other": (other, np.array([1.0]))},
		day_counts={"exercise:other": (np.array([1]), np.array([1.0]))},
		rng=np.random.default_rng(4),
	)
	full = simulate_user(1, np.random.default_rng(3), cfg, walk, shares, 0.0, plan=plan)
	assert len(full.other_rows) == 14
	assert [w["did"] for w in full.walk] == [w["did"] for w in base.walk]
	assert [w["answer"] for w in full.walk] == [w["answer"] for w in base.walk]


def test_plan_rows_keep_window_length_and_answer_after_window():
	from vista_reliability.persona import RoutinePlan, ScenarioConfig, WalkTemplate, simulate_user

	walk = [WalkTemplate("VR1", "10분 걷기", "walk", 10, 10, [18.0], 1.0)]
	sleep = [WalkTemplate("VR3", "잠자리 들기", "other", None, 120, [23.5], 1.0)]
	plan = RoutinePlan(
		templates={"sleep": (sleep, np.array([1.0]))},
		day_counts={"sleep": (np.array([1]), np.array([1.0]))},
		rng=np.random.default_rng(5),
	)
	sim = simulate_user(1, np.random.default_rng(3), ScenarioConfig(weeks=4), walk, np.array([0.5]), 0.0, plan=plan)
	for r in sim.other_rows:
		assert r["window"][1] - r["window"][0] == 120
		if r["answered"]:
			assert r["answer_lag"] * 1440 + r["answer_time"] >= r["window"][1]
