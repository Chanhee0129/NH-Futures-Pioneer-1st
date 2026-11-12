# Week04 2차 장애 분석·다음 세션 준비

기준 브랜치 `fix/week04-error-fix`, 시작 커밋 `e6677c3e885cf8fdcceb8605468de9330b70c1f9`.
실측 날짜 2026-11-10, 시각은 별도 표시가 없으면 KST다. 집계 원장은
[공개 검증 JSON](../validation/phase2_readiness_20261110.json)에 보관한다. 계좌번호·인증값·계좌 금액·기사 원문은 포함하지 않는다.

## 1. 완료 범위와 확인된 원인

- **완료:** 기존 RSS 수정 유지, 후보 탈락 진단, 직전 완료 거래일 종가 강제 검증, 계좌 API별 진단 보존, 합성 후보의 실제 Claude→Paper 검증.
- **부분 완료:** 자동 발급 토큰의 DEMO 계좌 조회는 두 차례 모두 성공했다. 이전 간헐적 `401/EGW023`의 서버 측 원인은 확인되지 않았다. 토큰 재시도·인증 우회는 추가하지 않았다.
- **차단:** 현재 일봉은 두 레그 모두 11/06까지다. 11/10 베타에는 11/09 종가가 필요하다. 최신 베타 준비와 다음 실제 시장 진입은 자료가 보완될 때까지 차단한다.
- **미검증:** 실제 시장에서 생성된 후보의 Claude 검토, NH DEMO 주문·체결·청산, 실제 수수료·거래 성과. 이번 작업에서 NH 주문/취소는 0건이다.

주문 시간인 15:00 이전에 이번 작업의 진입 검증 조건을 충족하지 못했다. 늦은 시각에 신규 포지션을 만들거나 신호를 강제하지 않았다.

## 2. 인증: 자동 발급 성공과 앱 캐시 실패를 분리

자동 발급 경로는 15:29:02와 15:47:34 검사에서 각각 계좌 API 9건에 성공했다.
잔고, 주문내역, 두 상품 REST 가격, 양방향 주문 가능 수량 4건, 예수금 모두 정상이며
조회 당시 보유 포지션 0·미체결 0이었다. 이 결과는 이후 계좌 상태나 실제 주문 성공을 보장하지 않는다.

15:47 실행의 `stages[].request`에 API별 HTTP 200과 연속 요청의 같은 토큰 사용을 기록했다.
첫 요청은 비교 대상이 없어 `same_token_as_previous_request=null`, 이후는 모두 true다.
예수금만 실패하더라도 앞선 잔고·주문내역 성공 및 건수를 잃지 않도록 `account_preflight()`를 개선했다.
헤더 구성, 서버 응답, 전체 계좌 검사 성공은 별개다. 한 API 실패는 전체 preflight 실패로 유지한다.

앱 경로는 사용자 갱신 안내 후에도 기본 파일의 국내 모의 만료일이 **11/03 09:41:49**, 파일 수정일이 **11/08 16:44:01**이었다.
로컬 앱 소스 `nh-futures-open-api-main/backend/config.py:30`은 `Path.home()/NHFutures`,
`backend/auth/token_store.py:38`은 그 아래 `config/tokens.json`을 사용한다.
현재 Python 홈 기준으로 엔진과 앱 소스의 기본 경로는 일치한다.
앱 설정 키·시크릿 및 저장 토큰의 키 지문도 현재 DEMO 설정과 일치했다(값·지문은 공개하지 않음).
조회한 프로세스 목록에서는 해당 데스크톱 앱을 식별하지 못했으므로 **실행 중인 앱의 실제 저장 경로는 미확인**이다.
다른 활성 경로의 증거가 없어 임의 경로 선택, 파일 복사·덮어쓰기, 자동 발급 대체를 하지 않았다.
앱 방식은 실제 파일 갱신과 `check-account --use-app-token` 성공 전까지 사용할 수 없다.

## 3. 실제 관측 3회의 candidate 0 분석

시간은 최초/최종 저장 이벤트 기준이다. 프로세스 시작·종료와 초기 인증에 걸린 시간은 다를 수 있다.
KA/KB는 원본 수신 프레임 수이고, observations는 호가 갱신도 포함한다.

