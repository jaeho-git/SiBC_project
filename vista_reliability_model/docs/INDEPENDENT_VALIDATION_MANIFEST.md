# 독립 재검증 고정 기록

첫 채점 전에 적어 둔 기록이다. 평가 코드(`scripts/evaluate_independent.py`)는 데이터 파일이 아래 해시와 다르면 판단을 내지 않는다.

## 1. 고정한 모델

- 모델 코드와 기준값: 커밋 `c1dd8b1`(이번 검증 동안 바꾸지 않음)

## 2. 생성기에 준 파일

생성기(Codex)는 아래 세 파일만 받았다. 세 파일의 사본을 고치지 않고 `docs/independent_inputs/`에 둔다.

| 파일 | SHA-256 |
|---|---|
| 형식 발췌본 `FORMAT_SPEC.md` | `500d0d3c2ef5a43f8179d4534d80ce13757ef6cd65378c5368efffe71b5a8f13` |
| 생성기 요구 사항(계획 4~5절의 당시 판) `GENERATOR_REQUIREMENTS.md` | `f746ccb8d549c9e70740f5727684218f0c2ca67203915efa2c8b7300491b7341` |
| 루틴 목록 `routine_catalog.csv` | `945b4b2a1de39b66c6a187303362861dc1a9503aebcca566e71f3a73439dd2e4` |

## 3. 생성기

| 파일 | SHA-256 |
|---|---|
| `scripts/independent/generate_independent.py` | `11298372f1fac72095548a0e0b7d6387043492dc959334ed0863e353c4507381` |
| `scripts/independent/README.md`(가정값 표, 선언값·측정값) | `7aa92c5e64eca47e776c52e1c8307bbfb5aff0cf5cd52935e239b020a1aeebcc` |

다시 만들기(저장소 안에서): `python scripts/independent/generate_independent.py --all --catalog docs/independent_inputs/routine_catalog.csv`(표준 라이브러리만 씀). 생성기 안의 기본 카탈로그 경로는 처음 만들 때 쓴 임시 폴더라 반드시 `--catalog`를 준다. 출력 폴더는 저장소 안이어야 한다(`--out`). 이 명령으로 저장소 안 다른 폴더에 다시 만든 일곱 데이터 56개 파일이 아래 해시와 바이트 단위로 같음을 채점 전에 확인했다.

| 시나리오 | 시드 | 사용자 수 |
|---|---:|---:|
| `ind_core` | 260302 | 1,000 |
| `ind_partial` | 260303 | 300 |
| `ind_active_liar` | 260304 | 300 |
| `ind_irregular` | 260305 | 300 |
| `ind_sparse_late` | 260306 | 300 |
| `ind_low_active` | 260307 | 300 |
| `ind_phone_left` | 260308 | 300 |

## 4. 생성 시도 기록

1. 1차: 생성기가 저장소 폴더에 쓸 권한이 없어 아무것도 만들지 못함(코드·데이터 없음).
2. 2차: 같은 요청을 임시 폴더에 쓰도록 바꿔 실행. 일곱 데이터 모두 생성. 이 판을 그대로 저장소로 복사했다.

다시 만든 적은 없다. 채점 전 입력 검사(`scripts/independent_precheck.py`)는 일곱 데이터 모두 통과했고, 형식 검사 오류는 0건이었다.

## 5. 데이터 파일 해시

`00_Data/independent/<시나리오>/`(git 제외). 전체 해시는 `01_Results/independent/precheck.json`에도 있다.

### `ind_core`

