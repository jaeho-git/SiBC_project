"""Print markdown tables from 01_Results/sample_size/summary.json.

Usage:
	uv run python scripts/sample_size_report.py > 01_Results/sample_size/tables.md
"""

from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def f(x, nd=2):
	return "-" if x is None else f"{x:.{nd}f}"


def rng_cell(v: dict, nd=2) -> str:
	if not v or not v.get("n"):
		return "계산 불가"
	return f"{v['mean']:.{nd}f} ({v['p025']:.{nd}f}~{v['p975']:.{nd}f})"


def width(v: dict) -> str:
	if not v or not v.get("n"):
		return "-"
	return f"±{(v['p975'] - v['p025']) / 2:.3f}"


def main() -> None:
	s = json.loads((ROOT / "01_Results" / "sample_size" / "summary.json").read_text(encoding="utf-8"))
	base = s["scenarios"]["base"]
	p8 = base["periods"]["8"]
	ref = p8["reference"]
	print("## 기본 시나리오, 8주\n")
	print("모집단 참고값(평가용 사용자 2,000명):", {k: (round(v, 3) if isinstance(v, float) else v) for k, v in ref.items()}, "\n")
	print("| 사용자 수 | 걷기 루틴 답이 있는 사용자 | 걷기 답변 | 점수 낸 Y 답 | 활용 판정 일치도 | 흔들림 | AUC | 흔들림 | 활용 가능 비율(운동 전체) | 흔들림 |")
	print("|---:|---:|---:|---:|---|---|---|---|---|---|")
	for n, v in p8["per_n"].items():
		print(
			f"| {n} | {v['users_with_walk_answer']['mean']:.0f} | {v['walk_answers']['mean']:.0f} | {v['scored_y_answers']['mean']:.0f} | "
			f"{rng_cell(v['use_agreement'])} | {width(v['use_agreement'])} | {rng_cell(v['auc_rule'])} | {width(v['auc_rule'])} | "
			f"{rng_cell(v['usable_rate_exercise'], 3)} | {width(v['usable_rate_exercise'])} |"
		)
	print("\n| 사용자 수 | 일치도 0.85 이상 나올 확률 | AUC 0.60 이상 나올 확률 | 활용 가능 0.10 이상 나올 확률 | 셋 다 | 임계값 찾음 | 찾은 임계값 | 새 사용자에서 Y 정확도 | 학습형 모델 AUC(새 사용자) |")
	print("|---:|---:|---:|---:|---:|---:|---|---|---|")
	for n, v in p8["per_n"].items():
		print(
			f"| {n} | {v['pass_agreement']['mean']:.2f} | {v['pass_auc_060']['mean']:.2f} | {v['pass_usable']['mean']:.2f} | {v['pass_all']['mean']:.2f} | "
			f"{v['cutoff_found']['mean']:.2f} | {rng_cell(v['cutoff'])} | {rng_cell(v['hold_precision'])} | {rng_cell(v['auc_logistic_hold'])} |"
		)
	print("\n규칙 AUC(새 사용자 전체):", f(p8["per_n"]["50"]["auc_rule_hold"]["mean"], 3))
	print("학습형 모델 비교(개발 4,000명 학습 → 새 사용자):", {k: round(v, 3) for k, v in p8["ablation"].items()})
	print("걷기 루틴을 한 번도 받지 않은 사용자 비율:", f(base["zero_walk_share_users"], 3))
	t90 = ROOT / "01_Results" / "sample_size" / "summary_target090.json"
	if t90.exists():
		s9 = json.loads(t90.read_text(encoding="utf-8"))["scenarios"]["base"]["periods"]["8"]
		print("\n### 목표 0.90으로 임계값을 정할 때\n")
		print("모집단 임계값:", s9["reference"].get("reference_cutoff"), "남는 비율:", f(s9["reference"].get("reference_cutoff_coverage"), 3))
		print("| 사용자 수 | 임계값 찾음 | 찾은 임계값 | 새 사용자에서 Y 정확도 | 새 사용자에서 남는 비율 |")
		print("|---:|---:|---|---|---|")
		for n, v in s9["per_n"].items():
			print(f"| {n} | {v['cutoff_found']['mean']:.2f} | {rng_cell(v['cutoff'])} | {rng_cell(v['hold_precision'], 3)} | {rng_cell(v['hold_coverage'])} |")
	print("\n## 기간별(기본 시나리오)\n")
	print("| 기간 | 사용자 수 | 걷기 답변 | 점수 낸 Y 답 | 활용 판정 일치도 | AUC | 학습형 AUC |")
	print("|---|---:|---:|---:|---|---|---|")
	for weeks, pv in base["periods"].items():
		for n in ("100", "200"):
			v = pv["per_n"][n]
			print(
				f"| {weeks}주 | {n} | {v['walk_answers']['mean']:.0f} | {v['scored_y_answers']['mean']:.0f} | "
				f"{rng_cell(v['use_agreement'])} | {rng_cell(v['auc_rule'])} | {rng_cell(v['auc_logistic_hold'])} |"
			)
	print("\n## 시나리오별(8주)\n")
	print("| 시나리오 | 참고 일치도 | 참고 AUC | 참고 활용 가능 | 점수 대상 비율 | N=100 일치도 | N=200 일치도 | N=100 AUC | N=200 AUC |")
	print("|---|---|---|---|---|---|---|---|---|")
	for name, sc in s["scenarios"].items():
		pv = sc["periods"]["8"]
		r = pv["reference"]
		print(
			f"| {name} | {f(r['use_agreement'], 3)} | {f(r['auc_rule'], 3)} | {f(r['usable_rate_exercise'], 3)} | {f(r['scored_rate'], 3)} | "
			f"{rng_cell(pv['per_n']['100']['use_agreement'])} | {rng_cell(pv['per_n']['200']['use_agreement'])} | "
			f"{rng_cell(pv['per_n']['100']['auc_rule'])} | {rng_cell(pv['per_n']['200']['auc_rule'])} |"
		)
	print("\n## 성향별(기본, 8주)\n")
	for col, groups in p8["reference_groups"].items():
		print("모집단", col, {g: {k: round(v, 3) for k, v in x.items()} for g, x in groups.items()})
	print("\n| 사용자 수 | 그룹 | 걷기 답 있는 사용자 | 점수 낸 Y 답 | 활용 판정 일치도 |")
	print("|---:|---|---|---|---|")
	for n in ("100", "200", "300", "500"):
		gv = p8["per_n_groups"][n]
		names = sorted({k.rsplit(":", 1)[0] for k in gv})
		for g in names:
			print(f"| {n} | {g} | {rng_cell(gv[g + ':users'], 0)} | {rng_cell(gv[g + ':scored_y'], 0)} | {rng_cell(gv[g + ':use_agreement'])} |")
	print("\n홀드아웃 판정 사유:", p8["holdout_reasons"])
	q = base.get("quality")
	if q:
		print("\n## 수기 입력값 점검(12주 기록)\n")
		print("참고값:", {k: round(v, 3) for k, v in q["reference"].items()})
		keys = ("detect_digit_typo", "detect_decimal_shift", "detect_unit_slip", "detect_unit_user", "detect_swap_bp",
		        "detect_copied", "detect_fabricated", "false_flag_none")
		print("\n| 사용자 수 | " + " | ".join(keys) + " |")
		print("|---:|" + "---|" * len(keys))
		for n, v in q["per_n"].items():
			print(f"| {n} | " + " | ".join(rng_cell(v.get(k, {}), 3) for k in keys) + " |")
		print("\n| 사용자 수 | " + " | ".join(k.replace("detect_", "count_") for k in keys[:-1]) + " |")
		print("|---:|" + "---|" * (len(keys) - 1))
		for n, v in q["per_n"].items():
			print(f"| {n} | " + " | ".join(f"{v[k.replace('detect_', 'count_')]['mean']:.0f}" for k in keys[:-1]) + " |")
		pk = [k for k in q["reference"] if k.startswith("pattern_")]
		print("\n| 사용자 수 | " + " | ".join(pk) + " |")
		print("|---:|" + "---|" * len(pk))
		for n, v in q["per_n"].items():
			print(f"| {n} | " + " | ".join(rng_cell(v.get(k, {}), 2) for k in pk) + " |")


if __name__ == "__main__":
	main()
