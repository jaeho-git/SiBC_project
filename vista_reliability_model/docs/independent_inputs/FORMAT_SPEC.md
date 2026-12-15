# VISTA 데이터 형식 명세(생성기용 발췌)

## 4. 데이터 포맷

### 공통 규칙
- 파일은 UTF-8 CSV. 실측 데이터를 DB 테이블로 받더라도 컬럼 정의는 같다.
- 첫 줄의 열 이름은 겹치면 안 된다. 같은 이름이 두 번 나오면 어느 값이 맞는지 알 수 없으므로 그 표 전체를 쓰지 않는다(`duplicate_column`). 열 이름보다 칸이 많고 남는 칸에 값이 있는 행은 그 행을 포맷 문제로 본다(`extra_cells`). 남는 칸이 모두 비어 있으면(줄 끝 쉼표) 문제로 보지 않는다. 값이 하나도 없는 빈 줄은 행으로 세지 않는다.
- 시각은 ISO 8601 형식에 시간대 오프셋을 붙인다(예: `2026-12-01T20:15:00+08:00`).
- 날짜(`date`, `assigned_date`)는 사용자 현지 날짜 `YYYY-MM-DD`이다.
- 아래 예시 행은 설명용으로 손으로 쓴 것이다. 실제 사용자 데이터가 아니다.
- `필수` 열: Y = 없으면 그 행을 판정에 쓰지 않음, N = 없어도 됨.
- 정수 열(`duration_minutes`, `window_minutes`, `cumulative_steps`, `pulse`)은 부호를 뺀 크기가 10억(10^9) 이하여야 한다. 넘으면 그 칸을 `int_out_of_range` 포맷 문제로 본다. 루틴 정의 행이면 그 루틴을 쓰는 배정이 형식 오류가 되고, 걸음 갱신 행이면 그 사용자의 그날이 판정에서 빠지며, 수기 기록이면 그 기록이 `unusable`이 된다. ID(문자열)와 시각 열에는 이 한도를 적용하지 않는다. 앞으로 시간별 걸음 형식을 받을 때도 같은 한도를 쓴다.
- 시각은 세 종류를 구분한다. **활동·측정 시각**(걸은 시간, 측정한 시각), **입력 시각**(앱에 입력한 시각), **도착 시각**(`synced_at`, 서버에 들어온 시각)이다.

### 4.1 루틴 정의 `routine_catalog`
루틴 하나당 한 행. 실제 루틴 배정 파일(헤더 없는 50열 내보내기)에서 만든다(`scripts/build_routine_catalog.py`). 같은 제목·질문·행동 유형이라도 수행 시간대 길이나 루틴 시간이 다르면 다른 루틴으로 둔다. 

| 컬럼 | 형식 | 필수 | 설명 |
|---|---|---|---|
| `routine_code` | 문자 | Y | 루틴 고유 코드 |
| `domain` | `exercise` / `diet` / `sleep` | Y | 도메인 |
| `behavior_type` | 아래 표의 값 | Y | 행동 유형 |
| `title` | 문자 | Y | 루틴 제목 |
| `question_text` | 문자 | Y | 사용자에게 보이는 질문(원문 언어 그대로) |
| `answer_type` | `binary` | Y | 답변 형식. 루틴 파일은 모두 예/아니오 |
| `answer_inputs` | 문자 | N | 답변 양식의 입력 항목(예: `select_yn|range:actual_minutes`) |
| `duration_minutes` | 정수 | N | 루틴의 수행 시간(분) |
| `window_minutes` | 정수 | N | 정해진 수행 시간대의 길이(분). 비면 수행 시간대 없음 |
| `time_slot` | 문자 | N | 원본의 시간대 구분(morning 등) |
| `step_verifiable` | `Y` / `N` | Y | 걸음으로 확인할 수 있는 유형인지 |
| `active_yn` | `Y` / `N` | Y | 현재 사용 여부 |

**행동 유형 분류**: 루틴 원본에는 행동 유형이 없다. 그래서 루틴을 만들 때 한 번만 제목(없으면 핵심 행동)으로 분류해 목록에 넣는다(`vista_reliability/routines.py`). 판정할 때는 질문 문장을 다시 읽지 않는다. 분류 결과는 사람이 확인하고, 앞으로는 루틴 설계 쪽에서 `behavior_type`을 정해 주기를 권한다.

