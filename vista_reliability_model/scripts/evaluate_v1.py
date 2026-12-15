"""Persona evaluation of V1 against V0 and the reference rule R (plan 7.2, 9).

Run ``scripts/run_scoring.py`` on each data set first. This script reads the
latest usable run of each data set (its safety checks, final judgments and
input-quality results), judges the same answers with V0 and R at the same
batch times, and writes the metrics.

Usage:
	uv run python scripts/evaluate_v1.py [--data 00_Data/persona/base_200u_8w ...]

Outputs (git-ignored): 01_Results/v1/<data>/evaluation.json and
01_Results/v1/evaluation_summary.json.
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from vista_reliability import evaluation as ev  # noqa: E402
from vista_reliability.data import load_dataset  # noqa: E402
from vista_reliability.model import load_domains  # noqa: E402
from vista_reliability.safety import CHECKS  # noqa: E402

DEFAULT = ["base_200u_8w", "low_app_200u_8w", "even_assign_200u_8w", "weak_effect_200u_8w", "base_2000u_8w"]


def read_csv(path: Path) -> list[dict]:
	with path.open(encoding="utf-8-sig", newline="") as handle:
		return list(csv.DictReader(handle))


def latest_run(name: str) -> Path:
	runs = []
	for d in (ROOT / "01_Results" / "v1" / name / "runs").iterdir():
		meta = d / "run_summary.json"
		if meta.is_file():
			info = json.loads(meta.read_text(encoding="utf-8"))
			if info.get("usable") is True:
				runs.append((datetime.fromisoformat(info["generated_at"]), d))
	if not runs:
		raise SystemExit(f"no usable run for {name}; run scripts/run_scoring.py first")
	return max(runs)[1]


def evaluate(folder: Path, run_dir: Path | None = None) -> dict:
	"""Evaluate one data set: the given run folder, or else the latest usable run."""
	name = folder.name
	run_dir = run_dir or latest_run(name)
	info = json.loads((run_dir / "run_summary.json").read_text(encoding="utf-8"))
	safety = info.get("safety_checks", {})
	safety_ok = set(CHECKS) <= set(safety) and all(safety[c] == 0 for c in CHECKS)  # every check present and 0
	active = load_domains()
	ds = load_dataset(folder)
	truth, users, manual_truth = ev.load_truth(folder)
	all_rows = ev.evaluation_rows(ds, read_csv(run_dir / "reliability_results.csv"), truth, users, active)
	# measurement-rule rows only get their own metrics (model_metrics); everything else is exercise rows
	rows = [r for r in all_rows if not r["measure"]]

	metrics = {m: ev.model_metrics(all_rows, m) for m in ("v1", "v0", "r")}
	auc = {
		"v1_all_scored": ev.walk_y_auc(rows, "v1_score", ("v1",)),
		"v1_vs_r_common": (ev.walk_y_auc(rows, "v1_score", ("v1", "r")), ev.walk_y_auc(rows, "r_score", ("v1", "r"))),
		"v1_vs_v0_common": (ev.walk_y_auc(rows, "v1_score", ("v1", "v0")), ev.walk_y_auc(rows, "v0_score", ("v1", "v0"))),
	}
	ci = {
		"v1_auc": ev.cluster_bootstrap(rows, lambda s: ev.walk_y_auc(s, "v1_score", ("v1",))),
		"v1_usable_agreement": ev.cluster_bootstrap(rows, lambda s: ev.model_metrics(s, "v1")["usable_agreement"]),
		"v1_use_agreement": ev.cluster_bootstrap(rows, lambda s: ev.model_metrics(s, "v1")["use_agreement"]),
		"r_auc_common": ev.cluster_bootstrap(rows, lambda s: ev.walk_y_auc(s, "r_score", ("v1", "r"))),
		"v1_auc_common_r": ev.cluster_bootstrap(rows, lambda s: ev.walk_y_auc(s, "v1_score", ("v1", "r"))),
	}
	quality = read_csv(run_dir / "input_quality_results.csv")
	return {
		"data": name,
		"run_id": info.get("run_id"),
		"safety_checks": safety,
		"safety_ok": safety_ok,
		"metrics": metrics,
		"auc": auc,
		"ci95": ci,
		"disagreement_v1_r": ev.disagreement(rows, "v1", "r"),
		"disagreement_v1_v0": ev.disagreement(rows, "v1", "v0"),
		"n_rule": ev.n_rule(rows),
		"score_bins": ev.score_bins(rows),
		"confidence_bins": ev.confidence_bins(rows),
		"coverage": ev.coverage(rows),
		"saturation": ev.saturation(rows),
		"user_level": ev.user_level(rows),
		"by_answer_type": ev.by_group(rows, "answer_type"),
		"by_app_open_type": ev.by_group(rows, "app_open_type"),
		"by_phone_carry_type": ev.by_group(rows, "phone_carry_type"),
		"input_quality": ev.input_quality_metrics(quality, manual_truth),
		"pass_fail": ev.pass_fail(metrics["v1"], metrics["r"], auc["v1_all_scored"], auc["v1_vs_r_common"], safety_ok),
	}


def main() -> None:
	ap = argparse.ArgumentParser()
	ap.add_argument("--data", nargs="*", default=[f"00_Data/persona/{n}" for n in DEFAULT])
	args = ap.parse_args()
	results = {}
	for d in args.data:
		folder = (ROOT / d).resolve()
		res = evaluate(folder)
		out = ROOT / "01_Results" / "v1" / folder.name / "evaluation.json"
		out.write_text(json.dumps(res, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
		results[folder.name] = res
		m = res["metrics"]["v1"]
		print(f"{folder.name}: answers={m['answers']} usable_rate={m['usable_rate']:.3f} "
		      f"agreement={m['usable_agreement']:.3f} auc={res['auc']['v1_all_scored']}")
	(ROOT / "01_Results" / "v1" / "evaluation_summary.json").write_text(
		json.dumps(results, ensure_ascii=False, indent=1, default=str), encoding="utf-8"
	)


if __name__ == "__main__":
	main()