| 파일 | SHA-256 |
|---|---|
| `users.csv` | `054d8884762ef7b9d2c875d2361885ee59ae0d539dc1d6c78be24af3271dd892` |
| `routine_catalog.csv` | `945b4b2a1de39b66c6a187303362861dc1a9503aebcca566e71f3a73439dd2e4` |
| `routine_answers.csv` | `ef658b007ddfaece2de9c22b304f46991c021c0ba74036d952d35b43122d70c9` |
| `step_snapshots.csv` | `2ca4ac1f2db55e2902197723e13260edb15fbfcfc08416c905bccc8f9738fbe2` |
| `manual_records.csv` | `6d70b4f922921e29033c1c1513c567408b6f84172a2fd89c0e85a5017eb2e79f` |
| `persona_truth.csv` | `af269f1a691d3920f64500d7ad59eb16c2c26c2006122079ac44f29ee1558221` |
| `persona_manual_truth.csv` | `41c32b7d810901caf55016939dd79943fc4e65b8c246038d5704294977a302dd` |
| `persona_users.csv` | `4ad8b46b2e73f8ee97eb3d9956e69c380ae75fafd93ccbf2fbbc56093c401722` |

### `ind_partial`

| 파일 | SHA-256 |
|---|---|
| `users.csv` | `6cdbd945f96c47288b32289f01c79cdf16022bef3afb8eae8794d185f908839d` |
| `routine_catalog.csv` | `945b4b2a1de39b66c6a187303362861dc1a9503aebcca566e71f3a73439dd2e4` |
| `routine_answers.csv` | `23d6aa98127e9c020fd0dad9fcc7c2e46d051a7958c8711b1b8a1bbc10f46d64` |
| `step_snapshots.csv` | `f84ff843a60c6ecb9072083fa11c85ac4d850acb3e1c9034a5f70c1aca1a160e` |
| `manual_records.csv` | `2edb80772c107f20db2920427215c3b026adc714ca23b08c066b38c4a91c246c` |
| `persona_truth.csv` | `b6400180e3d8462b8bb657b946ebd892b75c8299f541a0850d879cee9e767242` |
| `persona_manual_truth.csv` | `928d4818765f9d70a9aa53596e1d7b9578fdad957589c535f50df1fe32b347e5` |
| `persona_users.csv` | `5d0e471995c901d2c6433a45f30d3d59e4b18ab167a90d0ceee7e0374394f017` |

### `ind_active_liar`

| 파일 | SHA-256 |
|---|---|
| `users.csv` | `6cdbd945f96c47288b32289f01c79cdf16022bef3afb8eae8794d185f908839d` |
| `routine_catalog.csv` | `945b4b2a1de39b66c6a187303362861dc1a9503aebcca566e71f3a73439dd2e4` |
| `routine_answers.csv` | `d22c523dcb89d3a1ae67ceda7f3b1a7111013214801cee358b877fbae9e39f1e` |
| `step_snapshots.csv` | `cd54c8c75dce600141f08ee2ed3aad778d9caa8427276e23e3f9ca32024b0a3f` |
| `manual_records.csv` | `7793ceb40ca794e60ad95a5feaab3ae38c285d82b43c3d4a3e6871f2a77e4d3f` |
| `persona_truth.csv` | `b2f116fa0eb74e77dfc52ba022ad6de0d2eed4b6768aaf5876df82d02ea61006` |
| `persona_manual_truth.csv` | `3f23af1c88226554ad88e8f4b2c0a4da6836006a429745e20aa68bbe80153904` |
| `persona_users.csv` | `d224eb575167a7e71e29ea5a800340e4f3155f5a5f20cddc4f271bdad3900fd2` |

### `ind_irregular`

| 파일 | SHA-256 |
|---|---|
| `users.csv` | `6cdbd945f96c47288b32289f01c79cdf16022bef3afb8eae8794d185f908839d` |
| `routine_catalog.csv` | `945b4b2a1de39b66c6a187303362861dc1a9503aebcca566e71f3a73439dd2e4` |
| `routine_answers.csv` | `2be4555b79a44ea3ad22c69bd7252f096fcaa8de7bbb8acca625de2697ec93fb` |
| `step_snapshots.csv` | `1c20a505eb79a87ab6bcf4bc3ace650a092e3c356c4c232674ab60959a45d3da` |
| `manual_records.csv` | `7e9f474cd1a238e9191b19e84dcfe51e53e4071cc311a835b43c59c1e896fbdf` |
| `persona_truth.csv` | `449c9524260c80980c7b4bf054539307204a9c6bb63033da34451b44cb297f04` |
| `persona_manual_truth.csv` | `99e4d7be086ae911f141ce03e062ec508fc17c99cfe7a5971b3bdea5fa978adf` |
| `persona_users.csv` | `94ca5c99e11839db741abf75f81bf669b73c0a9d1148ec418edb61130df1c257` |

