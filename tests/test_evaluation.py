"""Tests for the persona evaluation helpers (plan 7.2, 9)."""

import numpy as np

from vista_reliability import evaluation as ev


def _row(i, answer="Y", did="Y", v1="use_with_caution", score=0.9, user="U1", walk=True, scored=True, r="context_only"):
	return {
		"routine_activity_id": f"RA{i}", "user_id": user, "answer": answer, "did": did, "correct": answer == did,
		"walk": walk, "answer_type": "honest", "app_open_type": "normal", "phone_carry_type": "always",
		"v1_label": v1, "v1_score": score, "v1_scored": scored, "v1_reason": "", "v1_conf": 0.7, "v1_tight": False,
		"v1_change": 0.5, "v1_rank": 0.5, "v1_today": 100.0, "v1_median": 100.0, "v1_evidence": "observed",
		"v1_baseline": "good_14d", "v0_label": "recheck", "v0_score": 0.5, "v0_scored": scored,
		"r_label": r, "r_score": 0.5, "r_scored": scored,
	}


def test_auc_matches_pair_counting():
	rng = np.random.default_rng(1)
	pos, neg = rng.integers(0, 5, 30).astype(float), rng.integers(0, 5, 40).astype(float)
	pairs = sum((p > n) + 0.5 * (p == n) for p in pos for n in neg) / (len(pos) * len(neg))
	assert abs(ev.auc(pos, neg) - pairs) < 1e-12
	assert ev.auc(np.array([]), neg) is None


def test_metrics_use_truth_and_report_missing_denominators():
	rows = [_row(1), _row(2, did="N"), _row(3, v1="recheck", score=0.4), _row(4, answer="N", did="N", v1="use_with_caution")]
	m = ev.model_metrics(rows, "v1")
	assert m["usable_rate"] == 3 / 4
	assert m["usable_agreement"] == 2 / 3
	assert m["false_y_filtered"] == 0.0
	assert m["true_y_recheck"] == 1 / 2
	assert ev.model_metrics([], "v1")["usable_rate"] is None  # no denominator: not 0


def test_walk_auc_uses_only_answers_scored_by_every_model():
	rows = [_row(1, score=0.9), _row(2, did="N", score=0.1), _row(3, did="N", score=0.95, scored=False)]
	assert ev.walk_y_auc(rows, "v1_score", ("v1",)) == 1.0


def test_disagreement_counts_only_split_answers():
	rows = [_row(1, r="use_with_caution"), _row(2, did="N"), _row(3, v1="recheck", r="use_with_caution", did="N")]
	d = ev.disagreement(rows, "v1", "r")
	assert d == {"only_v1": 1, "only_v1_wrong": 1.0, "only_r": 1, "only_r_wrong": 1.0}


def test_cluster_bootstrap_moves_users_together():
	rows = [_row(i, user=f"U{i % 5}", did="Y" if i % 2 else "N", score=float(i % 2)) for i in range(40)]
	lo, hi = ev.cluster_bootstrap(rows, lambda s: ev.walk_y_auc(s, "v1_score", ("v1",)), n=200)
	assert lo == hi == 1.0


def test_input_quality_detection_by_error_type():
	q = [{"record_id": "M1", "status": "invalid"}, {"record_id": "M2", "status": "ok"}, {"record_id": "M3", "status": "suspect"}]
	t = {"M1": {"injected_error": "decimal_shift"}, "M2": {"injected_error": ""}, "M3": {"injected_error": ""}}
	out = ev.input_quality_metrics(q, t)
	assert out["decimal_shift"]["flagged"] == 1.0 and out["none"]["flagged"] == 0.5


def test_r_and_v0_on_the_hand_calculation_example(tmp_path):
	import sys
	from datetime import datetime
	from pathlib import Path

	sys.path.insert(0, str(Path(__file__).parent))
	from test_v1 import ACTIVE, plan_fixture

	from vista_reliability.data import load_dataset
	from vista_reliability.model import _index, latest_rows, run

	plan_fixture(tmp_path)
	ds = load_dataset(tmp_path)
	v1 = {r["routine_activity_id"]: r for r in latest_rows(run(ds, "E", active=ACTIVE)[0])}["RA0000101"]
	a = next(x for x in ds.assignments if x.routine_activity_id == "RA0000101")
	as_of = datetime.fromisoformat(v1["evaluated_at"])
	r = ev.score_r(a, ds, _index(ds), as_of)
	# 13 of the 14 earlier days are below 1,870 steps; the bracket is not tight
	assert r.scored and abs(r.score - 13 / 14) < 1e-9 and r.label == "use_with_caution"
	v0 = ev.score_v0(a, ds, _index(ds), as_of, ACTIVE)
	assert v0.scored and v0.label in ev.USABLE | {"recheck", "do_not_use"}


def test_score_bins_put_boundary_values_in_the_upper_bin():
	rows = [_row(i, score=s) for i, s in enumerate([0.6, 0.7, 0.3 + 0.4, 1.0, 0.0])]
	bins = {b["bin"]: b["n"] for b in ev.score_bins(rows)}
	assert bins["0.6-0.7"] == 1 and bins["0.7-0.8"] == 2 and bins["0.9-1.0"] == 1 and bins["0.0-0.1"] == 1
	assert sum(bins.values()) == len(rows)