| 실행 | 저장 관측 시작–끝 | 15시 전 관측 초 | WS 원장 / KA·KB | 삼성 KA / KB | 미니 KA / KB | 실시간 정렬 완료봉 | 초기 적재봉 | Z 수 | 최대 / 평균 abs(Z) | 진입 밴드 / 후보 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| live 14:43 | 14:43:26–14:48:26 | 300.131 | 6,179 / 6,176 | 874 / 1,134 | 2,025 / 2,143 | 4 | 0 (실패) | 0 | UNKNOWN | 0 / 0 |
| Paper Mock 14:49 | 14:49:29–14:54:29 | 300.139 | 5,498 / 5,497 | 855 / 1,160 | 1,640 / 1,842 | 3 | 349 | 3 | 1.761115 / 1.097164 | 0 / 0 |
| Paper Claude 14:55 | 14:55:20–15:00:20 | 279.348 | 6,298 / 6,297 | 1,135 / 1,270 | 1,873 / 2,019 | 1 | 355 | 1 | 0.658260 / 0.658260 | 0 / 0 |

진입 밴드는 기존 `2 <= abs(Z) < 3.5`다. observations 2,365/1,437/547건을 Z 표본으로 세지 않았다.
각 레그 완료봉 수는 페어 snapshot에서 확인 가능한 하한으로 각각 4/3/1개다.
기존 원장은 **페어에 포함되지 못한 독립 레그의 모든 완료봉을 기록하지 않아 그 총수는 UNKNOWN**이다.

세 실행 설정 모두 `beta_source=daily_returns`, beta `1.1736664199279507`, R² `0.96715460436647`이었다.
당시 코드는 마지막 종가 11/06을 허용했지만, 새 검사에서는 모두 오래된 보정값이다.
이를 과거에 실제 발생한 `invalid_daily_calibration` 게이트로 소급 집계하지 않는다.

| 실행 | 기록된 최초 탈락 | 데이터 누락 | 분류 |
|---|---|---|---|
| live 14:43 | `insufficient_baseline_samples` 4회 | `websocket_reference_unavailable`, 초기 WS 재연결 2회, discarded bar 1개 | A: 준비 실패 |
| Paper Mock 14:49 | `below_entry_threshold` 3회 | discarded bar 2개 | A가 공존하며 평가된 3봉에는 신호 없음. 전체 정상 D로 단정 불가 |
| Paper Claude 14:55 | `below_entry_threshold` 1회 | discarded bar 4개 | A가 공존하며 평가된 1봉에는 신호 없음. 전체 정상 D로 단정 불가 |

평가 가능한 총 4봉 모두 진입 기준 미달이다. 시간 게이트 B 및 신호 통과 후 위험·비용 게이트 C의 기록은 없다.
후보가 없어 세 실행의 Claude 호출·승인·주문도 모두 0이다. 비용·헤지·호가 검사를 통과했다고 해석해서는 안 된다.
전체 status/reason 집계와 평가별 최초 게이트는 공개 JSON에 있다. 중복된 stream/engine 오류 이벤트는 봉 수로 합산하지 않는다.

## 4. 일봉 신선도와 상품

15:40의 180일 조회와 15:41의 30일 조회 모두 종료일을 `20261109`로 요청했다.
180일 응답은 삼성 56행, 미니 118행이며 둘 다 최종일 `20261106`이다.
30일 응답은 두 종목 각각 20행, 첫날 10/12·마지막 날 11/06, cursor `20261012`다.
15:47 비교 보고서에서도 같은 누락을 확인했다. 요청 날짜가 11/06으로 잘못 설정된 문제는 아니다.
각 요청은 첫 페이지만 조회했고, 후속 페이지는 미검증이다. cursor가 가장 오래된 반환일과 같다는 관측만으로
NH의 페이지 방향·서버 적재 지연 원인을 확정하지 않는다. NH 측 11/09 일봉 제공 상태 확인이 필요하다.