### `ind_sparse_late`

| 파일 | SHA-256 |
|---|---|
| `users.csv` | `6cdbd945f96c47288b32289f01c79cdf16022bef3afb8eae8794d185f908839d` |
| `routine_catalog.csv` | `945b4b2a1de39b66c6a187303362861dc1a9503aebcca566e71f3a73439dd2e4` |
| `routine_answers.csv` | `29110e23a3f9c2211e7ec78f7ff43d7e67fd4acd0fc1d94e2f8e3921a47f9d27` |
| `step_snapshots.csv` | `3686f6aa17bb49faf285cda01e7c619a2a62f712a74d293cf39fe3ecaf739c58` |
| `manual_records.csv` | `2756f3ba494c797e9c881becbbf2d47b0d2b661af6a8965cb4f6680a8f7b6bd4` |
| `persona_truth.csv` | `4eed485a005d648a0b7865d8adff823d68f21edc65bf1f779b390c6302bc9ebd` |
| `persona_manual_truth.csv` | `d76c62a0a3d785fab2775239591c1a8c07bebf362210e773aa2bc4074f84a437` |
| `persona_users.csv` | `1bab411198e1d5346a7e1954464e622f6ddef92e9f65175f68a218f70678c351` |

### `ind_low_active`

| 파일 | SHA-256 |
|---|---|
| `users.csv` | `6cdbd945f96c47288b32289f01c79cdf16022bef3afb8eae8794d185f908839d` |
| `routine_catalog.csv` | `945b4b2a1de39b66c6a187303362861dc1a9503aebcca566e71f3a73439dd2e4` |
| `routine_answers.csv` | `fd3e88bff191f2c2346c3c38c018bb2a105c340273d9424cddde9a5a2d2cec37` |
| `step_snapshots.csv` | `43b6144979a76901aab2228706476271cc7364ee3c34544e542dbe43f3a71eab` |
| `manual_records.csv` | `eb121dc5f80260dc3f909bd684e3c8b1e850ace44ada7e230175474707580b12` |
| `persona_truth.csv` | `d84de95da7da62906fd7d1144df50c9ce975697fb64387c078a6c6722c00a580` |
| `persona_manual_truth.csv` | `84fbcc941c24f47636671d683ea3e3af3090e1a1df238297b06d4ae51c081999` |
| `persona_users.csv` | `be944fcea8c9b8e4d26c50c19b1d4fae53a3ddc916c240be251e5020734b9aed` |

### `ind_phone_left`

| 파일 | SHA-256 |
|---|---|
| `users.csv` | `6cdbd945f96c47288b32289f01c79cdf16022bef3afb8eae8794d185f908839d` |
| `routine_catalog.csv` | `945b4b2a1de39b66c6a187303362861dc1a9503aebcca566e71f3a73439dd2e4` |
| `routine_answers.csv` | `bc99cdeb4a0a2f870d73b8239e4b33e251b883eb85eb5be3b154393bb08eb941` |
| `step_snapshots.csv` | `d2110b05caa278c3eaf8969647243dca3bbdfdde5ae76e7e4f946576e6f116ef` |
| `manual_records.csv` | `097a1475ed696a34c424bd27f2da576fa7ff4de948dbf41fc8536898e89ad2b2` |
| `persona_truth.csv` | `ce1afeeabab6a03fe543bc44b171d713ce6f783d8c4b12d497bf4a6127b96ab6` |
| `persona_manual_truth.csv` | `4258580210c44dd3b1cbf535a35eaa18d75ed0509214662bdccc0aff77eabc4c` |
| `persona_users.csv` | `1fd703b75254f0078975a107d62daf22083f20d64da7b251f58816665af28c09` |
