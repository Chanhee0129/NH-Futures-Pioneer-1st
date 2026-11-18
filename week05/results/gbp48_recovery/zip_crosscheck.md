# GBP48 2차 독립 검증 — Week05 ZIP 대조

작성: 2026-11-18, 브랜치 `feat/week05-gbp48-zip-verify` (기반 `b089dfe`).
1차 감사(`1beafb5`/`b089dfe`, 별도 세션)의 결과는 그 세션의 성과다. 이 문서는 그 위에서 **새로 확인한 것만** 기록한다. 신규 NH 조회 0, 주문 0, 실모델 호출 0, 네트워크 연결 0.

## 1. 제공된 ZIP의 정체

1차 감사는 Week05 ZIP을 찾지 못했다(`FIRST_WEEK05_ZIP_UNAVAILABLE`). 이번에 제공된 `NH-Futures-Pioneer-1st-feat-week05-uk-cpi-20261118-live.zip`을 대조했다.

| 항목 | 값 |
|---|---|
| ZIP SHA-256 | `11f4f84b77e861d9ead5bbb1434fe25f9972b540b14438df9ebe551fecd6a3f5` |
| 비교 ref | `origin/feat/week05-uk-cpi-20261118-live` = `d80fa3d` |
| 파일 | 419개 중 419개 바이트 동일, 차이 0, ref에 없는 파일 0 |
| 원시 캡처 포함 | 없음 (`runtime/` 캡처·SQLite·JSONL 없음) |
| `data_inventory.json` 캡처 해시 | 1차 감사가 쓴 원본 두 개(`46ab16dc…`, `ee0a3337…`)와 동일 |

따라서 ZIP은 A 브랜치 `d80fa3d`의 스냅샷이며 **새 과거 시세를 담고 있지 않다**. 48건의 적격성을 바꿀 입력이 없다. `00_START_HERE.md`, `01_SHARED_PROTOCOL.md`, `contracts_handoff.schema.json`은 ZIP에도 로컬 검색 범위에도 없다.

## 2. 원시 캡처 독립 재집계

`zip_crosscheck.py`는 `audit.py`와 별도로 작성한 파서로 원본 NH `chart-minute` 응답을 다시 읽는다. 라벨은 `ref_dt+exch_tm` KST 봉 시작으로 해석했다. 수신 시점에 미완성인 봉, 비양수·OHLC 불일치·0 거래량 행, `dcnt≠1` 호출은 제외했다. 같은 분에 서로 다른 완성 버전이 있으면 평균하지 않고 해당 분을 버린다.

| 항목 | 2차 재집계 | 1차 보고 |
|---|---:|---:|
| 6BZ26 완성봉 | 65,500 | 65,500 |
| M6BZ26 완성봉 | 19,623 | 19,623 |
| 완성 버전 충돌 | 0 / 0 | 0 / 0 |
| 6BZ26 범위 (UTC) | 2026-05-17 22:16 ~ 2026-11-17 15:17 | 동일 |
| 사건×관측월물×창 집계 불일치 | **0건** | — |

첫 실행에서는 `dcnt=5` 호출 2건(5분봉)을 1분봉으로 섞었다. 그 결과 :00/:05/:10 분에 가짜 충돌 254/45건이 생겼다. 원인을 확인해 고쳤고, 회귀 테스트(`test_incomplete_bad_and_non_1min_rows_rejected`)를 추가했다.

## 3. 창 계약 — 네 번째 정의 발견

| 계약 ID | 범위 | 요구 봉 | 출처 | 완전 창 6B / M6B | 최대 확보 6B / M6B |
|---|---|---:|---|---:|---:|
| W05_DESCRIPTION_64_V1 | [t−30, t+34) | 64 | `backtest/study.py` | 0 / 0 | 60 / 26 |
| W05_FEASIBILITY_90_V1 | [t−30, t+60) | 90 | `data/feasibility/validate_event_windows.py` | 0 / 0 | 85 / 29 |
| **GBP48_EXECUTION_95_V1 (canonical)** | [t−30, t+65) | 95 | `backtest/engine.py:replay` | 0 / 0 | 90 / 32 |
| A_LIVE_CPI_HISTORY_60_V1 | [t−30, t+30) | 60 | ZIP `week05/live_cpi/history.py:43-47` (A) | 0 / 0 | 56 / 23 |

A의 60봉 창은 1차 감사에 없던 정의다. 진단용으로만 기록하며 canonical을 대체하거나 축소하지 않는다. 어느 창에서도 완전한 사건은 0이다.

