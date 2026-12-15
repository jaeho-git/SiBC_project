#!/usr/bin/env python3
"""Independent synthetic users; no model code, thresholds, or outputs are consulted."""
import argparse
import csv
import hashlib
import json
import math
import re
import random
import shutil
import statistics
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CATALOG = Path('/private/tmp/claude-1793131424/s/066206336531/scratchpad/indep/routine_catalog.csv')
START = datetime(2026, 3, 2, tzinfo=timezone(timedelta(hours=8)))
DAYS = 56
WALK = {'walk', 'stairs', 'aerobic_steps'}
SCENARIOS = ['ind_core', 'ind_partial', 'ind_active_liar', 'ind_irregular',
             'ind_sparse_late', 'ind_low_active', 'ind_phone_left']
SEEDS = dict(zip(SCENARIOS, [260302, 260303, 260304, 260305, 260306, 260307, 260308]))
MIX = dict(zip(SCENARIOS, [(0.70, .22, .08), (.55, .35, .10), (.55, .35, .10),
                         (.65, .25, .10), (.70, .22, .08), (.72, .20, .08), (.70, .22, .08)]))
STYLES = ['honest', 'over_report', 'always_yes']
HEADERS = {
    'users': 'user_id,timezone,enrolled_at,step_source,step_granularity',
    'routine_answers': 'routine_activity_id,user_id,routine_code,domain,assigned_date,delivered_at,window_start_at,window_end_at,answered_at,answer_value,answer_raw',
    'step_snapshots': 'user_id,date,captured_at,cumulative_steps,source,synced_at',
    'manual_records': 'record_id,user_id,item,measured_at,entered_at,value_1,value_2,pulse,unit,glucose_context,input_method,edited_yn,updated_at,synced_at',
    'persona_truth': 'routine_activity_id,did_true,answer_behavior,recorded_walk_steps',
    'persona_manual_truth': 'record_id,injected_error,true_value_1,true_value_2',
    'persona_users': 'user_id,scenario,answer_type,app_open_type,phone_carry_type,shift_worker,baseline_steps,cadence_spm,daily_audit_json,walking_sessions_json',
}


class RandomSource(random.Random):
    """Small stdlib sampler: no dependency installation or environmental inputs."""
    def normal(self, mean, sd):
        return self.gauss(mean, sd)

    def lognormal(self, mean, sd):
        return self.lognormvariate(mean, sd)

    def integers(self, low, high=None):
        return self.randrange(low) if high is None else self.randrange(low, high)

    def choice(self, values, p=None):
        return self.choices(values, weights=p, k=1)[0] if p is not None else super().choice(values)

    def poisson(self, mean):
        product, n = 1.0, 0
        threshold = math.exp(-mean)
        while product > threshold:
            product *= self.random()
            n += 1
        return n-1


def dump(path, obj):
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2, sort_keys=True) + '\n', encoding='utf-8')


def read_csv(path):
    with path.open(encoding='utf-8', newline='') as f:
        reader = csv.reader(f)
        header = next(reader)
        assert len(header) == len(set(header)), ('Duplicate CSV header', path)
        if path.stem in HEADERS:
            assert header == HEADERS[path.stem].split(','), ('CSV column order', path)
        rows = []
        for values in reader:
            assert len(values) == len(header), ('CSV row width', path)
            rows.append(dict(zip(header, values)))
        return rows


def stamp(seconds):
    return (START + timedelta(seconds=int(seconds))).isoformat()


def seconds(value):
    return int((datetime.fromisoformat(value) - START).total_seconds())


def quota(n, shares):
    counts = [int(n * x) for x in shares]
    for i in range(n - sum(counts)):
        counts[i % len(counts)] += 1
    return counts


def requirement(r):
    text = r['title'] + ' ' + r['question_text']
    m = re.search(r'([\d,]+)\s*(?:보|걸음|steps)', text, flags=re.I)
    if m:
        return 'steps', int(m[1].replace(',', '')), 'text_step_goal'
    if r['duration_minutes']:
        return 'minutes', int(r['duration_minutes']), 'duration_minutes'
    m = re.search(r'(\d+)\s*(?:분|minutes)', text, flags=re.I)
    if m:
        return 'minutes', int(m[1]), 'text_minutes'
    return 'minutes', 15, 'assumed_15_minutes'


