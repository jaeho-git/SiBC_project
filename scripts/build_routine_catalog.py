"""Build the VISTA routine catalog and assignment profile from the routine export.

Usage:
	uv run python scripts/build_routine_catalog.py [source_csv]

Default source: 00_Data/source/daily_routine_activities.csv (git-ignored).
Outputs (git-ignored):
	00_Data/derived/routine_catalog.csv   one row per distinct routine (content only)
	00_Data/derived/assignment_profile.json aggregate assignment counts (no user keys)
"""

from __future__ import annotations

import csv
import json
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from vista_reliability.routines import STEP_VERIFIABLE, build_catalog, load_routine_rows  # noqa: E402


def main() -> None:
	source = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "00_Data" / "source" / "daily_routine_activities.csv"
	out_dir = ROOT / "00_Data" / "derived"
	out_dir.mkdir(parents=True, exist_ok=True)
	rows = load_routine_rows(source)
	catalog, profile = build_catalog(rows)
	fields = [
		"routine_id", "domain", "title", "question", "behavior_type", "step_verifiable", "time_slot",
		"duration_minutes", "window_minutes", "answer_inputs", "n_source_rows", "window_start_hours",
	]
	with (out_dir / "routine_catalog.csv").open("w", encoding="utf-8-sig", newline="") as handle:
		writer = csv.DictWriter(handle, fieldnames=fields)
		writer.writeheader()
		for item in catalog:
			writer.writerow({
				"routine_id": item.routine_id,
				"domain": item.domain,
				"title": item.title,
				"question": item.question,
				"behavior_type": item.behavior_type,
				"step_verifiable": "Y" if item.behavior_type in STEP_VERIFIABLE else "N",
				"time_slot": item.time_slot,
				"duration_minutes": item.duration_minutes if item.duration_minutes is not None else "",
				"window_minutes": item.window_minutes if item.window_minutes is not None else "",
				"answer_inputs": item.answer_inputs,
				"n_source_rows": item.n_source_rows,
				"window_start_hours": ";".join(str(h) for h in item.window_start_hours),
			})
	by_type = Counter()
	for item in catalog:
		by_type[f"{item.domain}:{item.behavior_type}"] += item.n_source_rows
	profile["rows_by_domain_behavior"] = dict(sorted(by_type.items()))
	(out_dir / "assignment_profile.json").write_text(json.dumps(profile, ensure_ascii=False, indent=1), encoding="utf-8")
	print(f"routine rows {len(rows)}, catalog {len(catalog)}, excluded {profile['excluded_rows']}")
	for k, v in profile["rows_by_domain_behavior"].items():
		print(f"  {k}: {v}")


if __name__ == "__main__":
	main()