| behavior_type | 뜻 | 루틴 파일(운동) |
|---|---|---:|
| `walk` | 걷기·산책·걸음 목표 | 565행 |
| `stairs` | 계단 오르기 | 0행 |
| `aerobic_steps` | 제자리 걷기·줄넘기 등 걸음이 늘어나는 유산소 | 3행 |
| `aerobic_other` | 종목 불명 유산소, 자전거·수영 등 | 123행 |
| `strength` | 근력 | 578행 |
| `stretching` | 스트레칭·체조 | 145행 |
| `balance` | 균형 | 132행 |
| `breathing` | 호흡 | 161행 |
| `app_check` | 활동 기록 앱 확인 | 25행 |
| `other` | 식이·수면 루틴 전부, 기타 | 식이 1,797행, 수면 2,362행 |

시험용 행(`[UI]`, `QA` 등 37행)은 목록에서 뺀다. 측정형(`measure`, 제목에 "체중·몸무게·혈압·혈당 + 측정·재기·기록하기")은 지금 루틴 파일에 없다. 루틴 정의 형식은 `measure`를 받으며,

예시 행:

```csv
routine_code,domain,behavior_type,title,question_text,answer_type,answer_inputs,duration_minutes,window_minutes,time_slot,step_verifiable,active_yn
VR0025,exercise,walk,10분 걷기,오늘 10분 걷기를 완료하셨나요?,binary,select_yn|range:actual_minutes,10,10,afternoon,Y,Y
EX_CHAIR_SQUAT_10,exercise,strength,의자 스쿼트 10회,오늘 의자 스쿼트 10회를 하셨나요?,binary,select_yn,,,evening,N,Y
DT_NO_SUGAR_DRINK,diet,other,단 음료 안 마시기,오늘 단 음료를 마시지 않으셨나요?,binary,select_yn,,,,N,Y
```

### 4.2 루틴 배정·답변 `routine_answers`
배정 하나당 한 행. 답하지 않은 배정도 남긴다(응답률 계산용). 구조는 SiBC `daily_routine_activities`와 맞췄다.

| 컬럼 | 형식 | 필수 | 설명 |
|---|---|---|---|
| `routine_activity_id` | 문자 | Y | 배정 고유 ID |
| `user_id` | 문자 | Y | 사용자 ID(가명) |
| `routine_code` | 문자 | Y | 4.1의 코드 |
| `domain` | 문자 | Y | 4.1과 같은 값 |
| `assigned_date` | `YYYY-MM-DD` | Y |
| `delivered_at` | 시각 | N | 사용자에게 루틴이 보인 시각 |
| `window_start_at` | 시각 | N | 이 배정의 수행 시간대 시작. 비면 하루 전체 |
| `window_end_at` | 시각 | N | 수행 시간대 끝 |
| `answered_at` | 시각 | N | 응답 시각. 비어 있으면 미응답 |
| `answer_value` | `Y` / `N` / 빈칸 | N | 정규화한 답. 빈칸이면 미응답 |
| `answer_raw` | JSON 문자 | N | 앱이 받은 원본 답(예/아니오, "예"이면 수행 시간 등). 분류에는 쓰지 않는다 |

예시 행:

```csv
routine_activity_id,user_id,routine_code,domain,assigned_date,delivered_at,window_start_at,window_end_at,answered_at,answer_value,answer_raw
RA0000101,VU0001,VR0025,exercise,2026-01-12,2026-01-12T07:00:00+08:00,2026-01-12T18:00:00+08:00,2026-01-12T18:10:00+08:00,2026-01-12T19:40:00+08:00,Y,"{""answer"": ""Y"", ""actual_minutes"": 10}"
RA0000102,VU0001,EX_CHAIR_SQUAT_10,exercise,2026-01-12,2026-01-12T07:00:00+08:00,,,2026-01-13T08:05:00+08:00,Y,"{""answer"": ""Y""}"
RA0000103,VU0001,DT_NO_SUGAR_DRINK,diet,2026-01-12,2026-01-12T07:00:00+08:00,,,2026-01-12T21:42:00+08:00,N,"{""answer"": ""N""}"
RA0000104,VU0002,VR0025,exercise,2026-01-12,2026-01-12T07:00:00+08:00,2026-01-12T18:00:00+08:00,2026-01-12T18:10:00+08:00,,,
```