def declared(scenario, n, seed, catalog):
    limits = {
        'ind_core': {'reference_dataset': True},
        'ind_partial': {'partial_false_walking_Y_share_min': .75},
        'ind_active_liar': {'over_report_false_Y_top30_share_min': .70},
        'ind_irregular': {'shift_worker_share_min': .40, 'daily_step_sd_ratio_to_core_min': 1.5,
                          'daily_step_adjacent_difference_ratio_to_core_min': 1.5},
        'ind_sparse_late': {'users_mean_opens_le1_share_min': .65, 'snapshot_delay_ge3h_share_min': .40,
                            'next_day_answer_ratio_to_core_min': 2.0},
        'ind_low_active': {'mean_actual_daily_steps_ratio_to_core_max': .60,
                           'mean_cadence_ratio_to_core_max': .80},
        'ind_phone_left': {'true_walking_phone_left_share_min': .55},
    }
    return {
        'scenario': scenario, 'seed': seed, 'users': n, 'days': DAYS,
        'start': START.isoformat(), 'end_exclusive': stamp(DAYS * 86400),
        'catalog_sha256': hashlib.sha256(catalog.read_bytes()).hexdigest(),
        'answer_style_target_shares': dict(zip(STYLES, MIX[scenario])),
        'answer_style_declared_counts': dict(zip(STYLES, quota(n, MIX[scenario]))),
        'difference_contract': limits[scenario],
        'section5_minimum': dict(zip(['true_walking_Y', 'false_walking_Y', 'users_with_walking_answers'],
                                   [1500, 300, 200] if scenario == 'ind_core' else [400, 100, 60])),
        'assumptions': {
            'background_steps_mean_before_personal_effect': 1200 if scenario == 'ind_low_active' else 5000,
            'personal_lognormal_sigma': .25, 'daily_lognormal_sigma': 1.0 if scenario == 'ind_irregular' else .28,
            'daily_background_clip': [100, 45000], 'background_phone_fraction': .90,
            'cadence_mean_spm': 65 if scenario == 'ind_low_active' else 100,
            'cadence_user_sd_spm': 6, 'cadence_clip_spm': [45, 125],
            'assignments_per_day': 1 if scenario == 'ind_sparse_late' else 2,
            'domain_weights': {'exercise': .55, 'diet': .25, 'sleep': .20},
            'walking_fraction_within_exercise': .65,
            'maximum_walking_assignments_per_day': 1,
            'walking_selection_note': '0.65 per exercise opportunity until one walking assignment is selected; later exercise uses nonwalking pool.',
            'response_probability': .55 if scenario == 'ind_sparse_late' else .85,
            'next_day_response_probability': .48 if scenario == 'ind_sparse_late' else .12,
            'late_answer_day_choices': [1, 2, 3], 'late_answer_day_weights': [.75, .20, .05],
            'walking_state_full_short_outside_none': [.52, .32, .13, .03] if scenario == 'ind_partial' else [.60, .12, .08, .20],
            'full_requirement_fraction_uniform': [.85, 1.20], 'short_requirement_fraction_uniform': [.15, .65],
            'nonwalking_completion_probability': .68, 'over_report_false_yes_probability': .65,
            'active_liar_over_report_false_yes_top30_other': [.96, .04],
            'phone_left_probability': .65 if scenario == 'ind_phone_left' else .10,
            'shift_worker_share': .40 if scenario == 'ind_irregular' else .10,
            'weekly_shift_rotation_minutes': [0, 360, 720],
            'spontaneous_open_poisson_mean': .10 if scenario == 'ind_sparse_late' else 1.40,
            'manual_daily_probability': .12 if scenario == 'ind_sparse_late' else .32,
            'snapshot_delayed_probability': .48 if scenario == 'ind_sparse_late' else .04,
            'snapshot_delay_hours_uniform': [3, 72], 'ordinary_sync_delay_seconds_uniform': [0, 120],
            'window_slot_start_hours': {'morning': 8, 'afternoon': 14, 'night': 21, 'null': 17},
            'window_start_jitter_minutes_uniform': [-20, 20],
            'walk_start_fraction_inside_window_uniform': [0, .70],
            'outside_start_minutes_after_window': 20,
            'no_window_walk_start_hour': 17, 'no_window_walk_start_jitter_minutes': [0, 119],
            'spontaneous_open_active_day_minutes': [30, 929],
            'background_activity_hours': 16, 'background_half_hour_slots': 32,
            'active_day_start_hour': 6, 'same_day_answer_minutes_after_22h': [0, 59],
            'late_answer_hour': 9, 'late_answer_jitter_minutes': [0, 119],
            'manual_measure_minutes_after_07h': [0, 59], 'manual_entry_delay_minutes': [1, 30],
            'manual_item_weights': {'weight': .40, 'bp': .35, 'glucose': .25},
            'manual_device_sync_share': .15, 'manual_missing_measurement_time_share': .04,
            'weight_personal_mean_sd_kg': [68, 11], 'weight_clip_kg': [40, 110], 'weight_daily_sd_kg': .35,
            'bp_personal_mean_sd': [125, 12], 'bp_daily_systolic_sd': 5,
            'bp_diastolic_mean_sd': [78, 5], 'pulse_mean_sd_clip': [72, 7, 45, 110],
            'glucose_personal_mean_sd': [5.8, .8], 'glucose_personal_min': 3.8,
            'glucose_daily_sd': .4, 'glucose_daily_min': 2.8,
            'weight_jin_share': .35, 'glucose_mgdl_share': .12, 'glucose_mgdl_factor': 18,
            'manual_error_probability_if_manual': .10,
            'manual_error_choices_weight_glucose': ['digit_typo', 'decimal_shift', 'unit_slip', 'unit_user', 'copied', 'fabricated'],
            'manual_error_choices_bp': ['digit_typo', 'decimal_shift', 'swap_bp', 'copied', 'fabricated'],
            'manual_error_choice_weights': 'uniform; copied unavailable without previous same-item value',
            'digit_typo_addition': 20, 'decimal_shift_multiplier': 10,
            'fabricated_multipliers_uniform': [.75, 1.30],
            'manual_edits': 0, 'walking_undefined_minutes_fallback': 15,
            'walking_did_true_fraction': .80,
        },
        'measurement_definitions': {
            'daily_steps': 'Actual full-day physical background plus routine sessions, including phone-left walks; audit in persona_users.',
            'daily_variability': 'Mean across users of population SD over 56 actual daily totals; adjacent absolute difference also reported.',
            'top30': 'Highest ceil(56*0.30)=17 actual daily totals per user, ties resolved by day index.',
            'partial_false': 'False walking Y with positive routine session below 80% of requirement, or starting outside its window.',
            'delay': 'synced_at - captured_at >= 3 hours; capture/input inside interval, arrival may be after interval.',
            'answer_styles': 'User-level quotas; row-level answer_behavior identifies the actual response mechanism.',
        },
        'format_concerns': [
            'Catalog copied byte-for-byte; literal time_slot=null and any test-like titles are preserved.',
            'No stairs entries exist in supplied catalog; no routines invented.',
            'Six walks lack a numeric requirement; explicit 15-minute simulation assumption is used without editing catalog.',
            'Truth extra audit columns are only in persona_users, whose extension is allowed by the format.',
        ],
    }


