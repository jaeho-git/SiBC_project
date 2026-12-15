"""Run the format check, the V1 model and the input-quality check on a dataset.

	# persona evaluation: replay every daily batch up to the end of the data
	uv run python scripts/run_scoring.py --data 00_Data/persona/base_200u_8w

	# operation: one batch; --since = the previous batch time (only new or changed items are judged)
	uv run python scripts/run_scoring.py --data <folder> --mode batch --as-of 2026-03-02T06:00:00+08:00 [--since ...]

Every run keeps its inputs and outputs. Nothing is ever deleted or overwritten: a run id
that already exists is refused (choose another --run-id). The input files are read once,
checked for source keys, written to the run's input folder, and the model reads that copy.
  00_Data/runs/<dataset>/<run_id>/            copy of the input CSVs read by the run
  01_Results/v1/<dataset>/runs/<run_id>/      format_issues.csv, reliability_results_history.csv
                                              (every row written), reliability_results.csv (latest row per
                                              assignment in this run), input_quality_results.csv,
                                              input_quality_user_patterns.csv, run_summary.json
  01_Results/v1/<dataset>/latest_reliability_results.csv   latest row per assignment over the usable runs
                                              (a run that failed a safety check is kept but left out)
All of 00_Data and 01_Results are git-ignored. A run is marked unusable when any safety
count is not 0 (plan 5.2 step 9).
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import re
import tempfile
import sys
from collections import Counter
from datetime import datetime
from pathlib import Path

CODE_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CODE_ROOT))
# data and result root; tests point it at a temporary folder
ROOT = Path(os.environ.get("VISTA_ROOT", CODE_ROOT))

from vista_reliability.contracts import SPECS, parse_ts  # noqa: E402
from vista_reliability.data import load_dataset  # noqa: E402
from vista_reliability.input_quality import QUALITY_COLUMNS, replay_input_quality, run_input_quality  # noqa: E402
from vista_reliability.model import OUTPUT_COLUMNS, _index, latest_rows, load_domains, run, trigger_batches  # noqa: E402
from vista_reliability.safety import (  # noqa: E402
	contains_source_key,
	files_with_source_keys,
	redact_source_keys,
	run_checks,
	source_user_keys,
)

RUN_ID_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.+-]{0,127}")


def write_csv(path: Path, columns: list[str], rows: list[dict]) -> None:
	# utf-8 with BOM so that Excel shows Korean text correctly
	with path.open("w", encoding="utf-8-sig", newline="") as handle:
		w = csv.DictWriter(handle, fieldnames=columns, extrasaction="ignore")
		w.writeheader()
		for r in rows:
			w.writerow({k: ("" if r.get(k) is None else r.get(k)) for k in columns})


def read_csv(path: Path) -> list[dict]:
	with path.open(encoding="utf-8-sig", newline="") as handle:
		return list(csv.DictReader(handle))


FINAL_LABELS = {"use", "use_with_caution", "context_only", "recheck", "do_not_use"}  # plan 6.5 final labels


def _run_entry(folder_run: Path, source_keys: set[str] | None):
	"""(made, run_id, history path) of a usable, clean run, or None."""
	meta = folder_run / "run_summary.json"
	hist = folder_run / "reliability_results_history.csv"
	if folder_run.is_symlink() or meta.is_symlink() or hist.is_symlink() or not (meta.is_file() and hist.is_file()):
		return None
	info = json.loads(meta.read_text(encoding="utf-8"))
	made = datetime.fromisoformat(info["generated_at"])
	if made.utcoffset() is None or info.get("usable") is not True:
		return None
	with hist.open(encoding="utf-8-sig", newline="") as handle:
		if next(csv.reader(handle), None) != OUTPUT_COLUMNS:
			return None
	if source_keys and files_with_source_keys([meta, hist], source_keys):
		return None
	rows = read_csv(hist)
	kept = []
	for r in rows:  # every row must be complete, with a final label and an offset-aware judgment time
		if None in r or None in r.values() or r["final_decision"] not in FINAL_LABELS or datetime.fromisoformat(r["evaluated_at"]).utcoffset() is None:
			return None
		if not r["routine_activity_id"].strip():
			# an input row without an id is a format_error row: it stays in the run's history,
			# but has no assignment to be the latest row of, so only that row is left out here
			if r["reason_code"] != "format_error":
				return None
			continue
		kept.append(r)
	return made, str(info["run_id"]), kept, len(rows) - len(kept)


def aggregate_latest(runs_dir: Path, source_keys: set[str] | None = None) -> list[dict]:
	"""Latest row per assignment over the usable runs in ``runs_dir``.

	A run is left out when it failed a safety check, when its summary or
	history cannot be read or has the wrong form (each run is isolated: one
	broken run never stops the others), or when its files contain a source key
	under the current key list. Runs are taken in the order they were made, so
	for the same evaluated_at the later run wins.
	"""
	runs = []
	skipped = left_out = no_id = 0
	for folder_run in runs_dir.iterdir():
		try:
			entry = _run_entry(folder_run, source_keys)
		except Exception:  # noqa: BLE001 - any read or parse problem excludes only this run
			skipped += 1
			continue
		if entry:
			runs.append(entry[:3])
			no_id += entry[3]
		else:
			left_out += 1
	if skipped or left_out:
		print(f"left out {skipped + left_out} run(s) that were unreadable, not usable or malformed")
	if no_id:
		print(f"left out {no_id} format_error row(s) without an assignment id")
	all_rows: list[dict] = []
	for _, _, rows in sorted(runs, key=lambda x: (x[0], x[1])):
		all_rows += rows
	return latest_rows(all_rows)


def data_end(ds) -> datetime | None:
	"""Last batch any assignment or manual record needs."""
	idx = _index(ds)
	times = [t for a in ds.assignments for t in trigger_batches(a, ds, idx)]
	from vista_reliability.data import next_batch

	times += [next_batch(v.available, ds.users[v.user_id].zone) for v in ds.manual if v.user_id in ds.users]
	times += [next_batch(v.bad_from, ds.users[v.user_id].zone) for v in ds.manual if v.user_id in ds.users and v.bad_from]
	return max(times) if times else None


class _Parser(argparse.ArgumentParser):
	def error(self, message: str):  # never echo argument values: they could hold a source key
		self.exit(2, "invalid arguments; see --help\n")


def _no_links(path: Path, stop: Path) -> bool:
	"""True when no component from ``stop`` down to ``path`` is a symbolic link."""
	p = path
	while True:
		if p.is_symlink():
			return False
		if p == stop or p.parent == p:
			return True
		p = p.parent


def _read_inputs(folder: Path) -> dict[str, bytes]:
	"""Read each input file once; this exact content is checked, judged and kept."""
	return {t: (folder / f"{t}.csv").read_bytes() for t in SPECS if (folder / f"{t}.csv").is_file()}


def main() -> None:
	ap = _Parser()
	ap.add_argument("--data", default="00_Data/persona/base_200u_8w")
	ap.add_argument("--mode", choices=["replay", "batch"], default="replay")
	ap.add_argument("--as-of", default=None, help="batch time, ISO 8601 with offset (replay: last batch; default end of data)")
	ap.add_argument("--since", default=None, help="batch mode: previous batch time")
	ap.add_argument("--run-id", default=None, help="one folder name: letters, digits and _ . + -")
	ap.add_argument(
		"--no-source-key-check",
		action="store_true",
		help="operation data: skip the persona-stage check against the SiBC source key list (recorded in run_summary.json)",
	)
	ap.add_argument(
		"--manifest",
		default=None,
		help="export manifest (export_id, files: name -> sha256): the bytes read must match it, else nothing is run",
	)
	ap.add_argument(
		"--latest-from-this-run",
		action="store_true",
		help="the combined latest results are this run's latest rows only (a full re-judgment); not written if the run is unusable",
	)
	ap.add_argument(
		"--merge-latest",
		default=None,
		metavar="BASE_CSV",
		help="the combined latest results are BASE_CSV (an accepted latest file) merged with this run's latest rows, not rebuilt from all runs; not written if the run is unusable",
	)
	ap.add_argument(
		"--only-current-assignments",
		action="store_true",
		help="the combined latest results keep only assignments in this input (a deleted assignment drops out)",
	)
	args = ap.parse_args()

	if args.mode == "batch" and not args.as_of:
		ap.error("")
	if args.run_id is not None and not RUN_ID_RE.fullmatch(args.run_id):
		ap.error("")
	# The source key list guards persona data built from the SiBC routine export. Operation data
	# carries real VISTA user ids by design, so the operation nightly turns this check off.
	keys = set() if args.no_source_key_check else source_user_keys(ROOT / "00_Data" / "source" / "daily_routine_activities.csv")
	folder = (ROOT / args.data).resolve()
	if not RUN_ID_RE.fullmatch(folder.name) or contains_source_key(folder.name, keys):
		sys.exit("the dataset folder name is not usable; rename the folder")

	# 1. read the inputs once and check that content for source keys
	content = _read_inputs(folder)
	if args.manifest:  # the exact bytes judged must be the declared export (checked before anything is written)
		import hashlib

		files = json.loads(Path(args.manifest).read_text(encoding="utf-8")).get("files") or {}
		declared = {name.removesuffix(".csv"): str((info or {}).get("sha256", "")).lower() for name, info in files.items()}
		if set(declared) != set(content) or any(hashlib.sha256(content[t]).hexdigest() != h for t, h in declared.items()):
			sys.exit("the input files do not match the manifest; nothing was run or kept")
	pattern_hit = contains_source_key("\n".join(b.decode("utf-8", errors="replace") for b in content.values()), keys)
	if pattern_hit:
		sys.exit("an input file contains a source user key; nothing was run or kept")

	# 2. result areas: real folders, no symbolic links anywhere below the root
	res_area = ROOT / "01_Results" / "v1" / folder.name / "runs"
	inp_area = ROOT / "00_Data" / "runs" / folder.name
	for area in (res_area, inp_area):
		if not _no_links(area, ROOT):  # checked before anything is created
			sys.exit("a result folder is a symbolic link; nothing was written")
	for area in (res_area, inp_area):
		area.mkdir(parents=True, exist_ok=True)
		if not _no_links(area, ROOT):
			sys.exit("a result folder is a symbolic link; nothing more was written")

	# 3. judge from a private copy of exactly the checked bytes
	staging = Path(tempfile.mkdtemp(prefix=".staging-", dir=inp_area))
	try:
		for t, data in content.items():
			(staging / f"{t}.csv").write_bytes(data)
		_judge_and_write(args, ROOT, folder, keys, staging, res_area, inp_area)
	finally:
		if staging.exists():  # only our own private copy, when the run stopped before keeping it
			for f in staging.iterdir():
				f.unlink()
			staging.rmdir()


def _judge_and_write(args, ROOT, folder, keys, staging, res_area, inp_area) -> None:
	ds = load_dataset(staging)
	active = load_domains()
	as_of = parse_ts(args.as_of) if args.as_of else data_end(ds)
	if as_of is None:
		sys.exit("no assignment or record to place in time; pass --as-of")
	since = parse_ts(args.since) if args.since else None
	stamp = as_of.strftime("%Y%m%dT%H%M%z")
	run_id = args.run_id or f"V1_{folder.name}_{args.mode}_{stamp}"
	if not RUN_ID_RE.fullmatch(run_id) or contains_source_key(run_id, keys):
		sys.exit("the run id is not usable; pass another --run-id")

	# 4. claim both run folders atomically; an existing run is never touched
	out = res_area / run_id
	kept_inputs = inp_area / run_id
	try:
		out.mkdir()
	except FileExistsError:
		sys.exit("this run id already exists; pass another --run-id")
	try:
		kept_inputs.mkdir()  # exclusive, like the result folder
	except FileExistsError:
		sys.exit("the input folder of this run id already exists; pass another --run-id")
	for f in sorted(staging.iterdir()):
		os.replace(f, kept_inputs / f.name)  # new names in a folder made just now
	ds.folder = kept_inputs

	rows, audits = run(ds, run_id, mode=args.mode, as_of=as_of, since=since, active=active)
	if args.mode == "replay":
		q_rows, p_rows, q_audit = replay_input_quality(ds, run_id, as_of)
	else:
		q_rows, p_rows, q_audit = run_input_quality(ds, run_id, as_of, since=since)
		if args.latest_from_this_run:  # a full re-judgment states every current user's patterns, cleared ones too
			have = {p["user_id"] for p in p_rows}
			p_rows += [
				{"run_id": run_id, "evaluated_at": as_of.isoformat(), "user_id": uid, "user_patterns": ""}
				for uid in sorted(set(ds.users) - have)
			]
	answered = {a.routine_activity_id: a.answered_at for a in ds.assignments}
	safety = run_checks(rows, audits, answered, ds.report, active, keys, q_rows, q_audit, p_rows, ds, run_id)
	if args.no_source_key_check:
		safety["source_key_reference_missing"] = 0  # the check was turned off on purpose, not missing
	latest = latest_rows(rows)

	issues = [
		{**i.__dict__, "effective_at": i.effective_at.isoformat() if i.effective_at else ""} for i in ds.report.as_of(as_of)
	]
	# last line of defence: search every output cell for a source key, blank it, and count it
	redacted = redact_source_keys([issues, rows, q_rows, p_rows], keys)
	safety["source_user_key_exposed"] = max(safety["source_user_key_exposed"], redacted)
	write_csv(out / "format_issues.csv", ["table", "row", "column", "code", "detail", "effective_at"], issues)
	write_csv(out / "reliability_results_history.csv", OUTPUT_COLUMNS, rows)
	write_csv(out / "reliability_results.csv", OUTPUT_COLUMNS, latest)
	write_csv(out / "input_quality_results.csv", QUALITY_COLUMNS, q_rows)
	write_csv(out / "input_quality_user_patterns.csv", ["run_id", "evaluated_at", "user_id", "user_patterns"], p_rows)

	summary = {
		"run_id": run_id,
		"mode": args.mode,
		"as_of": as_of.isoformat(),
		"since": since.isoformat() if since else None,
		"generated_at": datetime.now().astimezone().isoformat(timespec="microseconds"),
		"rows_written": len(rows),
		"assignments_judged": len(latest),
		"source_keys_checked": len(keys),
		"source_key_check": "off" if args.no_source_key_check else "on",
		"format_issue_counts": ds.report.counts(as_of),
		"safety_checks": safety,
		"usable": all(v == 0 for v in safety.values()),
		"final_decision_latest": dict(Counter(r["final_decision"] for r in latest)),
		"reason_code_latest": dict(Counter(r["reason_code"] for r in latest)),
		"input_quality_status": dict(Counter(q["status"] for q in q_rows)),
	}
	(out / "run_summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")
	# re-check the files as written; a hit marks the run unusable
	leaked = files_with_source_keys(sorted(out.iterdir()), keys)
	if leaked:
		summary["safety_checks"]["source_user_key_exposed"] += len(leaked)
		summary["usable"] = False
		(out / "run_summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")

	# combined latest results: written to a new file in the area, checked, then moved into place
	latest_path = res_area.parent / "latest_reliability_results.csv"
	if latest_path.is_symlink():
		sys.exit("the combined results file is a symbolic link; it was not written")
	fd, tmp_name = tempfile.mkstemp(prefix=".latest-", suffix=".csv", dir=res_area.parent)
	os.close(fd)
	tmp = Path(tmp_name)
	if (args.latest_from_this_run or args.merge_latest) and not summary["usable"]:
		print(json.dumps(summary, ensure_ascii=False, indent=1))
		sys.exit("the run is not usable; the combined latest results were left as they were")
	if args.latest_from_this_run:
		combined = [dict(r) for r in latest]
	elif args.merge_latest:  # the accepted file already reflects every earlier accepted night
		combined = latest_rows(read_csv(Path(args.merge_latest)) + [dict(r) for r in latest])
	else:
		combined = aggregate_latest(res_area, keys)
	if args.latest_from_this_run or args.merge_latest:  # a format_error row without an id is not an assignment's result
		combined = [r for r in combined if str(r.get("routine_activity_id") or "").strip()]
	if args.only_current_assignments:  # the input is the full cumulative export: what is not in it is withdrawn
		current = {a.routine_activity_id for a in ds.assignments}
		combined = [r for r in combined if r["routine_activity_id"] in current]
	write_csv(tmp, OUTPUT_COLUMNS, combined)
	if files_with_source_keys([tmp], keys):
		tmp.unlink()
		sys.exit("the combined latest results contained a source user key; they were not written")
	os.replace(tmp, latest_path)
	print(json.dumps(summary, ensure_ascii=False, indent=1))
	print("written", out.relative_to(ROOT).as_posix() if not contains_source_key(str(ROOT), keys) else run_id)


if __name__ == "__main__":
	try:
		main()
	except SystemExit:
		raise
	except KeyboardInterrupt:
		sys.exit("run interrupted")
	except Exception as exc:  # no traceback: raw input values or paths could hold a source key
		sys.exit(f"run failed: {type(exc).__name__}")
