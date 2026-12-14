"""User-count simulation: how stable are the model numbers with 50-500 users?

For each scenario a large persona pool is generated once and scored with the
draft rule (vista_reliability.scoring). The pool is split into a development
pool and a fixed hold-out pool. For every user count N, N users are drawn from
the development pool many times; each draw is one "data set we might have".

Per draw we record
- the rule's metrics on the draw (how much they move from draw to draw),
- a reliability cut-off tuned on the draw to reach 85% Y precision, and how it
  holds on the hold-out users,
- a logistic model trained on the draw, scored on the hold-out (learning curve
  for a data-driven alternative),
- manual-record check metrics.

Usage:
	uv run python scripts/sample_size_sim.py [--reps 200] [--quick]

Inputs: 00_Data/derived/routine_catalog.csv, 00_Data/derived/assignment_profile.json
Outputs: 01_Results/sample_size/*.json, *.csv (git-ignored)
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
import time
from collections import Counter
from pathlib import Path

import numpy as np
from scipy.stats import rankdata

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from vista_reliability.input_quality import check_user_records  # noqa: E402
from vista_reliability.persona import ScenarioConfig, WalkTemplate, simulate_user  # noqa: E402
from vista_reliability.scoring import CUTOFF_MIN, score_user  # noqa: E402

NS = (50, 100, 150, 200, 300, 500)
TARGET_PRECISION = 0.85
SCENARIOS = {
	"base": ScenarioConfig(name="base"),
	"low_app": ScenarioConfig(
		name="low_app", app_open_mix={"frequent": 0.10, "normal": 0.25, "night_once": 0.25, "rare": 0.40}
	),
	"even_assign": ScenarioConfig(name="even_assign", walk_assignment="even"),
	"weak_effect": ScenarioConfig(name="weak_effect", walk_effect_scale=0.5),
}


def load_inputs() -> tuple[list[WalkTemplate], np.ndarray, float]:
	derived = ROOT / "00_Data" / "derived"
	templates = []
	with (derived / "routine_catalog.csv").open(encoding="utf-8-sig") as handle:
		for r in csv.DictReader(handle):
			if r["domain"] == "exercise" and r["step_verifiable"] == "Y":
				templates.append(
					WalkTemplate(
						routine_id=r["routine_id"],
						title=r["title"],
						behavior_type=r["behavior_type"],
						duration_minutes=int(r["duration_minutes"]) if r["duration_minutes"] else None,
						window_minutes=int(r["window_minutes"]) if r["window_minutes"] else None,
						start_hours=[float(x) for x in r["window_start_hours"].split(";") if x],
						weight=float(r["n_source_rows"]),
					)
				)
	profile = json.loads((derived / "assignment_profile.json").read_text(encoding="utf-8"))
	shares = np.array(profile["walk_day_share_per_user"], dtype=float)
	counts = profile["per_user_day_count"]["exercise:other"]
	other_rate = sum(int(k) * v for k, v in counts.items()) / sum(counts.values())
	return templates, shares, other_rate


def auc(score: np.ndarray, label: np.ndarray) -> float:
	pos, neg = int(label.sum()), int((~label).sum())
	if pos == 0 or neg == 0:
		return float("nan")
	ranks = rankdata(score)
	return float((ranks[label].sum() - pos * (pos + 1) / 2) / (pos * neg))


FEATURES = (
	"pct_raw", "log_ratio", "abs_k", "tight", "bracket_h", "log_n_base", "same_day", "pre_ok",
	"prior_y_rate", "log_prior_n", "has_window", "prior_pct_y",
)


USER_HISTORY = ("prior_y_rate", "log_prior_n", "prior_pct_y")


def build_table(users, results, period_days: int) -> dict[str, np.ndarray]:
	"""Flatten scored answers of all users into arrays.

	An answer belongs to a period of ``period_days`` when its target day is
	inside the period and it was judged by the cut-off after the last day.
	"""
	end_abs = period_days * 1440 + CUTOFF_MIN
	cols: dict[str, list] = {k: [] for k in (
		"u", "day", "did", "answer", "scored", "use", "label_recheck", "rel", "reason", "answer_type", "app_type",
		*FEATURES,
	)}
	other_counts = np.zeros(len(users), dtype=int)
	for ui, (user, res) in enumerate(zip(users, results)):
		other_counts[ui] = sum(1 for d, entry in user.other_exercise_answers if d < period_days and entry <= end_abs)
		for x in res:
			if x["day"] >= period_days or x["judge_abs"] > end_abs:
				continue
			cols["u"].append(ui)
			cols["day"].append(x["day"])
			cols["did"].append(x["did"])
			cols["answer"].append(bool(x["answer"]))
			cols["scored"].append(x["scored"])
			cols["use"].append(x["label"] == "use_with_caution")
			cols["label_recheck"].append(x["label"] == "recheck")
			cols["rel"].append(x.get("reliability", np.nan))
			cols["reason"].append(x.get("reason", ""))
			cols["answer_type"].append(user.traits["answer_type"])
			cols["app_type"].append(user.traits["app_type"])
			med = x.get("median_base", np.nan)
			today = x.get("today", np.nan)
			cols["pct_raw"].append(x.get("pct_raw", np.nan))
			cols["log_ratio"].append(np.log((today + 100) / (med + 100)) if x["scored"] else np.nan)
			cols["abs_k"].append(min(today / 1000, 5) if x["scored"] else np.nan)
			cols["tight"].append(float(x.get("tight", False)))
			cols["bracket_h"].append(x.get("bracket_min", np.nan) / 60)
			cols["log_n_base"].append(np.log1p(x.get("n_base", 0)))
			cols["same_day"].append(float(x["answer_lag"] == 0))
			cols["pre_ok"].append(float(x.get("pre", 1.0) == 1.0))
			cols["prior_y_rate"].append(x["prior_y_rate"])
			cols["log_prior_n"].append(np.log1p(x["prior_n_answers"]))
			cols["has_window"].append(float(x["has_window"]))
			cols["prior_pct_y"].append(x["prior_pct_y"])
	table = {k: np.array(v) for k, v in cols.items()}
	table["other_counts"] = other_counts
	return table


def subset(table: dict[str, np.ndarray], user_idx: np.ndarray) -> dict[str, np.ndarray]:
	mask = np.isin(table["u"], user_idx)
	out = {k: v[mask] for k, v in table.items() if k != "other_counts"}
	out["n_other"] = int(table["other_counts"][user_idx].sum())
	out["n_users"] = len(user_idx)
	return out


def rule_metrics(t: dict[str, np.ndarray]) -> dict[str, float]:
	n_ans = len(t["did"])
	use = t["use"]
	agree = t["answer"] == t["did"]
	y = t["answer"]
	sy = t["scored"] & y

	def ratio(num, den):
		return float(num / den) if den else float("nan")

	return {
		"walk_answers": n_ans,
		"users_with_walk_answer": int(len(np.unique(t["u"]))),
		"scored_y_answers": int(sy.sum()),
		"scored_rate": ratio(t["scored"].sum(), n_ans),
		"usable_rate_exercise": ratio(use.sum(), n_ans + t["n_other"]),
		"usable_rate_walk": ratio(use.sum(), n_ans),
		"use_agreement": ratio((use & agree).sum(), use.sum()),
		"y_use_precision": ratio((use & y & t["did"]).sum(), (use & y).sum()),
		"false_y_filtered": ratio((y & ~t["did"] & ~use).sum(), (y & ~t["did"]).sum()),
		"true_y_recheck": ratio((y & t["did"] & t["label_recheck"]).sum(), (y & t["did"]).sum()),
		"auc_rule": auc(t["rel"][sy], t["did"][sy]),
	}


def tune_cutoff(rel: np.ndarray, did: np.ndarray, min_count: int = 20, target: float | None = None) -> float | None:
	target = TARGET_PRECISION if target is None else target
	for c in np.round(np.arange(0.40, 1.0001, 0.01), 2):
		sel = rel >= c - 1e-9
		if sel.sum() < min_count:
			return None
		if did[sel].mean() >= target:
			return float(c)
	return None


def make_fill(t: dict[str, np.ndarray], features=FEATURES) -> dict[str, float]:
	"""Missing-value fill computed from training rows only."""
	return {f: float(np.nanmean(t[f])) if np.any(~np.isnan(t[f])) else 0.0 for f in features}


def design(t: dict[str, np.ndarray], fill: dict[str, float], features=FEATURES) -> np.ndarray:
	x = np.column_stack([np.where(np.isnan(t[f]), fill[f], t[f]) for f in features])
	return np.column_stack([np.ones(len(x)), x])


def rows_of(t: dict, mask: np.ndarray) -> dict[str, np.ndarray]:
	return {k: v[mask] for k, v in t.items() if isinstance(v, np.ndarray)}


def group_metrics(t: dict, col: str) -> dict[str, dict[str, float]]:
	out = {}
	for g in np.unique(t[col]):
		m = t[col] == g
		use = t["use"] & m
		sy = t["scored"] & t["answer"] & m
		out[str(g)] = {
			"users": float(len(np.unique(t["u"][m]))),
			"scored_y": float(sy.sum()),
			"use_agreement": float((use & (t["answer"] == t["did"])).sum() / use.sum()) if use.sum() else float("nan"),
		}
	return out


def fit_logistic(x: np.ndarray, y: np.ndarray, l2: float = 1.0) -> np.ndarray:
	mu = x[:, 1:].mean(axis=0)
	sd = x[:, 1:].std(axis=0)
	sd[sd == 0] = 1
	xs = x.copy()
	xs[:, 1:] = (x[:, 1:] - mu) / sd
	w = np.zeros(x.shape[1])
	for _ in range(30):
		p = 1 / (1 + np.exp(-xs @ w))
		g = xs.T @ (p - y) + l2 * np.r_[0, w[1:]]
		h = (xs * (p * (1 - p))[:, None]).T @ xs + l2 * np.diag(np.r_[0, np.ones(len(w) - 1)])
		step = np.linalg.solve(h, g)
		w -= step
		if np.max(np.abs(step)) < 1e-6:
			break
	# fold standardisation back into the weights
	wb = w.copy()
	wb[1:] = w[1:] / sd
	wb[0] = w[0] - np.sum(w[1:] * mu / sd)
	return wb


def summarize(values: list[float]) -> dict[str, float]:
	arr = np.array([v for v in values if v is not None and not np.isnan(v)], dtype=float)
	if not len(arr):
		return {"n": 0}
	return {
		"n": int(len(arr)),
		"mean": float(arr.mean()),
		"p025": float(np.quantile(arr, 0.025)),
		"p05": float(np.quantile(arr, 0.05)),
		"p50": float(np.quantile(arr, 0.5)),
		"p95": float(np.quantile(arr, 0.95)),
		"p975": float(np.quantile(arr, 0.975)),
	}


def diagnostics(hold: dict) -> dict[str, float]:
	"""Hold-out diagnostics quoted in the report."""
	sc = hold["scored"]
	win = sc & (hold["has_window"] == 1.0)
	honest_n = sc & ~hold["answer"] & ~hold["did"]
	n_ans = ~hold["answer"]
	return {
		"tight_share_scored": float(hold["tight"][sc].mean()),
		"bracket_median_hours_window": float(np.median(hold["bracket_h"][win])) if win.any() else float("nan"),
		"not_done_n_recheck_share": float(hold["label_recheck"][honest_n].mean()) if honest_n.any() else float("nan"),
		"n_answer_use_share": float(hold["use"][n_ans].mean()) if n_ans.any() else float("nan"),
		"scored_y_did_rate": float(hold["did"][sc & hold["answer"]].mean()),
	}


def ablation(dev: dict, hold: dict) -> dict[str, float]:
	"""Logistic model trained on the whole development pool, scored on the hold-out."""
	tr = rows_of(dev, dev["scored"] & dev["answer"])
	te = rows_of(hold, hold["scored"] & hold["answer"])
	out = {}
	for name, feats in (
		("all_features", FEATURES),
		("without_user_history", tuple(f for f in FEATURES if f not in USER_HISTORY)),
		("user_history_only", USER_HISTORY),
	):
		fill = make_fill(tr, feats)
		w = fit_logistic(design(tr, fill, feats), tr["did"].astype(float))
		out[name] = auc(design(te, fill, feats) @ w, te["did"])
	out["rule"] = auc(te["rel"], te["did"])
	return out


def run_scenario(cfg: ScenarioConfig, templates, shares, other_rate, n_dev: int, n_hold: int, reps: int,
                 periods: tuple[int, ...], seed: int, with_quality: bool) -> dict:
	rng = np.random.default_rng(seed)
	t0 = time.time()
	users = [simulate_user(i, rng, cfg, templates, shares, other_rate) for i in range(n_dev + n_hold)]
	results = [score_user(u) for u in users]
	print(f"[{cfg.name}] generated and scored {len(users)} users in {time.time() - t0:.0f}s", flush=True)
	dev_idx = np.arange(n_dev)
	hold_idx = np.arange(n_dev, n_dev + n_hold)
	out: dict = {
		"scenario": cfg.name, "n_dev_pool": n_dev, "n_holdout": n_hold, "reps": reps, "periods": {},
		"zero_walk_share_users": float(np.mean([u.traits["walk_share"] == 0 for u in users])),
	}
	for weeks in periods:
		table = build_table(users, results, weeks * 7)
		hold = subset(table, hold_idx)
		hold_sy = hold["scored"] & hold["answer"]
		hold_rows = rows_of(hold, hold_sy)
		y_hold = hold["did"][hold_sy]
		rel_hold = hold["rel"][hold_sy]
		reference = rule_metrics(hold)
		reference.update(diagnostics(hold))
		ref_cut = tune_cutoff(rel_hold, y_hold)
		reference["reference_cutoff"] = ref_cut
		if ref_cut is not None:
			reference["reference_cutoff_coverage"] = float((rel_hold >= ref_cut - 1e-9).mean())
		ref_groups = {col: group_metrics(hold, col) for col in ("answer_type", "app_type")}
		per_n: dict = {}
		per_n_groups: dict = {}
		for n in NS:
			if n > n_dev:
				continue
			rows: dict[str, list] = {k: [] for k in (
				*rule_metrics(hold).keys(), "cutoff", "cutoff_found", "hold_precision", "hold_coverage",
				"auc_logistic_hold", "auc_rule_hold", "pass_agreement", "pass_auc_060", "pass_usable", "pass_all",
			)}
			grows: dict[str, list] = {}
			for _ in range(reps):
				pick = rng.choice(dev_idx, size=n, replace=False)
				sub = subset(table, pick)
				m = rule_metrics(sub)
				for k, v in m.items():
					rows[k].append(v)
				pa = m["use_agreement"] >= 0.85
				pu = m["auc_rule"] >= 0.60
				pv = m["usable_rate_exercise"] >= 0.10
				rows["pass_agreement"].append(float(pa))
				rows["pass_auc_060"].append(float(pu))
				rows["pass_usable"].append(float(pv))
				rows["pass_all"].append(float(pa and pu and pv))
				for col in ("answer_type", "app_type"):
					for g, gm in group_metrics(sub, col).items():
						for k, v in gm.items():
							grows.setdefault(f"{col}:{g}:{k}", []).append(v)
				sy = sub["scored"] & sub["answer"]
				cut = tune_cutoff(sub["rel"][sy], sub["did"][sy])
				rows["cutoff_found"].append(1.0 if cut is not None else 0.0)
				rows["cutoff"].append(cut if cut is not None else np.nan)
				if cut is not None:
					sel = rel_hold >= cut - 1e-9
					rows["hold_precision"].append(float(y_hold[sel].mean()) if sel.any() else np.nan)
					rows["hold_coverage"].append(float(sel.mean()))
				train = rows_of(sub, sy)
				y_tr = train["did"].astype(float)
				if len(np.unique(y_tr)) == 2 and len(y_tr) >= 30:
					fill = make_fill(train)  # from the training users only
					w = fit_logistic(design(train, fill), y_tr)
					rows["auc_logistic_hold"].append(auc(design(hold_rows, fill) @ w, y_hold))
				else:
					rows["auc_logistic_hold"].append(np.nan)
				rows["auc_rule_hold"].append(auc(rel_hold, y_hold))
			per_n[str(n)] = {k: summarize(v) for k, v in rows.items()}
			per_n_groups[str(n)] = {k: summarize(v) for k, v in grows.items()}
		out["periods"][str(weeks)] = {
			"reference": reference,
			"reference_groups": ref_groups,
			"ablation": ablation(subset(table, dev_idx), hold),
			"per_n": per_n,
			"per_n_groups": per_n_groups,
			"holdout_reasons": dict(Counter(hold["reason"].tolist())),
		}
		print(f"[{cfg.name}] {weeks} weeks done", flush=True)
	if with_quality:
		out["quality"] = quality_analysis(users, dev_idx, rng, reps)
	return out


def quality_analysis(users, dev_idx: np.ndarray, rng: np.random.Generator, reps: int) -> dict:
	"""Manual-record check metrics by user count (12-week records)."""
	per_user = []
	for u in users:
		recs, pats = check_user_records(u.manual)
		err = Counter()
		hit = Counter()
		for r in recs:
			err[r["error"]] += 1
			if r["status"] != "ok":
				hit[r["error"]] += 1
		habit = u.traits["manual_habit"]
		round05 = bool(u.manual and u.manual[0]["round05_user"])
		per_user.append((err, hit, pats, habit, round05, len(recs)))
	error_types = ("digit_typo", "decimal_shift", "unit_slip", "unit_user", "swap_bp", "copied", "fabricated")

	def metrics(idx: np.ndarray) -> dict[str, float]:
		err = Counter()
		hit = Counter()
		pat_true = Counter()
		pat_hit = Counter()
		pat_false = Counter()
		pat_neg = Counter()
		for i in idx:
			e, h, pats, habit, round05, _ = per_user[i]
			err.update(e)
			hit.update(h)
			truth = {"batch_entry": habit == "batch_entry", "same_value_repeat": habit == "copy_repeat", "digit_0_5": round05}
			for k, is_true in truth.items():
				if is_true:
					pat_true[k] += 1
					pat_hit[k] += int(pats[k])
				else:
					pat_neg[k] += 1
					pat_false[k] += int(pats[k])
		m = {f"detect_{t}": (hit[t] / err[t]) if err[t] else float("nan") for t in error_types}
		m.update({f"count_{t}": float(err[t]) for t in error_types})
		m["false_flag_none"] = hit["none"] / err["none"] if err["none"] else float("nan")
		m["count_none"] = float(err["none"])
		for k in pat_true:
			m[f"pattern_hit_{k}"] = pat_hit[k] / pat_true[k] if pat_true[k] else float("nan")
			m[f"pattern_users_{k}"] = float(pat_true[k])
		for k in pat_neg:
			m[f"pattern_false_{k}"] = pat_false[k] / pat_neg[k] if pat_neg[k] else float("nan")
		return m

	out = {"reference": metrics(np.arange(len(users))), "per_n": {}}
	for n in NS:
		rows: dict[str, list] = {}
		for _ in range(reps):
			m = metrics(rng.choice(dev_idx, size=n, replace=False))
			for k, v in m.items():
				rows.setdefault(k, []).append(v)
		out["per_n"][str(n)] = {k: summarize(v) for k, v in rows.items()}
	return out


def main() -> None:
	parser = argparse.ArgumentParser()
	parser.add_argument("--reps", type=int, default=200)
	parser.add_argument("--quick", action="store_true")
	parser.add_argument("--scenarios", default=",".join(SCENARIOS))
	parser.add_argument("--target", type=float, default=0.85)
	parser.add_argument("--periods", default="")
	parser.add_argument("--no-quality", action="store_true")
	parser.add_argument("--out", default="summary.json")
	args = parser.parse_args()
	global TARGET_PRECISION
	TARGET_PRECISION = args.target
	templates, shares, other_rate = load_inputs()
	out_dir = ROOT / "01_Results" / "sample_size"
	out_dir.mkdir(parents=True, exist_ok=True)
	n_dev, n_hold = (800, 400) if args.quick else (4000, 2000)
	reps = 20 if args.quick else args.reps
	summary = {
		"templates": len(templates),
		"walk_share_mean": float(shares.mean()),
		"other_exercise_rate": other_rate,
		"target_precision": args.target,
		"scenarios": {},
	}
	for i, name in enumerate(args.scenarios.split(",")):
		cfg = SCENARIOS[name]
		periods = tuple(int(x) for x in args.periods.split(",")) if args.periods else ((4, 8, 12) if name == "base" else (8,))
		summary["scenarios"][name] = run_scenario(
			cfg, templates, shares, other_rate, n_dev, n_hold, reps, periods, seed=20261211 + i,
			with_quality=(name == "base" and not args.no_quality),
		)
		(out_dir / args.out).write_text(json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")
	print("written", out_dir / args.out)


if __name__ == "__main__":
	main()
