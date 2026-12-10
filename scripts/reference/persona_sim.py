"""Persona (virtual user) check of the VISTA routine-answer reliability rules. NOT real users.

Frame reused from VISTA_파일럿1_최소데이터_분석코드_20261117/persona_8w.py:
  8 weeks (56 days), manual recording habits (매일형 30%, 격일형 25%, 주3회형 20%, 주1-2회형 10%, 몰아서형 5%, 이탈형 10%),
  watch wear (꾸준 50%, 간헐 35%, 저조 15%), type-2 diabetes 30%, literature day-to-day variability.
Added for this review (assumptions, not measured):
  * glucose stored in mmol/L (China), diastolic BP, hourly steps profile
  * routine answers: answer rate 70%; honesty types 정직형 60% / 과다응답형 30% (false Y with p=0.5) / 일괄Y형 10% (always Y)
  * measurement routine: did-measure follows the manual habit; 10% of measurements never entered (forgot)
  * walking routine: per-user adherence U(0.3, 0.9); a walk adds steps inside a 3-hour routine window
      기본 가정: +1,000~3,500 steps, no substitution; 비관 가정: +500~1,500 steps and half of it offset by less walking elsewhere
  * input errors per manual record: large typo 3% (11/17 report), digit/decimal 1%, unit 1% (glucose mg/dL into mmol/L field,
    weight in 斤), SBP/DBP swap 1% of BP records; user-level behaviours: digit preference (BP rounded to 0/5) 15% of users,
    copy-forward (re-enter previous value, p=0.5) 10% of users, batch entry for 몰아서형
  * made-up record: on a false-Y day of a measurement routine, 과다응답형/일괄Y형 users enter a record anyway with
    p=0.3 (half an exact copy of the last value, half the last value with small noise), entered in the evening
Layer 1 (answer reliability, input assumed correct) and layer 2 (input quality flags) are scored separately.
Usage: python3 persona_sim.py [n_users]   (default 5000; also writes a 100-user sample for the workbook)
Outputs: 01_Results/sim_results.json, persona_sample.json
"""
import sys, json, numpy as np
from pathlib import Path

OUT = Path(__file__).resolve().parents[2] / '01_Results'

DAYS = 56
MAN_PATTERNS = [('매일형', 0.30), ('격일형', 0.25), ('주3회형', 0.20), ('주1-2회형', 0.10), ('몰아서형', 0.05), ('이탈형', 0.10)]
WEAR_PATTERNS = [('꾸준 착용형', 0.50, 0.90), ('간헐 착용형', 0.35, 0.55), ('저조 착용형', 0.15, 0.15)]
FAKE_P = 0.3
HONESTY = [('정직형', 0.60), ('과다응답형', 0.30), ('일괄Y형', 0.10)]
MGDL = 18.0
# input quality rule constants
RANGE = {'weight': (25.0, 250.0), 'sbp': (70, 250), 'dbp': (40, 150), 'glu': (1.5, 35.0)}
FLOOR = {'weight': 0.35, 'sbp': 8.6, 'dbp': 6.0, 'glu': 0.42}   # literature day-to-day SD (glucose 7.5 mg/dL -> mmol/L)
JUMP = {'weight': 2.0, 'sbp': 40.0, 'dbp': 25.0, 'glu': 2.8}     # fixed change limit before 5 accepted records (11/17 report, glucose /18)
ITEMS = ['weight', 'sbp', 'dbp', 'glu']


def lognorm(rng, cv):
    s2 = np.log(1 + cv ** 2); return rng.lognormal(-s2 / 2, np.sqrt(s2))


