"""Routine source loading and behavior-type classification.

The source file is an export of routine activity rows without a header row.
Only the columns listed in ``COL`` are read. User keys in the source are never
copied into outputs: the catalog keeps routine content only, and the
assignment profile keeps aggregate counts only.
"""

from __future__ import annotations

import csv
import json
import re
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

csv.field_size_limit(sys.maxsize)

# Column positions in the header-less source export.
COL = {
	"activity_id": 0,
	"user_key": 2,
	"activity_date": 3,
	"domain": 4,
	"title": 5,
	"payload": 6,
	"priority": 11,
	"answer_form": 12,
	"time_slot": 15,
	"window_start_utc": 27,
	"window_end_utc": 28,
	"category": 22,
}

TARGET_DOMAINS = ("exercise", "diet", "sleep")

# Behavior types that steps can show (scored when the domain is enabled).
STEP_VERIFIABLE = ("walk", "stairs", "aerobic_steps")

_TEST_TITLE = re.compile(r"^\[(UI|꼬리질문)|QA |검증용")
_RULES: list[tuple[str, re.Pattern[str]]] = [
	("measure", re.compile(r"(체중|몸무게|혈압|혈당)\s*(측정|재기|재고|기록하기)")),
	("app_check", re.compile(r"활동 기록 앱")),
	("breathing", re.compile(r"호흡|呼吸|폐활량")),
	("stairs", re.compile(r"계단")),
	("aerobic_steps", re.compile(r"조깅|달리기|러닝|뛰기|줄넘기|등산|점프 잭|제자리 걷기")),
	("walk", re.compile(r"걷기|걷고|산책|속보|걸음|[0-9][0-9,]{2,}\s?보(?!충)|만 ?보|[Ww]alk")),
	("aerobic_other", re.compile(r"유산소|[Aa]erobic|자전거|페달링|수영|에어로빅|서킷|중등도 운동")),
	(
		"strength",
		re.compile(
			r"스쿼트|런지|플랭크|푸시업|팔굽혀|벽 밀기|근력|저항|덤벨|아령|밴드|데드리프트|의자.*일어|일어나 앉기|"
			r"앉았다 일어서기|다리 들기|벽 기대|[Ww]all|[Ss]quat|[Ss]trength|[Rr]esistance|深蹲|근골격계|하중|"
			r"[Ww]eight-[Bb]earing"
		),
	),
	("balance", re.compile(r"균형|한 ?발|외발|[Bb]alance|平衡|타이 타블렛")),
	("stretching", re.compile(r"스트레칭|요가|瑜伽|고개|목 |어깨|턱 |가슴 펴기|체조|돌리기|기울이기")),
]


_MEASURE_ITEMS = (("weight", re.compile(r"체중|몸무게")), ("bp", re.compile(r"혈압")), ("glucose", re.compile(r"혈당")))


def measure_item(title: str, question: str = "") -> str | None:
	"""Manual-record item a measurement routine asks about (weight / bp / glucose).

	The title decides first, then the question. None when no item or more than
	one item is named, so the routine cannot be matched to one kind of record.
	"""
	for text in (title, question):
		found = {name for name, pattern in _MEASURE_ITEMS if pattern.search(text or "")}
		if len(found) == 1:
			return found.pop()
		if found:
			return None
	return None


def classify_behavior(title: str, core_action: str = "", domain: str = "exercise") -> str:
	"""Return the behavior type for a routine from its title and core action.

	The title decides first; the core action is used only when the title has no
	match. Rules are ordered so that a walking routine with a body-weight word
	(for example weight-bearing walking) stays ``walk``. Outside the exercise
	domain only step-verifiable and measurement types are kept; anything else
	is ``other`` (for example a balanced diet is not a balance exercise).
	"""
	if _TEST_TITLE.search(title):
		return "test_row"
	for text in (title, core_action):
		for name, pattern in _RULES:
			if pattern.search(text):
				if domain != "exercise" and name not in STEP_VERIFIABLE + ("measure",):
					return "other"
				return name
	return "other"


def _parse_utc(text: str) -> datetime | None:
	if not text or text == "null":
		return None
	return datetime.strptime(text[:19], "%Y-%m-%d %H:%M:%S")