def make_rows(scenario, n, seed, folder, catalog):
    rng = RandomSource(seed)
    config = json.loads((folder / 'declared_stats.json').read_text())
    a = config['assumptions']
    routines = read_csv(catalog)
    pools = {
        'walk': [r for r in routines if r['behavior_type'] in WALK],
        'exercise': [r for r in routines if r['domain'] == 'exercise' and r['behavior_type'] not in WALK],
        'diet': [r for r in routines if r['domain'] == 'diet'],
        'sleep': [r for r in routines if r['domain'] == 'sleep'],
    }
    styles = [style for style, count in zip(STYLES, quota(n, MIX[scenario])) for _ in range(count)]
    rng.shuffle(styles)
    shifts = [i < math.ceil(n * a['shift_worker_share']) for i in range(n)]
    rng.shuffle(shifts)
    files = {name: (folder / (name + '.csv')).open('w', encoding='utf-8', newline='') for name in HEADERS}
    writers = {name: csv.writer(f) for name, f in files.items()}
    for name, header in HEADERS.items():
        writers[name].writerow(header.split(','))
    shutil.copyfile(catalog, folder / 'routine_catalog.csv')
    ra_id = mr_id = 0
    try:
        for u in range(n):
            uid = f'IU{u+1:06d}'
            style = str(styles[u])
            shift = bool(shifts[u])
            cadence = round(min(125, max(45, rng.normal(a['cadence_mean_spm'], 6))), 3)
            baseline = a['background_steps_mean_before_personal_effect'] * rng.lognormal(-.25**2 / 2, .25)
            sigma = a['daily_lognormal_sigma']
            background = [int(min(45000, max(100, baseline * rng.lognormal(-sigma**2/2, sigma)))) for _ in range(DAYS)]
            actual = background.copy()
            # Each entry is (start minute of day, duration minutes, physical steps, phone steps).
            sessions = [[] for _ in range(DAYS)]
            assignments = []
            audit_sessions = []
            for day in range(DAYS):
                rotation = a['weekly_shift_rotation_minutes'][(day // 7) % 3] if shift else 0
                walk_assigned = False
                for _ in range(a['assignments_per_day']):
                    domain = str(rng.choice(['exercise', 'diet', 'sleep'], p=[.55, .25, .20]))
                    pool = 'walk' if domain == 'exercise' and rng.random() < .65 and not walk_assigned else domain
                    walk_assigned = walk_assigned or pool == 'walk'
                    r = pools[pool][int(rng.integers(len(pools[pool])))]
                    ra_id += 1
                    rid = f'IRA{ra_id:09d}'
                    window = int(r['window_minutes']) if r['window_minutes'] else 0
                    ws = a['window_slot_start_hours'].get(r['time_slot'], 17) * 60 + int(rng.integers(-20, 21))
                    we = ws + window
                    entry = {'id': rid, 'r': r, 'day': day, 'ws': ws, 'we': we, 'window': window}
                    if pool == 'walk':
                        kind, target, source = requirement(r)
                        state = str(rng.choice(['full', 'short', 'outside', 'none'], p=a['walking_state_full_short_outside_none']))
                        fraction = rng.uniform(.85, 1.20) if state in ('full', 'outside') else rng.uniform(.15, .65) if state == 'short' else 0
                        if state == 'outside' and not window:
                            fraction = rng.uniform(.15, .65)
                        duration = fraction * target if kind == 'minutes' else fraction * target / cadence
                        start = ws + rng.uniform(0, .70) * window if window else 17*60 + int(rng.integers(120))
                        if state == 'outside' and window:
                            start = we + 20
                        if not window and shift:
                            start = (start + rotation) % 1440
                        duration = min(duration, 1440 - start)
                        physical = int(round(duration * cadence))
                        carry = rng.random() >= a['phone_left_probability']
                        recorded = physical if carry else 0
                        actual[day] += physical
                        if duration:
                            sessions[day].append((float(start), float(duration), physical, recorded))
                        entry.update(kind=kind, target=target, source=source, duration=float(duration),
                                     start=float(start), physical=physical, recorded=recorded, carry=bool(carry))
                    else:
                        entry['did'] = bool(rng.random() < .68)
                    assignments.append(entry)
            top_days = set(sorted(range(DAYS), key=lambda d: (int(actual[d]), d))[-math.ceil(DAYS * .30):])
            opens = [[] for _ in range(DAYS)]
            daily = []
            for day in range(DAYS):
                rotation = a['weekly_shift_rotation_minutes'][(day // 7) % 3] if shift else 0
                for _ in range(int(rng.poisson(a['spontaneous_open_poisson_mean']))):
                    opens[day].append(int(((6*60 + rotation + rng.integers(30, 930)) % 1440) * 60))
                daily.append({'date': (START + timedelta(days=day)).date().isoformat(),
                              'actual_steps': int(actual[day]), 'background_steps': int(background[day]),
                              'activity_start_minute': (360 + rotation) % 1440, 'opens': 0})
            for e in assignments:
                day, r, rid = e['day'], e['r'], e['id']
                walking = r['behavior_type'] in WALK
                if walking:
                    amount = actual[day] if e['kind'] == 'steps' else e['duration']
                    did = bool(amount >= .8 * e['target'] and (not e['window'] or e['ws'] <= e['start'] < e['we']))
                    partial = bool(not did and e['physical'] > 0 and (amount < .8 * e['target'] or e['window'] and not e['ws'] <= e['start'] < e['we']))
                    audit_sessions.append({'routine_activity_id': rid, 'day': day, 'start_minute': e['start'],
                                           'duration_minutes': e['duration'], 'physical_steps': e['physical'],
                                           'phone_carried': e['carry'], 'requirement_kind': e['kind'],
                                           'requirement_value': e['target'], 'requirement_source': e['source'],
                                           'partial': partial})
                else:
                    did = e['did']
                answered = ''
                value = behavior = raw = ''
                if rng.random() < a['response_probability']:
                    lag = int(rng.choice([1, 2, 3], p=[.75, .20, .05])) if rng.random() < a['next_day_response_probability'] else 0
                    answer_day = day + lag
                    minute = 9*60 + int(rng.integers(120)) if lag else 22*60 + int(rng.integers(60))
                    # Respond only after the day's activity has finished, including late shift sessions.
                    if not lag:
                        minute = max(minute, math.ceil(max((s[0] + s[1] for s in sessions[day]), default=0)))
                    answer_second = answer_day*86400 + minute*60
                    if answer_second < DAYS*86400:
                        answered = stamp(answer_second)
                        value = 'Y' if did else 'N'
                        behavior = 'honest'
                        if style == 'always_yes':
                            value, behavior = 'Y', 'always_yes'
                        elif style == 'over_report' and not did:
                            p = (.96 if day in top_days else .04) if scenario == 'ind_active_liar' else .65
                            if rng.random() < p:
                                value, behavior = 'Y', 'over_report'
                        raw = json.dumps({'answer': value}, separators=(',', ':'))
                        od, sec = divmod(answer_second, 86400)
                        opens[od].append(sec)
                base = day*86400
                writers['routine_answers'].writerow([rid, uid, r['routine_code'], r['domain'], daily[day]['date'],
                    stamp(base+6*3600), stamp(base+e['ws']*60) if e['window'] else '',
                    stamp(base+e['we']*60) if e['window'] else '', answered, value, raw])
                writers['persona_truth'].writerow([rid, 'Y' if did else 'N', behavior, e['recorded'] if walking else ''])
            weight = min(110, max(40, rng.normal(68, 11)))
            bp_mean = rng.normal(125, 12)
            glucose = max(3.8, rng.normal(5.8, .8))
            previous = {}
            for day in range(DAYS):
                if rng.random() >= a['manual_daily_probability']:
                    continue
                mr_id += 1
                mid = f'IMR{mr_id:09d}'
                item = str(rng.choice(['weight', 'bp', 'glucose'], p=[.40, .35, .25]))
                measured = day*86400 + (7*60 + int(rng.integers(60)))*60
                entered = measured + int(rng.integers(1, 31))*60
                v2 = pulse = context = ''
                if item == 'weight':
                    unit = '斤' if rng.random() < .35 else 'kg'
                    v1 = round((weight + rng.normal(0, .35)) * (2 if unit == '斤' else 1), 1)
                elif item == 'bp':
                    unit = 'mmHg'
                    v1, v2 = round(bp_mean + rng.normal(0, 5)), round(rng.normal(78, 5))
                    pulse = min(110, max(45, round(rng.normal(72, 7))))
                else:
                    unit, context = ('mg/dL' if rng.random() < .12 else 'mmol/L'), 'fasting'
                    v1 = round(max(2.8, glucose + rng.normal(0, .4)) * (18 if unit == 'mg/dL' else 1), 1)
                true1, true2 = v1, v2
                method = 'device_sync' if rng.random() < .15 else 'manual'
                error = ''
                if method == 'manual' and rng.random() < .10:
                    choices = list(a['manual_error_choices_bp' if item == 'bp' else 'manual_error_choices_weight_glucose'])
                    if (item, unit) not in previous:
                        choices.remove('copied')
                    error = str(rng.choice(choices))
                    if error == 'digit_typo': v1 += 20
                    elif error == 'decimal_shift': v1 *= 10
                    elif error in ('unit_slip', 'unit_user'):
                        factor = 2 if item == 'weight' else 18
                        if error == 'unit_slip':
                            v1 = round(v1 * factor if unit in ('kg', 'mmol/L') else v1 / factor, 1)
                        else:
                            unit = {'kg': '斤', '斤': 'kg', 'mmol/L': 'mg/dL', 'mg/dL': 'mmol/L'}[unit]
                            # Truth is expressed in the exported unit, as an error-free entry would be.
                            true1 = round(true1 * factor if unit in ('斤', 'mg/dL') else true1 / factor, 1)
                    elif error == 'swap_bp': v1, v2 = v2, v1
                    elif error == 'copied': v1, v2 = previous[item, unit]
                    elif error == 'fabricated':
                        v1 = round(v1 * rng.uniform(.75, 1.30), 1)
                        if v1 == true1: v1 += 1
                previous[item, unit] = (v1, v2)
                writers['manual_records'].writerow([mid, uid, item, '' if rng.random() < .04 else stamp(measured), stamp(entered),
                    v1, v2, pulse, unit, context, method, 'N', '', stamp(entered + int(rng.integers(121)))])
                writers['persona_manual_truth'].writerow([mid, error, true1, true2])
                opens[day].append(entered-day*86400)
            for day in range(DAYS):
                # Smooth half-hour background distribution over waking hours; shift wraps at midnight.
                rotation = a['weekly_shift_rotation_minutes'][(day // 7) % 3] if shift else 0
                bg_slots = sorted(((360 + rotation + j*30) % 1440, j) for j in range(32))
                # Fixed total split into slots; integer remainder assigned chronologically.
                bg_phone = int(background[day] * .90)
                quotient, remainder = divmod(bg_phone, 32)
                for sec in sorted(opens[day]):
                    minute = sec/60
                    count = sum((quotient + (j < remainder)) * min(1, max(0, (minute-t)/30)) for j, (t, _) in enumerate(bg_slots))
                    for start, duration, _, recorded in sessions[day]:
                        count += recorded * min(1, max(0, (minute-start)/duration))
                    delay = int(rng.uniform(3*3600, 72*3600)) if rng.random() < a['snapshot_delayed_probability'] else int(rng.integers(121))
                    captured = day*86400 + sec
                    writers['step_snapshots'].writerow([uid, daily[day]['date'], stamp(captured), int(count), 'phone', stamp(captured+delay)])
                daily[day]['opens'] = len(opens[day])
                daily[day]['phone_daily_steps'] = bg_phone + sum(s[3] for s in sessions[day])
            writers['users'].writerow([uid, 'Asia/Shanghai', stamp(-7*86400 + 8*3600), 'phone', 'snapshot'])
            writers['persona_users'].writerow([uid, scenario, style, 'sparse' if scenario == 'ind_sparse_late' else 'regular',
                'often_left' if scenario == 'ind_phone_left' else 'usually_carried', 'Y' if shift else 'N', round(baseline, 3), cadence,
                json.dumps(daily, separators=(',', ':')), json.dumps(audit_sessions, separators=(',', ':'))])
    finally:
        for f in files.values(): f.close()


def measure(folder):
    """Only exported rows are used here; no generator counters or model outcomes."""
    people = read_csv(folder / 'persona_users.csv')
    users = {p['user_id']: p for p in people}
    input_users = read_csv(folder / 'users.csv')
    assert len(input_users) == len(people) == len(users)
    assert {r['user_id'] for r in input_users} == set(users)
    assert all(r['timezone'] == 'Asia/Shanghai' and r['step_source'] == 'phone'
               and r['step_granularity'] == 'snapshot' for r in input_users)
    catalog = {r['routine_code']: r for r in read_csv(folder / 'routine_catalog.csv')}
    truth = {r['routine_activity_id']: r for r in read_csv(folder / 'persona_truth.csv')}
    answers = read_csv(folder / 'routine_answers.csv')
    snapshots = read_csv(folder / 'step_snapshots.csv')
    manual = read_csv(folder / 'manual_records.csv')
    mt = read_csv(folder / 'persona_manual_truth.csv')
    sessions = {}
    daily = {}
    top = {}
    for p in people:
        uid = p['user_id']
        daily[uid] = json.loads(p['daily_audit_json'])
        top[uid] = set(sorted(range(DAYS), key=lambda d: (daily[uid][d]['actual_steps'], d))[-17:])
        sessions.update({s['routine_activity_id']: s for s in json.loads(p['walking_sessions_json'])})
    counts = Counter()
    domain, behavior, answered_domain, values, mechanisms = (Counter() for _ in range(5))
    walking_users = set()
    answer_events, manual_events, snapshot_events = Counter(), Counter(), Counter()
    over_false = over_top = partial_false = true_phone_left = true_walk = 0
    opens_by_user = Counter()
    previous = {}
    for r in snapshots:
        uid, capture = r['user_id'], r['captured_at']
        t, sync = seconds(capture), seconds(r['synced_at'])
        assert 0 <= t < DAYS*86400 and sync >= t and r['date'] == capture[:10]
        assert capture.endswith('+08:00') and r['synced_at'].endswith('+08:00')
        key = (uid, r['date'])
        last_t, last_steps = previous.get(key, (-1, -1))
        steps = int(r['cumulative_steps'])
        assert t >= last_t and steps >= last_steps and steps <= 10**9
        previous[key] = (t, steps)
        snapshot_events[uid, capture] += 1
        opens_by_user[uid] += 1
        counts['delayed_snapshots'] += sync-t >= 3*3600
    for r in answers:
        rid, uid = r['routine_activity_id'], r['user_id']
        tr, cat = truth[rid], catalog[r['routine_code']]
        walking = cat['behavior_type'] in WALK
        domain[r['domain']] += 1
        behavior[cat['behavior_type']] += 1
        counts['walking_assignments'] += walking
        assert r['domain'] == cat['domain']
        day = (datetime.fromisoformat(r['assigned_date']).date() - START.date()).days
        assert 0 <= day < DAYS
        if cat['window_minutes']:
            assert seconds(r['window_end_at']) - seconds(r['window_start_at']) == int(cat['window_minutes'])*60
        else:
            assert not r['window_start_at'] and not r['window_end_at']
        if walking:
            s = sessions[rid]
            kind, target, source = requirement(cat)
            assert (s['requirement_kind'], s['requirement_value'], s['requirement_source']) == (kind, target, source)
            assert s['day'] == day and 0 <= s['start_minute'] < 1440
            assert 0 <= s['duration_minutes'] <= 1440-s['start_minute']
            amount = daily[uid][day]['actual_steps'] if s['requirement_kind'] == 'steps' else s['duration_minutes']
            start = day*86400 + s['start_minute']*60
            inside = not r['window_start_at'] or seconds(r['window_start_at']) <= start < seconds(r['window_end_at'])
            expected = amount >= .8*s['requirement_value'] and inside
            partial_expected = not expected and s['physical_steps'] > 0 and (amount < .8*s['requirement_value'] or not inside)
            assert s['partial'] == partial_expected
            assert tr['did_true'] == ('Y' if expected else 'N')
            assert int(tr['recorded_walk_steps']) == (s['physical_steps'] if s['phone_carried'] else 0)
            true_walk += expected
            true_phone_left += expected and not s['phone_carried']
        if not r['answered_at']:
            assert r['answer_value'] == tr['answer_behavior'] == r['answer_raw'] == ''
            values['unanswered'] += 1
            continue
        assert 0 <= seconds(r['answered_at']) < DAYS*86400
        assert r['answered_at'].endswith('+08:00')
        answer_events[uid, r['answered_at']] += 1
        values[r['answer_value']] += 1
        mechanisms[tr['answer_behavior']] += 1
        answered_domain[r['domain']] += 1
        counts['next_day_answers'] += r['answered_at'][:10] > r['assigned_date']
        if walking:
            walking_users.add(uid)
            counts['walking_answers'] += 1
            if r['answer_value'] == 'Y':
                true = tr['did_true'] == 'Y'
                counts['true_walking_Y' if true else 'false_walking_Y'] += 1
                if not true:
                    partial_false += s['partial']
                    if users[uid]['answer_type'] == 'over_report':
                        over_false += 1
                        over_top += day in top[uid]
    assert len(truth) == len(answers) == len({r['routine_activity_id'] for r in answers})
    assert len(mt) == len(manual) == len({r['record_id'] for r in manual})
    for r in manual:
        manual_events[r['user_id'], r['entered_at']] += 1
        assert 0 <= seconds(r['entered_at']) < DAYS*86400
        assert seconds(r['synced_at']) >= seconds(r['entered_at'])
        assert not r['measured_at'] or seconds(r['measured_at']) <= seconds(r['entered_at'])
    for key, n in (answer_events + manual_events).items():
        assert snapshot_events[key] >= n, ('Missing input-open snapshot', key)
    assert sum(x['opens'] for ds in daily.values() for x in ds) == len(snapshots)
    # Reconstruct every snapshot from physical sessions and background audit, independently.
    # Build direct session index without assuming global assignment-id ordering.
    session_index = {}
    for r in answers:
        s = sessions.get(r['routine_activity_id'])
        if s:
            session_index.setdefault((r['user_id'], s['day']), []).append(s)
    for uid, days in daily.items():
        for day, ds in enumerate(days):
            walks = session_index.get((uid, day), [])
            assert ds['actual_steps'] == ds['background_steps'] + sum(s['physical_steps'] for s in walks)
            assert ds['phone_daily_steps'] == int(ds['background_steps']*.9) + sum(s['physical_steps'] for s in walks if s['phone_carried'])
    for r in snapshots:
        uid = r['user_id']
        sec = seconds(r['captured_at'])
        day, sec = divmod(sec, 86400)
        ds = daily[uid][day]
        starts = sorted((ds['activity_start_minute'] + j*30) % 1440 for j in range(32))
        q, rem = divmod(int(ds['background_steps']*.9), 32)
        total = sum((q+(j<rem))*min(1, max(0, (sec/60-t)/30)) for j, t in enumerate(starts))
        for s in session_index.get((uid, day), []):
            if s['duration_minutes'] and s['phone_carried']:
                total += s['physical_steps']*min(1, max(0, (sec/60-s['start_minute'])/s['duration_minutes']))
        assert int(total) == int(r['cumulative_steps'])
    arrays = [[d['actual_steps'] for d in daily[p['user_id']]] for p in people]
    ratio = lambda x, y: x/y if y else 0.0
    n = len(people)
    m = {
        'users': n, 'rows': {'routine_answers': len(answers), 'step_snapshots': len(snapshots), 'manual_records': len(manual)},
        'section5_counts': {'true_walking_Y': counts['true_walking_Y'], 'false_walking_Y': counts['false_walking_Y'],
                            'users_with_walking_answers': len(walking_users)},
        'answer_style_counts': dict(Counter(p['answer_type'] for p in people)),
        'answer_style_shares': {k: v/n for k, v in Counter(p['answer_type'] for p in people).items()},
        'answer_behavior_counts': dict(mechanisms),
        'assignment_composition': {'domain_counts': dict(domain), 'behavior_type_counts': dict(behavior),
            'domain_shares': {k: v/len(answers) for k,v in domain.items()},
            'behavior_type_shares': {k:v/len(answers) for k,v in behavior.items()},
            'walking_share': counts['walking_assignments']/len(answers)},
        'answer_composition': {'counts': dict(values), 'answered_domain_counts': dict(answered_domain),
            'response_rate': (values['Y']+values['N'])/len(answers),
            'Y_share_among_answered': ratio(values['Y'], values['Y']+values['N']),
            'walking_share_among_answered_exercise': ratio(counts['walking_answers'], answered_domain['exercise'])},
        'partial_false_walking_Y_share': ratio(partial_false, counts['false_walking_Y']),
        'partial_false_walking_Y_count': partial_false,
        'over_report_false_Y_top30_share': ratio(over_top, over_false),
        'over_report_false_Y_count': over_false, 'over_report_false_Y_top30_count': over_top,
        'shift_worker_share': sum(p['shift_worker']=='Y' for p in people)/n,
        'mean_actual_daily_steps': statistics.mean(v for x in arrays for v in x),
        'mean_phone_daily_steps': statistics.mean(d['phone_daily_steps'] for ds in daily.values() for d in ds),
        'daily_step_sd': statistics.mean(statistics.pstdev(x) for x in arrays),
        'daily_step_adjacent_difference': statistics.mean(statistics.mean(abs(v-u) for u,v in zip(x,x[1:])) for x in arrays),
        'mean_cadence': statistics.mean(float(p['cadence_spm']) for p in people),
        'users_mean_opens_le1_share': sum(opens_by_user[p['user_id']] <= DAYS for p in people)/n,
        'mean_opens_per_user_day': len(snapshots)/(n*DAYS),
        'snapshot_delay_ge3h_share': ratio(counts['delayed_snapshots'],len(snapshots)),
        'next_day_answer_share': ratio(counts['next_day_answers'], values['Y']+values['N']),
        'true_walking_phone_left_share': ratio(true_phone_left, true_walk),
        'true_walking_count': int(true_walk), 'true_walking_phone_left_count': int(true_phone_left),
        'manual_error_counts': dict(Counter(r['injected_error'] or 'none' for r in mt)),
        'verification': {'csv_and_time_checks': 'passed', 'truth_recomputed': 'passed',
                         'every_answer_and_manual_has_snapshot': 'passed', 'snapshot_values_reconstructed': 'passed'},
    }
    return m


def verify(folder, m, core):
    dec = json.loads((folder / 'declared_stats.json').read_text())
    for key in ['daily_step_sd', 'daily_step_adjacent_difference', 'mean_actual_daily_steps', 'mean_cadence']:
        m[key + '_ratio_to_core'] = m[key]/core[key]
    m['next_day_answer_ratio_to_core'] = m['next_day_answer_share']/core['next_day_answer_share']
    checks = {}
    for key, value in dec['difference_contract'].items():
        if key == 'reference_dataset':
            checks[key] = True
        elif key.endswith('_min'):
            checks[key] = m[key[:-4]] + 1e-12 >= value
        elif key.endswith('_max'):
            checks[key] = m[key[:-4]] <= value + 1e-12
    checks['answer_style_quota'] = m['answer_style_counts'] == dec['answer_style_declared_counts']
    checks['section5'] = all(m['section5_counts'][k] >= v for k,v in dec['section5_minimum'].items())
    m['declared_contract_checks'] = checks
    m['scenario'] = dec['scenario']
    m['seed'] = dec['seed']
    m['days'] = DAYS
    m['declared_vs_measured'] = {}
    for key, target in dec['difference_contract'].items():
        metric = key[:-4] if key.endswith(('_min', '_max')) else key
        m['declared_vs_measured'][key] = {'declared': target, 'measured': m.get(metric, True), 'passed': checks[key]}
    m['reference_core'] = {'seed': core.get('seed', SEEDS['ind_core']), 'users': core['users'],
                           'mean_actual_daily_steps': core['mean_actual_daily_steps'],
                           'next_day_answer_share': core['next_day_answer_share']}
    dump(folder / 'measured_stats.json', m)
    return all(checks.values())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--scenario', choices=SCENARIOS)
    mode.add_argument('--all', action='store_true')
    parser.add_argument('--users', type=int)
    parser.add_argument('--seed', type=int)
    parser.add_argument('--out', type=Path, help='Single scenario folder, or scenario-parent folder with --all')
    parser.add_argument('--catalog', type=Path, default=CATALOG)
    args = parser.parse_args()
    if args.users is not None and args.users < 1:
        parser.error('--users must be positive')
    if args.all and (args.users is not None or args.seed is not None):
        parser.error('--all uses fixed default seeds and user counts; use --scenario for overrides')
    scenarios = SCENARIOS if args.all else [args.scenario]
    base = args.out or ROOT/'00_Data'/'independent'
    plans = []
    for scenario in scenarios:
        folder = base/scenario if args.all or args.out is None else base
        folder = folder.resolve()
        if not folder.is_relative_to(ROOT):
            parser.error(f'Output must remain under {ROOT}')
        n = max(args.users or 0, 1000 if scenario == 'ind_core' else 300)
        seed = args.seed if args.seed is not None else SEEDS[scenario]
        folder.mkdir(parents=True, exist_ok=True)
        # All contracts are written before ANY data row for an --all run.
        dump(folder/'declared_stats.json', declared(scenario,n,seed,args.catalog))
        plans.append((scenario,n,seed,folder))
    measured = {}
    for scenario,n,seed,folder in plans:
        while True:
            make_rows(scenario,n,seed,folder,args.catalog)
            m = measure(folder)
            dec = json.loads((folder/'declared_stats.json').read_text())
            if all(m['section5_counts'][k] >= v for k,v in dec['section5_minimum'].items()):
                break
            n = math.ceil(n*1.25)
            dump(folder/'declared_stats.json', declared(scenario,n,seed,args.catalog))
        measured[scenario] = m
        print(f'{scenario}: seed={seed} users={n} samples={m["section5_counts"]}', flush=True)
    if 'ind_core' in measured:
        core = measured['ind_core']
    else:
        core_folder = ROOT/'00_Data'/'independent'/'ind_core'
        core_path = core_folder/'measured_stats.json'
        core_dec = core_folder/'declared_stats.json'
        catalog_hash = hashlib.sha256(args.catalog.read_bytes()).hexdigest()
        if not core_path.exists() or not core_dec.exists() or json.loads(core_dec.read_text())['catalog_sha256'] != catalog_hash:
            core_folder.mkdir(parents=True, exist_ok=True)
            dump(core_dec, declared('ind_core', 1000, SEEDS['ind_core'], args.catalog))
            print('Generating canonical core reference for cross-scenario checks.', flush=True)
            make_rows('ind_core', 1000, SEEDS['ind_core'], core_folder, args.catalog)
            core = measure(core_folder)
            if not verify(core_folder, core, core):
                raise SystemExit('Canonical reference failed verification.')
        else:
            core = json.loads(core_path.read_text())
    failures = []
    for scenario,_,_,folder in plans:
        if not verify(folder,measured[scenario],core): failures.append(scenario)
    if failures:
        raise SystemExit('Declared contract failed; repair generator, not declarations: ' + ', '.join(failures))
    print('All declarations, section 5 minima, row truth and snapshot checks passed.', flush=True)


if __name__ == '__main__':
    main()