## 4. 과거 활성 월물 — 만기 규칙으로 결정 가능한 4건

CME 6B/M6B의 최종거래일은 만기월 세 번째 수요일 직전 두 번째 영업일이다. 6BU26의 최종거래일은 2026-09-14이므로 이후 발표 4건은 **Z26 외에 더 가까운 미만기 분기물이 존재하지 않는다**. 최종거래일은 항상 세 번째 수요일(09-16)보다 앞이라, 휴일 예외가 있어도 결론은 바뀌지 않는다. 롤 날짜·거래량 우위 판단이 필요 없는 경우다.

| 사건 | UTC / KST | 결정 월물 | 사전 30분 Z26 거래량 6B / M6B | canonical 6B | 누락 분(발표 기준, 6B) |
|---|---|---|---:|---:|---|
| CPI 2026-08 (09-16) | 06:00 / 15:00 | 6BZ26 / M6BZ26 | 817 / 41 | 90/95 | −24, −21, −19, −17, −11 |
| 소매판매 2026-08 (09-18) | 06:00 / 15:00 | 6BZ26 / M6BZ26 | 745 / 21 | 89/95 | −27, −15, −13, −11, +13, +24 |
| CPI 2026-09 (10-21) | 06:00 / 15:00 | 6BZ26 / M6BZ26 | 865 / 30 | 89/95 | −30, −28, −22, −20, +17, +38 |
| 소매판매 2026-09 (10-23) | 06:00 / 15:00 | 6BZ26 / M6BZ26 | 416 / 9 | 88/95 | −30, −27, −21, −20, +37, +46, +55 |

나머지 44건은 규칙상 활성 월물이 H/M/U24~U26이며, 로컬에 그 월물 봉은 0개다. 1차 감사의 ETR029 기록에 따르면 NH 조회도 0행이었다. 만기 규칙 후보는 96행 모두 1차 `historical_contract_map.csv`와 일치한다.

**의미와 한계:** 4건은 `BLOCKED_CONTRACT`의 핵심 원인(어느 월물이었나)이 해소된다. NH가 당시 해당 월물을 주문 가능했는지, 호가 유동성이 어땠는지는 여전히 미검증이다. 6B 누락 분이 무거래인지 피드 손실인지는 tick/BBO 없이 판별할 수 없다. 보간하지 않으므로 canonical 기준 `BLOCKED_MISSING_BARS`는 유지된다.

## 5. 백테스트·OOS

- canonical 95봉 적격 사건: **0 / 48** (가격), **0 / 48** (surprise).
- 월물 결정 4건은 모두 1차 시간순 분할의 `sealed_test` 구간(마지막 10건)에 있다. train/validation에는 월물이 결정되고 봉이 있는 사건이 0건이다.
- 학습·검증 근거가 없는 상태에서 4건 결손 창으로 봉인된 Test를 여는 것은 OOS가 아니라 Test 소진이다. 그래서 **열지 않았다**. `backtest_report.json`은 `NOT_RUN_INSUFFICIENT_DATA` 그대로다.
- Consensus PIT 검증 0건이므로 macro_surprise 결과는 보고하지 않는다.

## 6. 데이터 공급자 우선순위 변화

이번 확인으로 가장 값싼 다음 단계가 좁혀졌다. **2026-09-16 ~ 10-23의 6BZ26/M6BZ26 tick 또는 BBO 4개 창(각 95분)**만 있으면 누락 분이 무거래인지 판별되고, 4건이 canonical 적격이 될 수 있다. 그래도 4건은 기존 검증 기준(train·validation 각 ≥12건)에 크게 못 미친다. 수익성 판단에는 1차 감사 `provider_requirements.json`의 2024-11 ~ 2026-08 dated contract 이력이 계속 필요하다.

## 재현

```powershell
$env:OMP_NUM_THREADS='1'; python -B -X utf8 -m week05.results.gbp48_recovery.zip_crosscheck
python -B -X utf8 -m unittest week05.results.gbp48_recovery.test_zip_crosscheck week05.results.gbp48_recovery.test_recovery
```

기본 입력은 `D:\PycharmProjects\nh-week05-macro-event\week05\runtime\{inherited,fresh}\nh_api_probe.json`(읽기 전용)과 위 ZIP이다. `--capture`, `--zip`으로 바꿀 수 있다. 원시 파일은 커밋하지 않는다. 산출물은 `zip_crosscheck.json`, `zip_crosscheck_coverage.csv`(384행: 48×2 월물×4 창), `zip_crosscheck_contracts.csv`(96행)다.