### 4.3 걸음수 앱 갱신 `step_snapshots`
앱을 열 때마다 한 행. 루틴에 답하거나 수기 입력을 할 때도 앱이 열리므로 그때도 한 행이 생긴다.

| 컬럼 | 형식 | 필수 | 설명 |
|---|---|---|---|
| `user_id` | 문자 | Y | 사용자 ID |
| `date` | `YYYY-MM-DD` | Y | 현지 날짜 |
| `captured_at` | 시각 | Y | 앱이 걸음을 받아 온 시각 |
| `cumulative_steps` | 정수 | Y | 그날 0시부터 `captured_at`까지의 누적 걸음 |
| `source` | `phone` / `watch` | N | 걸음을 센 기기 |
| `synced_at` | 시각 | N | 서버에 들어온 시각 |

- 다음 날 앱을 열어도 전날 값은 바뀌지 않는다고 가정한다. 그날 마지막 갱신 뒤의 걸음은 남지 않는다.
- 같은 날 안에서 누적값이 줄어드는 행은 포맷 오류로 보고 그날 걸음을 쓰지 않는다.
- 앱이 지난날의 최종 걸음이나 시간별 걸음을 함께 받아 오게 되면 근거가 좋아진다. 그때는 4.4 형식을 쓴다.

```csv
user_id,date,captured_at,cumulative_steps,source,synced_at
VU0001,2026-01-12,2026-01-12T07:31:00+08:00,727,phone,2026-01-12T07:31:00+08:00
VU0001,2026-01-12,2026-01-12T17:52:00+08:00,4310,phone,2026-01-12T17:52:00+08:00
VU0001,2026-01-12,2026-01-12T19:40:00+08:00,6180,phone,2026-01-12T19:40:00+08:00
```

### 4.4 걸음수 시간별 `steps_hourly`(나중에 받을 수 있으면)
사용자·날짜·시간당 한 행. 지금 VISTA 앱 구조에는 없다. 받을 수 있게 되면 수행 시간대 걸음을 직접 보므로 판정이 좋아진다.

| 컬럼 | 형식 | 필수 | 설명 |
|---|---|---|---|
| `user_id` | 문자 | Y | 사용자 ID |
| `date` | `YYYY-MM-DD` | Y | 현지 날짜 |
| `hour` | 0~23 | Y | 현지 시각의 시(예: 18 = 18:00~18:59) |
| `steps` | 정수 | Y | 그 한 시간의 걸음 |
| `source` | `watch` / `phone` | N | 걸음을 센 기기 |
| `synced_at` | 시각 | N | 서버에 들어온 시각 |

- 걷지 않은 시간은 `steps = 0`인 행으로 보낸다. 행이 없는 시간은 "알 수 없음"이다.

### 4.5 수기 입력 `manual_records`
입력 한 번당 한 행. 혈압은 수축기·이완기를 한 행에 넣는다. 알람에 따라 입력하지만 루틴 답변과는 연결하지 않는다. 두 번째 결과물(4.9)의 입력이다.

| 컬럼 | 형식 | 필수 | 설명 |
|---|---|---|---|
| `record_id` | 문자 | Y | 기록 고유 ID |
| `user_id` | 문자 | Y | 사용자 ID |
| `item` | `weight` / `bp` / `glucose` | Y | 항목 |
| `measured_at` | 시각 | N | 사용자가 적은 측정 시각. 없으면 `entered_at`을 쓴다 |
| `entered_at` | 시각 | Y | 앱에 입력한 시각 |
| `value_1` | 숫자 | Y | 체중 / 수축기 혈압 / 혈당 |
| `value_2` | 숫자 | N | 이완기 혈압(혈압일 때만) |
| `pulse` | 정수 | N | 맥박(혈압계가 줄 때) |
| `unit` | `kg` / `斤` / `mmHg` / `mmol/L` / `mg/dL` | Y | 사용자가 고른(또는 앱이 고정한) 입력 단위 |
| `glucose_context` | `fasting` / `post_meal` / `random` / `unknown` | N | 혈당 측정 상황 |
| `input_method` | `manual` / `device_sync` | Y | 손으로 입력했는지, 기기에서 넘어왔는지 |
| `edited_yn` | `Y` / `N` | N | 입력 뒤 수정했는지 |
| `updated_at` | 시각 | N | 수정 시각. 수정 이력을 줄 수 있으면 수정마다 새 행(같은 `record_id`, 다른 `updated_at`)으로 받기를 권한다. 처음 입력한 행은 비워 둔다 |
| `synced_at` | 시각 | N | 서버에 들어온 시각 |

