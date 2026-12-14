"""VISTA re-grading of the SiBC routine types (exercise/sleep/stress/diet) under VISTA data:
manual weight / blood pressure / glucose + app steps (daily total or hourly). No other lifelog.

Grades (VISTA):
  A  direct  : the routine IS a measurement; that day's manual record confirms it
  B  steps   : walking-type behaviour; steps vs the user's own usual (weak, like SiBC exercise)
  T  trend   : outcome routine (lose weight, lower BP/glucose); weekly trend reference only, no daily verdict
  C  none    : no VISTA signal
  W          : flag for wellness information (C but useful as self-report)

Input : 00_Data/SiBC_루틴별_신뢰도평가_가능여부_운동수면스트레스식단_20261012.xlsx (sheets '루틴 유형별 판정', '질문별 분류')
Output: 01_Results/routines.json
Usage : python3 classify_routines.py   (run from this folder; needs openpyxl)
"""
import json, re, collections, openpyxl
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / '00_Data' / 'SiBC_루틴별_신뢰도평가_가능여부_운동수면스트레스식단_20261012.xlsx'

# type-level VISTA grade, VISTA evidence, note on hourly steps
VISTA = {
 'EX01': ('A', '그날 체중 수기 기록', '숫자 응답이면 기록값과 비교'),
 'EX02': ('B', '걸음수(본인 평소 대비)', '시간별 걸음이면 루틴 수행 시간대의 걸음으로 좁힘'),
 'EX03': ('B', '걸음수(본인 평소 대비)', '시간별 걸음이면 루틴 수행 시간대의 걸음으로 좁힘'),
 'EX04': ('B', '걸음수(본인 평소 대비, 계단 여부는 구분 불가)', '시간별 걸음이면 루틴 수행 시간대의 걸음으로 좁힘'),
 'EX13': ('B', '걸음수(걷기 외 운동이면 근거 약함)', '시간별 걸음이면 수행 시간대 단서가 있을 때만 좁힘'),
 'EX05': ('C', '없음(걸음 미집계, 활동 세션·심박 없음)', ''),
 'EX06': ('C', '없음(일부 동작만 걸음 집계 → 근거 없음 ≠ 안 함)', ''),
 'EX07': ('C', '없음(근력 운동은 걸음 변화 없음)', ''),
 'EX08': ('C', '없음(근력 운동은 걸음 변화 없음)', ''),
 'EX09': ('C', '없음', ''), 'EX10': ('C', '없음', ''), 'EX11': ('C', '없음(분 단위 활동 기록 없음)', '걷기 시간이면 시간별 걸음으로 일부 확인'),
 'EX12': ('W', '없음(주관 응답)', ''), 'EX99': ('C', '없음', ''),
 'SL17': ('B', '걸음수(낮 활동)', '시간별 걸음이면 오전·낮 걸음으로 좁힘'),
 'SL07': ('W', '없음(수면 기록 없음)', ''), 'SL08': ('W', '없음(주관 응답)', ''),
 'ST05': ('B', '걸음수(본인 평소 대비)', '시간별 걸음이면 응답 전 6시간 걸음으로 좁힘'),
 'ST16': ('A', '그날 혈압 수기 기록', ''),
 'ST01': ('W', '없음(주관 응답)', ''), 'ST02': ('W', '없음(주관 응답)', ''),
 'ST03': ('W', '없음(흡연 기록 없음)', ''), 'ST04': ('W', '없음(음주 기록 없음)', ''),
 'DT21': ('A', '그날 체중 수기 기록', ''), 'DT22': ('A', '그날 혈당 수기 기록', ''),
 'DT18': ('W', '없음(음주 기록 없음)', ''),
}
SLEEP_NOTE = '수면 기록 없음(워치 수면시간을 받으면 B 후보)'
DIET_NOTE = '식사 기록 없음(SiBC는 식사 기록으로 확인)'

TIME = re.compile(r'(아침|오전|점심|오후|저녁|밤|식후|식사 후|퇴근|출근|잠들기 전|취침 전|기상)')