def manual_days(rng, pat):
    d = np.arange(DAYS)
    if pat == '매일형': keep = rng.random(DAYS) < 0.93
    elif pat == '격일형': keep = (d % 2 == rng.integers(2)) & (rng.random(DAYS) < 0.95)
    elif pat == '주3회형': keep = np.isin(d % 7, (0, 2, 4)) & (rng.random(DAYS) < 0.92)
    elif pat == '주1-2회형': keep = rng.random(DAYS) < 0.20
    elif pat == '몰아서형':
        keep = np.zeros(DAYS, bool)
        for s in rng.choice(DAYS - 3, size=DAYS // 14, replace=False): keep[s:s + 3] = True
    else:
        stop = rng.integers(5, 11); keep = (d < stop) & (rng.random(DAYS) < 0.8)
    return keep


def hourly_profile(rng):
    """share of daily steps per hour (0-23): low at night, peaks morning/evening"""
    base = np.array([0.2, 0.1, 0.1, 0.1, 0.1, 0.3, 1.5, 4, 6, 5, 5, 5.5, 7, 6, 5, 5, 5.5, 6.5, 7, 6, 5, 3.5, 2, 0.8])
    return base * rng.lognormal(0, 0.25, 24)


# ---------------------------------------------------------------- data generation
def gen_user(rng, uid, scenario):
    pat = MAN_PATTERNS[rng.choice(6, p=[w for _, w in MAN_PATTERNS])][0]
    wi = rng.choice(3, p=[w for _, w, _ in WEAR_PATTERNS]); wear, _, wr = WEAR_PATTERNS[wi]
    hon = HONESTY[rng.choice(3, p=[w for _, w in HONESTY])][0]
    dm = rng.random() < 0.30
    digit_pref = rng.random() < 0.15; copy_fwd = rng.random() < 0.10
    u = dict(uid=uid, pattern=pat, wear=wear, honesty=hon, dm=dm, digit_pref=digit_pref, copy_fwd=copy_fwd)
    # baselines
    w0 = rng.normal(65, 10); s0 = rng.normal(125, 12); d0 = s0 * 0.64 + rng.normal(0, 5)
    g0 = rng.normal(140, 20) / MGDL if dm else rng.normal(96, 8) / MGDL
    gB, gW, gcv = ((12.8, 5.6, 0.40) if dm else (6.3, 4.0, 0.57))
    fw, fs, fg = lognorm(rng, 0.40), lognorm(rng, 0.36), lognorm(rng, gcv)
    steps0 = max(2500, rng.normal(7000, 2000)); prof = hourly_profile(rng)
    recs = []  # manual records
    meas = {}
    for item in ('weight', 'bp', 'glu'):
        meas[item] = manual_days(rng, pat)
    forget = {it: rng.random(DAYS) < 0.10 for it in meas}
    batch_entry = pat == '몰아서형'
    prev = {}
    for d in range(DAYS):
        for item in ('weight', 'bp', 'glu'):
            if not meas[item][d] or forget[item][d]: continue
            slots = ['아침', '저녁'] if item == 'bp' else (['공복'] if item == 'glu' else ['아침'])
            dayeff = {'weight': rng.normal(0, 0.33 * fw), 'bp': rng.normal(0, 5.7 * fs), 'glu': rng.normal(0, gB * fg / MGDL)}[item]
            for slot in slots:
                hour = {'아침': 7, '저녁': 21, '공복': 7}[slot] + rng.uniform(0, 1.5)
                t_meas = d * 24 + hour
                t_entry = t_meas + rng.exponential(0.2)
                if batch_entry: t_entry = (d // 3 * 3 + 2) * 24 + 22 + rng.uniform(0, 0.1)  # entered together at the end of a 3-day burst
                if item == 'weight':
                    vals = {'weight': w0 + dayeff + rng.normal(0, 0.10 * fw)}
                elif item == 'glu':
                    vals = {'glu': g0 + dayeff + rng.normal(0, gW * fg / MGDL)}
                else:
                    e = rng.normal(0, 6.4 * fs); vals = {'sbp': s0 + dayeff + e, 'dbp': d0 + 0.6 * (dayeff + e) + rng.normal(0, 3)}
                err = ''
                # user-level behaviours
                if copy_fwd and item in prev and rng.random() < 0.5:
                    vals = dict(prev[item]); err = 'copy'
                if item == 'bp' and digit_pref and err == '':
                    vals = {k: 5 * round(v / 5) for k, v in vals.items()}; err = 'digitpref'
                # record-level errors (mutually exclusive)
                r = rng.random()
                if err in ('', 'digitpref'):
                    if r < 0.03:
                        k = list(vals)[0] if item != 'bp' else ('sbp' if rng.random() < 0.5 else 'dbp')
                        lo, hi = {'weight': (3, 10), 'sbp': (25, 60), 'dbp': (15, 40), 'glu': (50 / MGDL, 150 / MGDL)}[k]
                        vals[k] = vals[k] + rng.uniform(lo, hi) * rng.choice([-1, 1]); err = 'typo'
                    elif r < 0.04:
                        k = list(vals)[0] if item != 'bp' else 'sbp'
                        vals[k] = vals[k] * (10 if rng.random() < 0.5 else 0.1); err = 'digit'
                    elif r < 0.05 and item != 'bp':
                        k = list(vals)[0]; vals[k] = vals[k] * (2.0 if item == 'weight' else MGDL); err = 'unit'
                    elif r < 0.06 and item == 'bp':
                        vals = {'sbp': vals['dbp'], 'dbp': vals['sbp']}; err = 'swap'
                rnd = {'weight': 1, 'sbp': 0, 'dbp': 0, 'glu': 1}
                vals = {k: round(float(v), rnd[k]) if rnd[k] else int(round(v)) for k, v in vals.items()}
                if err != 'copy': prev[item] = dict(vals)
                recs.append(dict(uid=uid, day=d, item=item, slot=slot, t_meas=round(t_meas, 2), t_entry=round(t_entry, 2), err=err, **vals))
    # steps: daily total and hourly
    adh = rng.uniform(0.3, 0.9)
    walk_true = rng.random(DAYS) < adh
    wearing = rng.random(DAYS) < wr
    win = (18, 21)  # routine window: evening walk
    hourly = np.zeros((DAYS, 24)); add_lo, add_hi, subst = (1000, 3500, 0.0) if scenario == 'base' else (500, 1500, 0.5)
    for d in range(DAYS):
        tot = steps0 * lognorm(rng, 0.30)
        p = prof * rng.lognormal(0, 0.35, 24); p = p / p.sum()
        h = tot * p
        if walk_true[d]:
            add = rng.uniform(add_lo, add_hi)
            hh = rng.integers(win[0], win[1]); h[hh] += add * 0.7; h[min(hh + 1, 23)] += add * 0.3
            if subst > 0:  # walked less elsewhere
                other = np.ones(24, bool); other[win[0]:win[1] + 1] = False
                h[other] = np.maximum(0, h[other] - add * subst * h[other] / h[other].sum())
        hourly[d] = h
    # answers
    ans = []
    for d in range(DAYS):
        for rt in ('M_weight', 'M_bp', 'M_glu', 'W_walk'):
            if rng.random() >= 0.70: continue
            if rt.startswith('M'):
                it = rt[2:]; did = bool(meas[it][d])
            else:
                did = bool(walk_true[d])
            if hon == '정직형': a = 'Y' if did else 'N'
            elif hon == '과다응답형': a = 'Y' if did or rng.random() < 0.5 else 'N'
            else: a = 'Y'
            fake = False
            if rt.startswith('M') and a == 'Y' and not did and hon != '정직형' and rng.random() < FAKE_P:
                last = [r for r in recs if r['item'] == it and r['day'] < d]
                if last:
                    lv = {k: last[-1][k] for k in (['sbp', 'dbp'] if it == 'bp' else [it])}
                    if rng.random() >= 0.5:
                        lv = {k: (round(v + rng.normal(0, 0.3), 1) if k == 'weight' else round(v + rng.normal(0, 0.3), 1) if k == 'glu'
                                  else int(5 * round((v + rng.normal(0, 5)) / 5))) for k, v in lv.items()}
                    recs.append(dict(uid=uid, day=d, item=it, slot='저녁', t_meas=round(d * 24 + 21 + rng.uniform(0, 1), 2),
                                     t_entry=round(d * 24 + 21.2 + rng.uniform(0, 1), 2), err='fake', **lv))
                    fake = True
            ans.append(dict(uid=uid, day=d, routine=rt, did=did, answer=a, fake=fake))
    u.update(adh=round(float(adh), 2), steps0=round(float(steps0)), w0=round(float(w0), 1), s0=round(float(s0)), d0=round(float(d0)), g0=round(float(g0), 1))
    return u, recs, hourly, wearing, ans


# ---------------------------------------------------------------- layer 2: input quality
def quality_flags(recs):
    """Flag each record. Uses only earlier accepted records of the same user and item (what the app can do at entry).
    Returns list of (flag, reason) aligned with recs; pattern flags are user level (returned separately)."""
    out = [None] * len(recs)
    hist = {k: [] for k in ITEMS}; cnt = {k: 0 for k in ITEMS}; last_bad = {k: None for k in ITEMS}
    order = sorted(range(len(recs)), key=lambda i: recs[i]['t_meas'])
    for i in order:
        r = recs[i]; reasons = []
        keys = ['sbp', 'dbp'] if r['item'] == 'bp' else [r['item']]
        if r['item'] == 'bp' and r['sbp'] <= r['dbp']: reasons.append('일관성(수축기≤이완기)')
        for k in keys:
            v = float(r[k]); lo, hi = RANGE[k]; h = hist[k][-7:]
            med = float(np.median(h)) if h else None
            ratio = v / med if med else None
            # unit / digit checks (need history, or out of range)
            if k == 'glu' and (v > hi or (ratio and 14 <= ratio <= 22)) and lo <= v / MGDL <= hi:
                reasons.append('단위 의심(mg/dL 입력)'); continue
            if k == 'weight' and ratio and 1.85 <= ratio <= 2.15:
                reasons.append('단위 의심(斤 입력)'); continue
            if ratio and (8 <= ratio <= 12 or 0.08 <= ratio <= 0.125):
                reasons.append('자릿수 의심'); continue
            if v < lo or v > hi:
                reasons.append('범위 밖'); continue
            if med is not None:
                if cnt[k] >= 5:
                    mad = float(np.median(np.abs(np.array(h) - med)))
                    lim = 4.0 * max(1.4826 * mad, FLOOR[k])
                else:
                    lim = JUMP[k]
                if abs(v - med) > lim:
                    if last_bad[k] is not None and abs(v - last_bad[k]) <= lim / 2:
                        hist[k] = []; cnt[k] = 0  # two agreeing out-of-line values -> real shift, accept
                    else:
                        reasons.append('본인 이력 대비 이상')
        flagged = bool(reasons)
        for k in keys:
            if flagged: last_bad[k] = float(r[k])
            else:
                hist[k].append(float(r[k])); cnt[k] += 1; last_bad[k] = None
        out[i] = (flagged, ';'.join(reasons))
    return out


def pattern_flags(recs):
    """User-level recording-pattern flags (need >= 10 readings)."""
    from scipy.stats import binomtest
    f = {}
    bp = [r for r in recs if r['item'] == 'bp']
    vals = [r['sbp'] for r in bp] + [r['dbp'] for r in bp]
    f['끝자리 0·5 치우침'] = len(vals) >= 10 and binomtest(sum(v % 5 == 0 for v in vals), len(vals), 0.2, alternative='greater').pvalue < 0.001
    run = best = 0; prev = None
    for r in sorted(recs, key=lambda r: r['t_meas']):
        if r['item'] != 'bp': continue
        cur = (r['sbp'], r['dbp']); run = run + 1 if cur == prev else 1; best = max(best, run); prev = cur
    wrun = 0; wb = 0; wp = None
    for r in sorted(recs, key=lambda r: r['t_meas']):
        if r['item'] != 'weight': continue
        wrun = wrun + 1 if r['weight'] == wp else 1; wb = max(wb, wrun); wp = r['weight']
    f['같은 값 반복'] = best >= 3 or wb >= 4
    ent = sorted(recs, key=lambda r: r['t_entry'])
    batch = False
    for i in range(len(ent)):
        days = {r['day'] for r in ent[i:] if r['t_entry'] - ent[i]['t_entry'] <= 0.25}
        if len(days) >= 3: batch = True; break
    f['몰아 입력(여러 날을 한 번에)'] = batch
    return f


# ---------------------------------------------------------------- layer 1: answer reliability
def judge_answers(ans, recs, hourly, wearing, pf):
    have = {}; badrec = {}
    for r in recs:
        have[(r['item'], r['day'])] = True
        if r.get('flag'): badrec[(r['item'], r['day'])] = True
    user_pat = pf.get('같은 값 반복') or pf.get('몰아 입력(여러 날을 한 번에)')
    day_tot = hourly.sum(1); win = hourly[:, 18:22].sum(1)
    out = []
    for a in ans:
        d = a['day']
        if a['routine'].startswith('M'):
            rec = have.get((a['routine'][2:], d), False)
            key = (a['routine'][2:], d)
            if a['answer'] == 'Y':
                if not rec: lab, sig = 'recheck', 'Y인데 기록 없음'
                elif badrec.get(key): lab, sig = 'use_with_caution', 'Y·기록 있음, 입력값 의심'
                elif user_pat: lab, sig = 'use_with_caution', 'Y·기록 있음, 기록 패턴 의심'
                else: lab, sig = 'use', '기록 있음'
            else: lab, sig = ('recheck', 'N인데 기록 있음') if rec else ('use', 'N, 기록 없음(일치)')
            out.append(dict(a, label_daily=lab, label_hourly=lab, signal=sig, score_daily=float(rec), score_hourly=float(rec)))
            continue
        if not wearing[d]:
            out.append(dict(a, label_daily='context_only', label_hourly='context_only', signal='착용 부족', score_daily=np.nan, score_hourly=np.nan)); continue
        past = [x for x in range(max(0, d - 28), d) if wearing[x]]
        if len(past) < 5:
            out.append(dict(a, label_daily='context_only', label_hourly='context_only', signal='기준선 부족', score_daily=np.nan, score_hourly=np.nan)); continue
        pd_ = float(np.mean(day_tot[past] < day_tot[d])); ph = float(np.mean(win[past] < win[d]))
        res = dict(a, score_daily=pd_, score_hourly=ph, signal=f'하루 {day_tot[d]:.0f}보·시간대 {win[d]:.0f}보')
        for key, p, extra in (('label_daily', pd_, True), ('label_hourly', ph, win[d] >= 800)):
            if a['answer'] == 'N': res[key] = 'context_only'
            elif p >= 0.6 and extra: res[key] = 'use_with_caution'
            elif p <= 0.3: res[key] = 'recheck'
            else: res[key] = 'context_only'
        out.append(res)
    return out


def auc(pos, neg):
    pos = np.asarray(pos, float); neg = np.asarray(neg, float)
    pos = pos[~np.isnan(pos)]; neg = neg[~np.isnan(neg)]
    if len(pos) == 0 or len(neg) == 0: return None
    allv = np.concatenate([pos, neg]); from scipy.stats import rankdata
    rk = rankdata(allv); return float((rk[:len(pos)].sum() - len(pos) * (len(pos) + 1) / 2) / (len(pos) * len(neg)))


def run(n, scenario, seed, keep_sample=0):
    rng = np.random.default_rng(seed)
    J = []; Q = []; users = []; P = []; sample = dict(users=[], recs=[], answers=[], steps=[])
    for k in range(n):
        uid = f'VISTA-R{k + 1:04d}'
        u, recs, hourly, wearing, ans = gen_user(rng, uid, scenario)
        qf = quality_flags(recs)
        for r, (fl, why) in zip(recs, qf): r['flag'] = fl; r['why'] = why
        pf = pattern_flags(recs); u.update({'pf_' + k2: v for k2, v in pf.items()})
        j = judge_answers(ans, recs, hourly, wearing, pf)
        for x in j: x['honesty'] = u['honesty']; x['pattern'] = u['pattern']; x['wear'] = u['wear']
        J += j; Q += recs; users.append(u)
        if k < keep_sample:
            sample['users'].append(u); sample['recs'] += recs; sample['answers'] += j
            for d in range(56): sample['steps'].append(dict(uid=uid, day=d, wearing=bool(wearing[d]), total=int(hourly[d].sum()), window_18_21=int(hourly[d, 18:22].sum())))
    return users, Q, J, sample


def summarize(users, Q, J):
    R = {}
    # layer 2: record level
    errs = ['typo', 'digit', 'unit', 'swap', 'fake']
    R['quality'] = {}
    for e in errs:
        rs = [q for q in Q if q['err'] == e]
        R['quality'][e] = dict(n=len(rs), detected=sum(q['flag'] for q in rs) / max(len(rs), 1))
    clean = [q for q in Q if q['err'] in ('', 'digitpref')]
    R['quality']['clean'] = dict(n=len(clean), false_flag=sum(q['flag'] for q in clean) / len(clean))
    for it in ('weight', 'bp', 'glu'):
        c = [q for q in clean if q['item'] == it]; R['quality']['clean_' + it] = sum(q['flag'] for q in c) / max(len(c), 1)
        for e in errs:
            rs = [q for q in Q if q['err'] == e and q['item'] == it]
            if rs: R['quality'][f'{e}_{it}'] = dict(n=len(rs), detected=sum(q['flag'] for q in rs) / len(rs))
    # first-records (no history) unit errors
    byu = {}
    for q in Q: byu.setdefault((q['uid'], q['item']), []).append(q)
    first_unit = [qs[i] for qs in byu.values() for i in range(min(3, len(qs))) if qs[i]['err'] == 'unit']
    R['quality']['unit_first3'] = dict(n=len(first_unit), detected=sum(q['flag'] for q in first_unit) / max(len(first_unit), 1))
    users_clean = {}
    for q in clean: users_clean.setdefault(q['uid'], []).append(q['flag'])
    R['quality']['users_any_false'] = float(np.mean([any(v) for v in users_clean.values()]))
    # user level pattern flags
    def rate(cond, key):
        g = [u for u in users if cond(u)]; return dict(n=len(g), flagged=float(np.mean([u['pf_' + key] for u in g])) if g else None)
    bpn = lambda u: u['pattern'] in ('매일형', '격일형', '주3회형')
    R['pattern'] = {
        'digitpref_sens': rate(lambda u: u['digit_pref'] and bpn(u), '끝자리 0·5 치우침'),
        'digitpref_fp': rate(lambda u: not u['digit_pref'] and bpn(u), '끝자리 0·5 치우침'),
        'copy_sens': rate(lambda u: u['copy_fwd'] and bpn(u), '같은 값 반복'),
        'copy_fp': rate(lambda u: not u['copy_fwd'] and not u['digit_pref'] and bpn(u), '같은 값 반복'),
        'copy_fp_digitpref': rate(lambda u: not u['copy_fwd'] and u['digit_pref'] and bpn(u), '같은 값 반복'),
        'batch_sens': rate(lambda u: u['pattern'] == '몰아서형', '몰아 입력(여러 날을 한 번에)'),
        'batch_fp': rate(lambda u: u['pattern'] != '몰아서형', '몰아 입력(여러 날을 한 번에)'),
    }
    # layer 1
    L = {}
    for kind in ('M', 'W'):
        js = [j for j in J if j['routine'][0] == kind]
        Y = [j for j in js if j['answer'] == 'Y']
        for fmt in ('daily', 'hourly'):
            lab = 'label_' + fmt
            d = {}
            d['answers'] = len(js); d['Y'] = len(Y)
            for l in ('use', 'use_with_caution', 'recheck', 'context_only'):
                d['share_Y_' + l] = sum(j[lab] == l for j in Y) / max(len(Y), 1)
            pos_lab = 'use' if kind == 'M' else 'use_with_caution'
            acc = [j for j in Y if j[lab] == pos_lab]
            d['precision_pos'] = sum(j['did'] for j in acc) / max(len(acc), 1)
            fy = [j for j in Y if not j['did']]; ty = [j for j in Y if j['did']]
            d['falseY_share'] = len(fy) / max(len(Y), 1)
            d['falseY_caught'] = sum(j[lab] == 'recheck' for j in fy) / max(len(fy), 1)
            d['trueY_recheck'] = sum(j[lab] == 'recheck' for j in ty) / max(len(ty), 1)
            d['trueY_pos'] = sum(j[lab] == pos_lab for j in ty) / max(len(ty), 1)
            d['falseY_not_pos'] = sum(j[lab] != pos_lab for j in fy) / max(len(fy), 1)
            if kind == 'M':
                fk = [j for j in fy if j.get('fake')]
                d['falseY_fake_share'] = len(fk) / max(len(fy), 1)
                d['fake_n'] = len(fk)
                d['fake_label'] = {l: sum(j[lab] == l for j in fk) / max(len(fk), 1) for l in ('use', 'use_with_caution', 'recheck')}
                d['trueY_caution'] = sum(j[lab] == 'use_with_caution' for j in ty) / max(len(ty), 1)
            sc = 'score_' + fmt
            d['auc_truth'] = auc([j[sc] for j in js if j['did']], [j[sc] for j in js if not j['did']])
            d['auc_answer'] = auc([j[sc] for j in js if j['answer'] == 'Y'], [j[sc] for j in js if j['answer'] == 'N'])
            d['by_honesty'] = {}
            for h in ('정직형', '과다응답형', '일괄Y형'):
                Yh = [j for j in Y if j['honesty'] == h]; fyh = [j for j in Yh if not j['did']]
                acc_h = [j for j in Yh if j[lab] == pos_lab]
                d['by_honesty'][h] = dict(Y=len(Yh), falseY_share=len(fyh) / max(len(Yh), 1),
                                          falseY_caught=sum(j[lab] == 'recheck' for j in fyh) / max(len(fyh), 1),
                                          precision_pos=sum(j['did'] for j in acc_h) / max(len(acc_h), 1))
            L[f'{kind}_{fmt}'] = d
    # per-user: share of 'recheck' among Y (to spot habitual over-reporters)
    per = {}
    for j in J:
        if j['routine'][0] == 'M' and j['answer'] == 'Y': per.setdefault(j['uid'], []).append(j['label_daily'] == 'recheck')
    hon = {u['uid']: u['honesty'] for u in users}
    R['user_recheck'] = {h: float(np.mean([np.mean(v) for k, v in per.items() if hon[k] == h and len(v) >= 10])) for h in ('정직형', '과다응답형', '일괄Y형')}
    hi = [k for k, v in per.items() if len(v) >= 10 and np.mean(v) >= 0.4]
    R['user_recheck_ge40'] = dict(n=len(hi), share_not_honest=float(np.mean([hon[k] != '정직형' for k in hi])) if hi else None,
                                  share_of_honest_flagged=float(np.mean([np.mean(v) >= 0.4 for k, v in per.items() if hon[k] == '정직형' and len(v) >= 10])))
    R['layer1'] = L
    return R


if __name__ == '__main__':
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 5000
    res = {}
    for sc, seed in (('base', 20261210), ('pessimistic', 20261211)):
        users, Q, J, sample = run(n, sc, seed, keep_sample=100 if sc == 'base' else 0)
        res[sc] = summarize(users, Q, J)
        if sc == 'base':
            json.dump(sample, open(OUT / 'persona_sample.json', 'w'), ensure_ascii=False, default=lambda o: None if isinstance(o, float) and np.isnan(o) else (bool(o) if isinstance(o, np.bool_) else float(o)))
        print(sc, json.dumps(res[sc], ensure_ascii=False, indent=1, default=float)[:6000])
    res['n_users'] = n
    json.dump(res, open(OUT / 'sim_results.json', 'w'), ensure_ascii=False, indent=1, default=float)