`calibration.py`의 7일 허용을 제거하고 **직전 완료 거래일과 마지막 수익률 종가 날짜의 일치**를 요구한다.
공식 공휴일과 거래소 추가 휴장일을 반영한 2026년 캘린더를 사용하고 지원하지 않는 연도는 차단한다.
캘린더는 11/10 확인본이며, 임시 휴장 추가 시 검토·업데이트가 필요하다.
모든 과거 수익률 구간의 완전한 연속성까지 검증했다는 뜻은 아니므로 기존 `calendar_continuity_verified=false`는 유지한다.

`prepare-stock`을 새 비교 보고서로 실제 실행한 결과:

```text
exit code 2
missing_latest_completed_session: expected=2026-11-09, actual=2026-11-06
```

당일 날짜만 붙인 오래된 베타도 재사용하지 않는다. 실행 전 갱신은 원래 계약·수익률·회귀값을 먼저 검증한 뒤
한 번 수집하며, 새 자료도 오래됐으면 usable runtime config를 저장하지 않고 중단한다.
원 설정은 변경하지 않는다. 11/12 만기 및 이후 신규 진입 차단도 그대로다.

| 항목 | 삼성전자 A116B000 | 미니코스피200 A056B000 |
|---|---|---|
| NH 마스터·시세 식별 | 동일 코드·삼성전자·2026-11 확인 | 동일 코드·미니코스피200·2026-11 확인 |
| 만기 / 승수 | 11/12 / 10 | 11/12 / 50,000 |
| 공식 호가 단위 | 가격 구간별: 20만원 미만 100원, 20만~50만원 미만 500원 | 0.02, 틱 가치 1,000원 |
| 15:47 REST bid/ask | 198,400 / 198,500, 틱 정합 | 812.86 / 812.90, 틱 정합 |
| 실시간 주문 가능성 | 교환소 시각 없는 REST snapshot, 최신성·현재 체결 가능성 미검증 | 동일 |