def vista_of(dom, tid, sibc_grade):
    if tid in VISTA: return VISTA[tid]
    if dom == 'sleep': return ('C', '없음(' + SLEEP_NOTE + ')', '')
    if dom == 'diet': return ('C', '없음(' + DIET_NOTE + ')', '')
    return ('C', '없음', '')

def main():
    wb = openpyxl.load_workbook(SRC, read_only=True, data_only=True)
    rows = list(wb['루틴 유형별 판정'].iter_rows(values_only=True)); h = rows[0]
    ix = {k: h.index(k) for k in ['도메인', '유형ID', '루틴 유형', '평가 가능 등급', '필요/사용 evidence', '배정 수(최근 60일)', '답변 수(최근 60일)', '대표 질문']}
    types = []
    for r in rows[1:]:
        if r[0] is None: continue
        dom, tid = r[ix['도메인']], r[ix['유형ID']]
        g, ev, hourly = vista_of(dom, tid, r[ix['평가 가능 등급']])
        types.append(dict(domain=dom, tid=tid, name=r[ix['루틴 유형']], sibc_grade=r[ix['평가 가능 등급']], sibc_evidence=r[ix['필요/사용 evidence']],
                          vista_grade=g, vista_evidence=ev, hourly_note=hourly, assign60=int(r[ix['배정 수(최근 60일)']] or 0),
                          answer60=int(r[ix['답변 수(최근 60일)']] or 0), example=(r[ix['대표 질문']] or '')[:120]))
    # question level: time cue share for B types, outcome-type mentions anywhere
    q = list(wb['질문별 분류'].iter_rows(values_only=True))[1:]
    out_pat = re.compile(r'(체중|몸무게|살).{0,10}(줄|감량|빼|빠)|감량|혈압.{0,10}(낮추|떨어)|혈당.{0,10}(낮추|떨어|조절)')
    tgrade = {t['tid']: t['vista_grade'] for t in types}
    b_all = b_time = 0; outcome = collections.Counter(); outcome_ex = []
    for dom, tid, tn, g, text, a, ans, a60 in q:
        text = text or ''; a60 = a60 or 0
        if tgrade.get(tid) == 'B':
            b_all += a60; b_time += a60 if TIME.search(text) else 0
        if out_pat.search(text):
            outcome[dom] += a60
            if (a or 0) >= 5 and len(outcome_ex) < 8: outcome_ex.append(dict(domain=dom, tid=tid, q=text[:90], assign=a))
    # domain x grade share (recent 60 days, assignment weighted)
    dom_tot = collections.Counter(); dom_g = collections.Counter()
    for t in types:
        dom_tot[t['domain']] += t['assign60']; dom_g[(t['domain'], t['vista_grade'])] += t['assign60']
    share = {d: {g: dom_g[(d, g)] / dom_tot[d] for g in 'ABTCW'} for d in dom_tot}
    sibc_share = collections.Counter()
    for t in types: sibc_share[(t['domain'], t['sibc_grade'])] += t['assign60']
    sibc = {d: {g: sibc_share[(d, g)] / dom_tot[d] for g in 'ABC'} for d in dom_tot}
    res = dict(types=types, share=share, sibc_share=sibc, dom_total=dict(dom_tot), b_time_cue=b_time / max(b_all, 1), b_assign=b_all,
               outcome_assign60=dict(outcome), outcome_examples=outcome_ex,
               a_assign60={t['tid']: t['assign60'] for t in types if t['vista_grade'] == 'A'})
    json.dump(res, open(ROOT / '01_Results' / 'routines.json', 'w'), ensure_ascii=False, indent=1)
    for d in share: print(d, dom_tot[d], {g: round(v, 3) for g, v in share[d].items()}, 'SiBC', {g: round(v, 3) for g, v in sibc[d].items()})
    print('B time cue share', round(res['b_time_cue'], 3), 'A assign60', res['a_assign60'], 'outcome', dict(outcome))

if __name__ == '__main__':
    main()