```csv
record_id,user_id,item,measured_at,entered_at,value_1,value_2,pulse,unit,glucose_context,input_method,edited_yn,updated_at,synced_at
MR0000001,VU0001,weight,2026-01-12T07:10:00+08:00,2026-01-12T07:12:00+08:00,68.4,,,kg,,manual,N,,2026-01-12T07:12:05+08:00
MR0000002,VU0001,bp,2026-01-12T07:15:00+08:00,2026-01-12T07:16:00+08:00,128,82,71,mmHg,,manual,N,,2026-01-12T07:16:04+08:00
MR0000003,VU0003,glucose,2026-01-12T07:05:00+08:00,2026-01-12T07:06:00+08:00,6.1,,,mmol/L,fasting,manual,N,,2026-01-12T07:06:03+08:00
MR0000004,VU0003,glucose,2026-01-13T07:00:00+08:00,2026-01-13T07:01:00+08:00,110,,,mmol/L,fasting,manual,N,,2026-01-13T07:01:02+08:00
MR0000005,VU0001,weight,2026-01-13T07:08:00+08:00,2026-01-13T07:09:00+08:00,684,,,kg,,manual,N,,2026-01-13T07:09:03+08:00
```

(`MR0000004`는 단위를 mmol/L로 둔 채 mg/dL 값을 넣은 예시, `MR0000005`는 68.4kg을 684로 잘못 친 예시다.)

**수정 이력**: 같은 기록을 고치면 같은 `record_id`에 `updated_at`을 채운 새 행을 넣는다.

### 4.6 사용자 기본 정보 `users`

| 컬럼 | 형식 | 필수 | 설명 |
|---|---|---|---|
| `user_id` | 문자 | Y | 사용자 ID |
| `timezone` | IANA 이름 | Y | 예: `Asia/Shanghai`. 현지 날짜 경계 계산에 쓴다 |
| `enrolled_at` | 시각 | N | 가입 시각 |
| `step_source` | `watch` / `phone` | N | 걸음 데이터 기기 |
| `step_granularity` | `snapshot` / `hourly` | Y | 이 사용자의 걸음 데이터 형식. 지금은 `snapshot`(4.3) |

```csv
user_id,timezone,enrolled_at,step_source,step_granularity
VU0001,Asia/Shanghai,2025-12-22T08:00:00+08:00,phone,snapshot
VU0002,Asia/Shanghai,2025-12-22T08:00:00+08:00,phone,snapshot
```

### 4.7 페르소나 참값 (가상 데이터 전용)
모델 입력에는 절대 넣지 않는다. 성능 측정 때만 결과와 합친다. 파일 세 개다.

`persona_truth`(배정 하나당 한 행)

| 컬럼 | 설명 |
|---|---|
| `routine_activity_id` | 4.2의 배정 ID |
| `did_true` | 실제로 루틴을 했는지(Y/N) |
| `answer_behavior` | 이 답이 나온 이유: `honest` / `over_report` / `always_yes`. 미응답은 빈칸 |
| `recorded_walk_steps` | 걷기류에서, 루틴 걷기로 휴대폰에 실제로 잡힌 걸음(휴대폰을 두고 걸었으면 0) |

`persona_manual_truth`(수기 기록 하나당 한 행)

| 컬럼 | 설명 |
|---|---|
| `record_id` | 4.5의 기록 ID |
| `injected_error` | 넣은 오류: `digit_typo` / `decimal_shift` / `unit_slip` / `unit_user` / `swap_bp` / `copied` / `fabricated`, 없으면 빈칸 |
| `true_value_1`, `true_value_2` | 오류가 없었다면 입력됐을 값 |

`persona_users`(사용자 하나당 한 행): `user_id`, `scenario`, `answer_type`, `app_open_type`, `phone_carry_type`은 꼭 넣고, 그 밖의 사용자 성향 열은 생성기가 정한다.

```csv
routine_activity_id,did_true,answer_behavior,recorded_walk_steps
RA0000101,Y,honest,1020
RA0000102,Y,honest,
RA0000103,N,honest,
```