삼성 설정의 기본 tick_size 500만 보고 오류로 판단하지 않았다. 기존 `krx_stock_futures` 가격별 tick 규칙이 적용된다.
공식 정규 거래시간은 08:45–15:45, 만기일 15:20 종료이며 전략의 더 좁은 09:00–15:00 진입·15:30 종료는 유지한다.
출처: [KRX 주식선물](https://global.krx.co.kr/contents/GLB/02/0201/0201040401/GLB0201040401.jsp),
[KRX 미니코스피200](https://global.krx.co.kr/contents/GLB/02/0201/0201040204/GLB0201040204.jsp), NH DEMO 공개 마스터·15:47 비교 응답.
휴장일 근거는 `session_calendar.SOURCES`에 보관한다.
비용은 기존 공개 HTS 요율 추정이다. 계좌 deposit의 금액 필드는 계약별 수수료율 검증을 대신하지 않는다.

## 5. 실제 시세 replay와 실제 Claude 합성 Paper

14:55 실제 WS 원장 6,298행을 네트워크 없이 기존 `ws-replay`로 재생했다.
초기 355봉은 공급됐지만 새 신선도 검사에서 `invalid_daily_calibration`으로 차단돼 후보·모델·주문은 0이다.
원본 파일의 가격·시각·설정을 수정하지 않았다. 이는 정상적인 강화된 검사 결과다.

실제 시장 후보가 없으므로 별도 `llm-paper-rehearsal`에서 **합성 삼성/미니 가격과 실제 Claude**를 사용했다.
실제 API 완료 시각은 11/10 15:44:18, 15:44:24다. 시장 시계는 명시된 11/09 합성 시점에 실제 경과 초를 더한다.
실제 시장 시각을 과거로 조작한 것이 아니며, NH broker/auth 경로는 사용하지 않는다.
고정 가격 합성 호가 heartbeat는 가상 feed의 일부이고 실제 호가로 표시하지 않는다.

- 모델 `anthropic:claude-sonnet-5-5`, Stage A 6.575111초·Stage B 6.571845초.
- 평균 6.573478초, 최대 6.575111초. 총 판단 약 13.172초로 후보 TTL 30초 이내.
- 입력 9,075 / 출력 1,094 토큰, 코드 요율 추정 USD 0.029090(청구서 검증 아님).
- candidate `315f4ac94ddd1c0decb1`, action `FOLLOW_QUANT`, reason `NO_VERIFIED_STRONG_CONTRADICTION`.
- 근거 `mkt_f7dc0deeeba310415f5e9ae444b5c1b0`: 합성 시장 관측. 실제 삼성 뉴스나 실적 자료를 사용한 후보 판단은 아니다.
- 최신 합성 호가·TTL·비용·위험 재검사 후 승인 1건 → 가상 진입 2건 → 가상 청산 2건 → 가상 잔고·미체결 0 확인.
- VETO/PENDING/만료 0, 실제 NH 주문 0. 가상 체결수량·손익을 전략 성과로 보고하지 않는다.

원 실행의 coordinator는 `synthetic_approval`을 mock으로 분류해 summary의 llm_calls를 0으로 기록했다.
API 호출 원장의 2건·토큰 사용량과 대조해 확인했고, 새 harness summary는 **실제 모델 호출 수와 합성 승인 여부를 분리**한다.
원 실행 원장은 덮어쓰지 않았다. 추가 실제 호출 없이 모형 전송 fixture로 수정된 계수를 검증했다.

## 6. 변경 코드와 회귀

기존 테스트는 수정하지 않았다. `engine.py`는 결과 이벤트에 최초 탈락 게이트를 붙이는 7줄만 변경했고,
통계·후보·수량·호가·TTL·주문·청산 계산 및 임계값은 유지했다. `run.py`에는 두 진단 명령만 추가했다.

| 파일 | 역할 |
|---|---|
| `opportunity/session_calendar.py` (신규) | 공식 일정 기반 직전 세션·미지원 연도 차단 |
| `opportunity/candidate_diagnostics.py` (신규) | 저장 원장 집계·최초 게이트·Z/봉 중복 배제 |
| `opportunity/llm_paper_rehearsal.py` (신규) | NH와 분리된 합성 후보 두 단계 모델→Paper |
| `tests/test_phase2_readiness.py` (신규) | 신규 31개 회귀 |
| `opportunity/calibration.py`, `runtime_calibration.py` | 오래된 일봉 차단·안전한 갱신 |
| `opportunity/daily_history.py` | 수집 성공과 최신 세션 존재 여부 분리 |
| `opportunity/demo_broker.py` | API별 안전한 조회 진단·앞선 성공 보존 |
| `opportunity/engine.py`, `run.py` | 로그 메타데이터·CLI |
| README·PIPELINE_RUN·SAMSUNG_SETUP·본 보고서·공개 JSON | 운영 조건과 실측 범위 |

```powershell
python -m pytest -q week04/tests "week04/trading/Opportunity Engine/tests" --tb=short
```

시작 HEAD: **828 passed, 491 subtests passed**. 최종: **859 passed, 491 subtests passed**.
실행 Python 3.12.10. 신규 회귀는 캘린더·누락/미래/만기·당일 stale 재수집 실패·후보 0 원인·호가/Z 중복·특정 API 401·조회 단계 분리·토큰 우선순위·앱 만료 후 파일 갱신·합성 NH 주문 0·실제 모델 호출 집계 분리를 포함한다.
기존 TTL/호가 skew/모델 실패/후보 없음→호출 0/부분체결·복구 검사도 전체 회귀에 포함된다.

## 7. 다음 거래일 실행 순서

11/11에는 **11/10 완료 종가가 두 레그에 모두 있어야 한다**. 아직 11/06만 반환하면 그 자리에서 중단하고 NH 자료 제공을 확인한다.
11/12에는 현재 월물 신규 진입을 하지 않는다. 새 월물은 새 마스터·일봉·분봉·수수료 검증이 필요하다.
아래는 현재 검증 worktree와 승인된 로컬 환경 파일을 사용하는 PowerShell 명령이다. 비밀 파일은 Git에 없다.

```powershell
Set-Location 'D:\PycharmProjects\nh-week04-rss-fix'
$py = '.\week04\.venv\Scripts\python.exe'
$oe = 'week04/trading/Opportunity Engine/run.py'
$envFile = '.env.rss-validation'
$baseConfig = 'D:/PycharmProjects/nh-week04-full-process/week04/trading/Opportunity Engine/config.local.json'
$runStamp = Get-Date -Format 'yyyyMMdd_HHmmss'
$compareDir = "week04/data/session_$runStamp/compare"
$prepareDir = "week04/data/session_$runStamp/prepare"

& $py -X utf8 week04/run.py --check-config --config $baseConfig --env-file $envFile
& $py -X utf8 $oe check-api --config $baseConfig --env-file $envFile
& $py -X utf8 $oe check-account --config $baseConfig --env-file $envFile --timeout 10
if ($LASTEXITCODE -ne 0) { throw '계좌 검증 실패: 신규 거래 중단' }
& $py -X utf8 $oe compare-stocks --config $baseConfig --env-file $envFile --output $compareDir
if ($LASTEXITCODE -ne 0) { throw '자료 수집 실패' }
& $py -X utf8 $oe prepare-stock --config $baseConfig --report "$compareDir/stock_comparison_report.json" --stock samsung --output $prepareDir
if ($LASTEXITCODE -ne 0) { throw '최신 베타 검증 실패: 실행 중단' }
$config = "$prepareDir/config.prepared.json"

# 새 거래일 WS 참조 확보. 주문·LLM 없음.
& $py -X utf8 $oe live --config $config --env-file $envFile --duration 180
& $py -X utf8 $oe check-history --config $config --env-file $envFile
# 완료봉 60개가 실제로 준비되기 전에는 warming_up이 정상이다.
# history_loaded/sufficient_samples/calibration_ready 및 두 상품 호가를 확인한 후 진행.
```

그 뒤 09:00≤현재 시각<15:00, 당일 설정, 정상 증거, 계좌·공유 상태를 확인하고 **주문 없는 Paper**를 실행한다.

```powershell
$localNow = Get-Date
if ($localNow.Hour -lt 9 -or $localNow.Hour -ge 15) { throw '신규 진입 관측 시간 아님' }
$seconds = [int](($localNow.Date.AddHours(15.5) - $localNow).TotalSeconds)
& $py -X utf8 week04/run.py --config $config --env-file $envFile --duration $seconds

# 실행 결과 폴더를 입력한다. 통신·계좌 접근 없음.
& $py -X utf8 $oe diagnose-candidates --input '실제_결과_폴더'
# 분리된 기본 오프라인 합성 시험
& $py -X utf8 $oe llm-paper-rehearsal
# 승인된 키를 사용하는 합성 두 단계 실제 모델 시험(비용 발생, NH 주문 없음)
& $py -X utf8 $oe llm-paper-rehearsal --configured-model --env-file $envFile
```

앱 토큰은 실제 갱신·계좌검사가 확인되기 전 위 명령에 추가하지 않는다.
NH DEMO 주문은 장중 Paper 검증, 자연 후보, 필수 증거 COMPLETE, 당일 베타, 두 레그 호가,
포지션·미체결·공유 recovery 상태, 다른 전략의 계좌 사용 여부, 종료까지 운영 추적을 모두 확인한 뒤에만 기존 `--demo-orders` 경로를 사용한다.
본 작업은 다음 날 실행을 자동 예약하거나 주문 모드를 활성화하지 않았다.

## 8. 남은 우선순위

1. NH DEMO 일봉 11/09·11/10 제공/페이지 계약을 확인한다. 누락이 지속되면 당일 베타 준비를 중단한다.
2. 앱 실제 실행·토큰 저장 경로 및 갱신 파일을 확인한다. 자동 발급 성공과 별도로 취급한다.
3. 다음 정상 세션에 충분한 완료봉·양 레그 호가를 관측하고 자연 후보의 실제 Claude 두 단계 검토를 확인한다.
4. 뉴스룸 외 지수·거시 사건 커버리지, 실제 계좌 수수료, 자연 후보의 주문 가능성과 체결·복구·청산을 검증한다.

NH 주문·체결·청산과 거래 성과는 **NOT VERIFIED**다. 코드 회귀 및 합성 Paper 성공으로 대체하지 않는다.
