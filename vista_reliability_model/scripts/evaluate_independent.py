"""Independent synthetic-data revalidation (docs/INDEPENDENT_VALIDATION_PLAN.md).

First run ``scripts/independent_precheck.py`` (must pass), then for every data set
``scripts/run_scoring.py --data 00_Data/independent/<name> --run-id ind_v1``.
This script evaluates the latest usable run of each data set with the unchanged
``evaluate()`` of ``scripts/evaluate_v1.py`` and applies the plan's verdict rule (section 6).

Usage:
	uv run python scripts/evaluate_independent.py [--data 00_Data/independent/ind_core ...]

Outputs (git-ignored): 01_Results/independent/<name>.json and 01_Results/independent/summary.json.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import re
from datetime import datetime
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

from evaluate_v1 import evaluate  # noqa: E402
from vista_reliability import evaluation as ev  # noqa: E402
from vista_reliability.data import load_dataset  # noqa: E402
from vista_reliability.model import load_domains  # noqa: E402
from vista_reliability.safety import CHECKS  # noqa: E402

CORE = "ind_core"
SCENARIOS = ["ind_core", "ind_partial", "ind_active_liar", "ind_irregular", "ind_sparse_late", "ind_low_active", "ind_phone_left"]
RUN_ID = "ind_v1"  # the one scoring run of each data set (plan 2)
MIN_USE = 30  # plan 6: fewer `use` than this with at most 2 wrong -> not judgeable
USABLE = {"use", "use_with_caution"}
PASS, FAIL, NA = "pass", "fail", "not_judgeable"


def read_csv(path: Path) -> list[dict]:
	with path.open(encoding="utf-8-sig", newline="") as handle:
		return list(csv.DictReader(handle))


def sha256(path: Path) -> str:
	h = hashlib.sha256()
	with path.open("rb") as handle:
		for chunk in iter(lambda: handle.read(1 << 20), b""):
			h.update(chunk)
	return h.hexdigest()


def fmt(x) -> str:
	return "NA" if x is None else (f"{x:.3f}" if isinstance(x, float) else str(x))


def run_dir(name: str) -> Path:
	return ROOT / "01_Results" / "v1" / name / "runs" / RUN_ID


def run_status(name: str) -> tuple[bool, dict]:
	"""Safety of exactly the ``ind_v1`` run; a missing or unusable run fails (plan 2, 6)."""
	meta = run_dir(name) / "run_summary.json"
	if not meta.is_file():
		return False, {"error": "run missing"}
	try:
		info = json.loads(meta.read_text(encoding="utf-8"))
		checks = info.get("safety_checks", {})
		ok = (info.get("usable") is True and info.get("run_id") == RUN_ID
		      and set(CHECKS) <= set(checks) and all(checks[c] == 0 for c in CHECKS)
		      and all((run_dir(name) / f).is_file() for f in RUN_FILES))
	except (OSError, ValueError, TypeError, AttributeError) as exc:  # unreadable run record: a failed run
		return False, {"error": f"unreadable run record: {exc}"}
	return ok, checks


RUN_FILES = ("run_summary.json", "reliability_results.csv", "reliability_results_history.csv", "input_quality_results.csv")
DATA_FILES = ("users.csv", "routine_catalog.csv", "routine_answers.csv", "step_snapshots.csv", "manual_records.csv",
              "persona_truth.csv", "persona_manual_truth.csv", "persona_users.csv")
MODEL_INPUTS = ("routine_catalog.csv", "routine_answers.csv", "step_snapshots.csv", "manual_records.csv", "users.csv")
MANIFEST = ROOT / "docs" / "INDEPENDENT_VALIDATION_MANIFEST.md"


def manifest_hashes() -> dict[str, dict[str, str]]:
	"""Data-file hashes fixed before scoring (manifest section 5)."""
	out: dict[str, dict[str, str]] = {}
	cur = None
	for line in MANIFEST.read_text(encoding="utf-8").splitlines():
		m = re.match(r"### `(ind_[a-z_]+)`", line)
		if m:
			cur = out.setdefault(m.group(1), {})
			continue
		m = re.match(r"\| `([a-z_]+\.csv)` \| `([0-9a-f]{64})` \|", line)
		if m and cur is not None:
			cur[m.group(1)] = m.group(2)
	return out


def inputs_ok(folders: dict[str, Path]) -> tuple[bool, str]:
	"""Plan 3, 5: the precheck passed, and the evaluated files, the precheck and the run's archived
	inputs all match the hashes fixed in the manifest. Any read problem withholds the verdict."""
	try:
		fixed = manifest_hashes()
		pre = json.loads((ROOT / "01_Results" / "independent" / "precheck.json").read_text(encoding="utf-8"))
		if pre.get("all_pass") is not True:
			return False, "precheck did not pass"
		for n, folder in folders.items():
			want = fixed.get(n, {})
			if set(want) != set(DATA_FILES):
				return False, f"{n}: manifest does not list every data file"
			rec = pre["scenarios"][n]
			if rec.get("pass") is not True or rec.get("sha256") != want:
				return False, f"{n}: precheck does not match the manifest"
			for f, h in want.items():
				if sha256(folder / f) != h:
					return False, f"{n}/{f}: evaluated file differs from the manifest"
			# the model inputs run_scoring archived for ind_v1 must all exist and match (truth files are not model input)
			for f in MODEL_INPUTS:
				archived = ROOT / "00_Data" / "runs" / n / RUN_ID / f
				if not archived.is_file():
					return False, f"{n}/{f}: input archived by run {RUN_ID} is missing"
				if sha256(archived) != want[f]:
					return False, f"{n}/{f}: input archived by run {RUN_ID} differs from the manifest"
	except (OSError, ValueError, KeyError, TypeError) as exc:
		return False, f"cannot check inputs: {exc}"
	return True, ""


def _ge(x, t):
	return NA if x is None else (PASS if x >= t else FAIL)


def criteria(res: dict | None, safety_ok: bool) -> dict:
	"""Plan 6 criteria of one data set: pass / fail / not_judgeable."""
	if res is None:
		return {"safety": FAIL}
	m, mr = res["metrics"]["v1"], res["metrics"]["r"]
	n_use = round((m["use_rate"] or 0) * m["answers"])
	wrong_use = 0 if not n_use else n_use - round((m["use_agreement"] or 0) * n_use)
	if n_use >= MIN_USE:
		use, use_floor = _ge(m["use_agreement"], 0.95), _ge(m["use_agreement"], 0.90)
	else:
		use = use_floor = NA if wrong_use <= 2 else FAIL
	a1, ar = res["auc"]["v1_vs_r_common"]
	if None in (m["usable_agreement"], mr["usable_agreement"], a1, ar):
		vs_r = NA
	else:
		vs_r = PASS if m["usable_agreement"] >= mr["usable_agreement"] - 0.05 and a1 >= ar - 0.05 else FAIL
	return {
		"safety": PASS if safety_ok else FAIL,
		"usable_agreement": _ge(m["usable_agreement"], 0.85),
		"use_agreement": use,
		"use_agreement_floor": use_floor,
		"auc": _ge(res["auc"]["v1_all_scored"], 0.60),
		"usable_rate": _ge(m["usable_rate"], 0.10),
		"vs_r": vs_r,
		"n_use": n_use,
		"wrong_use": wrong_use,
	}


CORE_KEYS = ("safety", "usable_agreement", "use_agreement", "auc", "usable_rate", "vs_r")


def verdict(crit: dict[str, dict]) -> tuple[str, list[str]]:
	"""Plan 7, first match wins: 'fix_first' / 'pilot' / 'conditional_pilot', with the reasons."""
	others = {k: c for k, c in crit.items() if k != CORE}
	bad_safety = [k for k, c in crit.items() if c.get("safety") != PASS]
	if bad_safety:
		return "fix_first", ["safety not pass: " + ", ".join(bad_safety)]
	core = crit[CORE]
	if core["usable_agreement"] != PASS:
		return "fix_first", [f"{CORE} usable_agreement {core['usable_agreement']}"]
	low = [k for k, c in others.items() if c["usable_agreement"] != PASS]
	if len(low) >= 3:
		return "fix_first", ["usable_agreement not pass in 3 or more scenarios: " + ", ".join(low)]
	reasons = [f"{CORE} {k} {core[k]}" for k in CORE_KEYS if core[k] != PASS]
	reasons += [f"{k} usable_agreement {c['usable_agreement']}" for k, c in others.items() if c["usable_agreement"] != PASS]
	reasons += [f"{k} use_agreement below 0.90" for k, c in others.items() if c["use_agreement_floor"] == FAIL]
	return ("pilot", []) if not reasons else ("conditional_pilot", reasons)


# plan 7: the operating condition attached to each shortfall, fixed before scoring
CONDITIONS = {
	"use": "use를 내지 않고 use_with_caution을 상한으로 두고 시범 운영",
	"auc": "점수는 참고로만 보고 판정 라벨만 기록, 시간별 걸음 수집을 함께 요청",
	"usable_rate": "걷기류 루틴 비중과 근거 없음 원인을 먼저 보고",
	"scenario_agreement": "해당 사용자 유형을 시범 운영에서 따로 집계해 사람 검토",
	"vs_r": "단순 규칙 R을 시범 운영에 함께 돌려 두 판정을 비교",
}


def attached_conditions(reasons: list[str]) -> list[str]:
	keys = []
	for r in reasons:
		if "use_agreement" in r:
			k = "use"
		elif " auc " in f" {r} ":
			k = "auc"
		elif "usable_rate" in r:
			k = "usable_rate"
		elif "usable_agreement" in r:
			k = "scenario_agreement"
		elif "vs_r" in r:
			k = "vs_r"
		else:
			continue
		if k not in keys:
			keys.append(k)
	return [CONDITIONS[k] for k in keys]


def batch_delay(name: str, rows_v1: list[dict]) -> dict:
	"""Reported only (plan 6): first-batch usable rate and batches until the final judgment, walking answers."""
	walk_ids = {r["routine_activity_id"] for r in rows_v1 if r["walk"]}
	hist: dict[str, list[dict]] = {}
	for h in read_csv(run_dir(name) / "reliability_results_history.csv"):
		if h["routine_activity_id"] in walk_ids:
			hist.setdefault(h["routine_activity_id"], []).append(h)
	first_usable, batches = 0, []
	for rid, hs in hist.items():
		hs.sort(key=lambda h: h["evaluated_at"])
		first_usable += hs[0]["final_decision"] in USABLE
		times = sorted({datetime.fromisoformat(h["evaluated_at"]) for h in hs})
		batches.append((len(times), (times[-1] - times[0]).days))
	n = len(hist)
	final_usable = sum(r["v1_label"] in USABLE for r in rows_v1 if r["walk"])
	return {
		"walk_answers": n,
		"first_batch_usable_rate": first_usable / n if n else None,
		"final_usable_rate": final_usable / len(walk_ids) if walk_ids else None,
		# denominators: walking answers judged in this run
		"mean_judgments_per_answer": sum(b[0] for b in batches) / n if n else None,
		"judged_more_than_once_rate": sum(b[0] > 1 for b in batches) / n if n else None,
		"mean_days_first_to_final_batch": sum(b[1] for b in batches) / n if n else None,
	}


def main() -> None:
	ap = argparse.ArgumentParser()
	ap.add_argument("--data", nargs="*", default=[f"00_Data/independent/{n}" for n in SCENARIOS])
	args = ap.parse_args()
	out_dir = ROOT / "01_Results" / "independent"
	out_dir.mkdir(parents=True, exist_ok=True)
	results, crit, delay, folders = {}, {}, {}, {}
	for d in args.data:
		folder = (ROOT / d).resolve()
		name = folder.name
		folders[name] = folder
		safety_ok, checks = run_status(name)
		res = None
		if safety_ok:
			try:
				res = evaluate(folder, run_dir(name))  # exactly the ind_v1 run, never another one
				res["plan92_pass_fail_reference_only"] = res.pop("pass_fail")
				truth, users, _ = ev.load_truth(folder)
				rows = ev.evaluation_rows(load_dataset(folder), read_csv(run_dir(name) / "reliability_results.csv"),
				                          truth, users, load_domains())
				delay[name] = batch_delay(name, [r for r in rows if not r["measure"]])
			except Exception as exc:  # an unreadable run result is a failed run (plan 2)
				res, safety_ok, checks = None, False, {"error": f"cannot evaluate run: {exc!r}"}
		if res is not None:
			(out_dir / f"{name}.json").write_text(json.dumps(res, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
			m = res["metrics"]["v1"]
			print(f"{name}: answers={m['answers']} usable_rate={fmt(m['usable_rate'])} "
			      f"agreement={fmt(m['usable_agreement'])} use={fmt(m['use_agreement'])} auc={fmt(res['auc']['v1_all_scored'])}")
		else:
			print(f"{name}: run {RUN_ID} missing, failed or unreadable: {checks}")
		results[name] = res
		crit[name] = criteria(res, safety_ok)
		crit[name]["run_problem"] = None if safety_ok else checks
	ok, why = inputs_ok(folders)
	missing = [n for n in SCENARIOS if n not in crit]
	summary = {"run_id": RUN_ID, "inputs_ok": ok, "inputs_problem": why, "criteria": crit, "batch_delay": delay}
	if not ok:
		summary["verdict"], summary["verdict_reasons"] = "withheld", [why]  # inputs not as fixed before scoring
	elif missing:
		summary["verdict"], summary["verdict_reasons"] = "withheld", ["scenarios not evaluated: " + ", ".join(missing)]
	else:
		v, reasons = verdict({k: crit[k] for k in SCENARIOS})
		summary["verdict"], summary["verdict_reasons"] = v, reasons
		summary["attached_conditions"] = attached_conditions(reasons) if v == "conditional_pilot" else []
	print("verdict:", summary["verdict"], summary["verdict_reasons"])
	summary["results"] = results
	(out_dir / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1, default=str), encoding="utf-8")


if __name__ == "__main__":
	main()