def _form_signature(form_text: str) -> tuple[str, list[str]]:
	"""Return (question, input keys) of an answer form."""
	try:
		form = json.loads(form_text)
	except (TypeError, ValueError):
		return "", []
	if not isinstance(form, dict):
		return "", []
	keys: list[str] = []
	for block in form.get("body", []):
		kind = block.get("kind")
		if kind == "select":
			keys.append("select_yn")
		else:
			for option in block.get("props", {}).get("options", []) or []:
				if isinstance(option, dict) and option.get("value"):
					keys.append(f"{kind}:{option['value']}")
	return form.get("question", "") or "", keys


@dataclass
class CatalogRow:
	routine_id: str
	domain: str
	title: str
	question: str
	behavior_type: str
	time_slot: str
	duration_minutes: int | None
	window_minutes: int | None
	answer_inputs: str
	n_source_rows: int = 0
	window_start_hours: list[float] = field(default_factory=list)


def load_routine_rows(path: Path) -> list[list[str]]:
	"""Read routine-category rows of the target domains."""
	with path.open(encoding="utf-8-sig", newline="") as handle:
		return [
			row
			for row in csv.reader(handle)
			if row[COL["category"]] == "routine" and row[COL["domain"]] in TARGET_DOMAINS
		]


def build_catalog(rows: list[list[str]], utc_offset_hours: int = 9) -> tuple[list[CatalogRow], dict]:
	"""Build the routine catalog and an aggregate assignment profile.

	``utc_offset_hours`` is the source operating offset used to turn the
	window start into a local clock hour; the source rows are in Asia/Seoul.
	The profile holds aggregate counts only (no user keys).
	"""
	catalog: dict[tuple, CatalogRow] = {}
	per_user_day: dict[str, dict[str, Counter]] = defaultdict(lambda: defaultdict(Counter))
	excluded = Counter()
	for row in rows:
		title = row[COL["title"]].strip()
		payload = json.loads(row[COL["payload"]]) if row[COL["payload"]] not in ("", "null") else {}
		behavior = classify_behavior(title, payload.get("core_action") or "", row[COL["domain"]])
		if behavior == "test_row":
			excluded["test_row"] += 1
			continue
		question, inputs = _form_signature(row[COL["answer_form"]])
		start = _parse_utc(row[COL["window_start_utc"]])
		end = _parse_utc(row[COL["window_end_utc"]])
		window_minutes = int((end - start).total_seconds() // 60) if start and end else None
		duration = payload.get("duration_minutes")
		dur_key = int(duration) if isinstance(duration, (int, float)) else None
		# assignments that differ in window length or duration stay separate templates
		key = (row[COL["domain"]], title, question, behavior, window_minutes, dur_key)
		item = catalog.get(key)
		if item is None:
			item = CatalogRow(
				routine_id=f"VR{len(catalog) + 1:04d}",
				domain=row[COL["domain"]],
				title=title,
				question=question,
				behavior_type=behavior,
				time_slot=row[COL["time_slot"]],
				duration_minutes=dur_key,
				window_minutes=window_minutes,
				answer_inputs="|".join(inputs),
			)
			catalog[key] = item
		item.n_source_rows += 1
		if start is not None:
			item.window_start_hours.append(round((start.hour + start.minute / 60 + utc_offset_hours) % 24, 3))
		group = row[COL["domain"]] + (":step" if behavior in STEP_VERIFIABLE else ":other")
		per_user_day[row[COL["user_key"]]][row[COL["activity_date"]]][group] += 1

	groups = ("exercise:step", "exercise:other", "diet:other", "sleep:other")
	day_counts = {g: Counter() for g in groups}
	walk_share: list[float] = []
	for days in per_user_day.values():
		for counter in days.values():
			for g in groups:
				day_counts[g][counter[g]] += 1
		if len(days) >= 7:
			walk_share.append(round(sum(1 for c in days.values() if c["exercise:step"] > 0) / len(days), 4))
	profile = {
		"n_users": len(per_user_day),
		"n_user_days": sum(len(d) for d in per_user_day.values()),
		"excluded_rows": dict(excluded),
		"per_user_day_count": {g: {str(k): v for k, v in sorted(c.items())} for g, c in day_counts.items()},
		"walk_day_share_per_user": sorted(walk_share),
		"walk_day_share_note": "users with 7 or more routine days; share of their days with a step-verifiable routine",
	}
	return list(catalog.values()), profile
