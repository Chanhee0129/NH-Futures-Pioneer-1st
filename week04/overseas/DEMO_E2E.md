# 해외 두 레그 DEMO 운영

`DEMO_API_E2E_SUCCESS`와 `STRATEGY_E2E_SUCCESS`는 독립된 결과다. 2026-11-10에는 전자만 실제 서버에서 검증했다. 실제 전략 진입은 여전히 미승인이다. `demo_run`은 **개발자가 명시적으로 실행하는 제한된 API 시험**이다. 수익 전략 실행기나 자동 반복 주문기가 아니다.

## 데이터와 실행 경계

- `ReadClient`는 주문·정정·취소를 거절한다. `DemoOrderPort`만 고정 `https://apidemo.futures.co.kr/trade/v1/overseas/order`에 쓸 수 있다. `NH_ENV=REAL`, DEMO scope 미확인, 미설정 write flag는 차단한다.
- 인증은 `~/NHFutures/config/config.yaml`의 `paper.overseas`만 사용한다. 국내 `.env`와 앱의 저장 토큰을 대신 사용하지 않는다. 키·계좌번호를 입력 파일이나 명령 인자에 넣지 않는다.
- `catalog`는 NH 마스터에서 실제 월물 코드를 찾고, CME 명세와 NH 상세·만기·세션·호가·계좌를 대조한다. `FCME`는 NH 요청 라우팅 코드다. MYM의 CME Group 내 상장 거래소는 CBOT이며 NH가 반환하는 라우팅 이름과 구분한다.
- OLS 베타의 기준 상품/헤지 상품을 모두 열거한다. 양 방향 회귀는 같은 베타의 역수가 아니다. 1~30 정수 계약 조합을 모두 계산하고 헤지 오차 5%, 총명목 1억원 및 2% 여유를 적용한다. 수익·Z를 보고 수량이나 기준을 바꾸지 않는다.
- API 시험용 노출 베타는 완료된 일별 수익률 최소 80개, 20일 rolling beta 최대 상대편차 50% 이하, R² 0.3 이상을 요구한다. 이는 이번 시험의 사전 위험 필터이며 당일 수렴 전략 검증을 대신하지 않는다. 현재 일봉은 제외한다.
- 전략 적합성에는 별도 intraday 독립 에피소드·비용 차감 OOS가 필요하다. 일별 공적분·ADF 결과와 일별 OOS 잔차 분산만으로 30분 수렴률/기대수익을 만들지 않는다. 현재 `DATA_INSUFFICIENT`다.
- 새 일봉 관측·모델 검증 없이는 이전 거래일 보정을 재사용하지 않는다. 상세 적용일은 **효력 시작일**이며 오늘과 같아야 한다는 뜻은 아니다. 당일 조회와 미래 적용일 차단을 함께 사용한다.

## 실행 명령

저장소 루트 / Python 3.12 / PowerShell. 출력 폴더는 매번 새로 지정한다.

```powershell
python -m venv week04/.venv
& 'week04/.venv/Scripts/python.exe' -m pip install -r week04/overseas/requirements.txt

# 읽기 전용: 실제 지원 상품과 계좌 상태, 일봉/분봉 조회
& 'week04/.venv/Scripts/python.exe' -X utf8 -m week04.overseas.catalog `
  --out week04/data/overseas_validation/discovery_new

# 저장된 실제 관측의 양방향 베타/정수 조합 진단. 주문 없음.
& 'week04/.venv/Scripts/python.exe' -X utf8 -m week04.overseas.pair_selection `
  week04/data/overseas_validation/discovery_new

# 현재 계좌·공개 증거금·수수료·양 방향 주문 가능 수량·호가 재검증
& 'week04/.venv/Scripts/python.exe' -X utf8 -m week04.overseas.demo_run `
  --discovery week04/data/overseas_validation/discovery_new --pair M2K/MYM

# 실제 호가, 가상 체결. NH 주문 엔드포인트 접근 권한 없음.
& 'week04/.venv/Scripts/python.exe' -X utf8 -m week04.overseas.demo_run `
  --discovery week04/data/overseas_validation/discovery_new --pair M2K/MYM --paper

# 명시적으로 승인된 API 시험에만 사용. 재조회 조건 실패 시 주문하지 않는다.
$env:NH_ENV='DEMO'
& 'week04/.venv/Scripts/python.exe' -X utf8 -m week04.overseas.demo_run `
  --discovery week04/data/overseas_validation/discovery_new --pair M2K/MYM --execute

# 미종결 상태 복구: 신규 진입 없이 기존 주문 조회·취소 확인·청산
& 'week04/.venv/Scripts/python.exe' -X utf8 -m week04.overseas.demo_run `
  --discovery week04/data/overseas_validation/discovery_new --pair M2K/MYM --execute --recover

# 자연 신호 관측용 분봉 시각 교정. 실패한 clock.json을 성공으로 바꾸지 않는다.
& 'week04/.venv/Scripts/python.exe' -X utf8 -m week04.overseas.clock_probe `
  --pair M2K/MYM --duration 200 --output week04/data/overseas_validation/clock_new
& 'week04/.venv/Scripts/python.exe' -X utf8 -m week04.overseas.observe `
  --discovery week04/data/overseas_validation/discovery_new --pair M2K/MYM `
  --bar-clock week04/data/overseas_validation/clock_new/clock.json `
  --out week04/data/overseas_validation/observe_new --duration 180

& 'week04/.venv/Scripts/python.exe' -X utf8 -m pytest -q `
  week04/tests 'week04/trading/Opportunity Engine/tests' --tb=short
```

`--paper`와 `--execute`는 동시에 지정할 수 없다. 실제 시장 상황이 달라지면 예시 페어도 차단될 수 있다. 명령 재실행으로 승인 실패를 무시하거나 자동 반복 주문하지 않는다.

Windows C: 임시 저장소가 부족하면 여유 있는 드라이브에 작업용 임시 폴더를 만들고 해당 프로세스의 `TEMP`/`TMP`를 지정한다. 이번 검증도 D:의 Git 제외 폴더를 사용했다. 거래 상태를 삭제해 공간을 확보하면 안 된다.

## 주문·복구의 보장 범위

1. 현재 포지션/미체결과 증거금, 양 레그 주문 가능 수량, 호가 5초·skew 2초, 만기/인도 7일 이내 차단, 정수 헤지와 1억원 한도를 검사한다. NH 기준환율의 조회 시각/거래일을 기록한다. 실시간 거래 가능한 FX 현물 호가로 표기하지 않는다.
2. 실행 ID, `smoke:` candidate ID, 목적·방향·수량·가격 제한·최대 시도 수를 먼저 기록한다. 상태 파일은 fsync 후 원자적으로 교체한다.
3. 첫 레그의 실제 체결 수량·평균가격·서버 체결 ID를 확인한 뒤 두 번째 레그를 보낸다. 두 레그가 원자적으로 체결된다고 가정하지 않는다.
4. 계좌 검사 후 최종 호가로 지정가를 다시 정하고 **wire 전 해당 가격을 durable journal에 기록**한다. 현재 호가에서 1틱, 최초 계획 중간가격에서 10틱 이내다. 시장가·무제한 가격 추격은 없다. 후보/계획 TTL은 30초다.
5. 두 레그가 체결되면 즉시 청산한다. 부분 체결·거절이면 남은 주문을 조회/취소 확인하고 확인된 보유 수량만 청산한다. 새 주문 및 취소 요청 합계 최대 12회, 청산 라운드는 최대 2회다. 주문 timeout은 재전송하지 않는다.
6. 주문내역에서 사라졌다는 이유로 취소 성공을 선언하지 않는다. 불명확한 주문은 `UNKNOWN_ORDER_STATE`/`RECOVERY_REQUIRED`로 남긴다. 재시작은 해당 상태를 먼저 복구한다. 새 진입으로 우회하지 않는다.
7. 청산에는 LLM·뉴스·공개 비용 재다운로드가 필요하지 않다. 이미 청산한 레그의 호가 skew는 남은 레그 청산에 요구하지 않는다. 실제 청산할 상품의 호가 5초, 가격 제한, 계좌 보유/청산 가능 수량 검사는 유지한다.
8. 정상 종료는 체결 수량 균형, 실제 포지션 0, 미체결 0, 예수금 조회가 모두 확인된 때뿐이다. 수수료·기타 비용·결제손익·예탁자산 증감이 체결가격 계산과 일치할 때만 손익 검증 성공이다.

운영 범위는 KST 08:15~23:20, 신규 진입 마감 22:50다. 계획상 시험 종료 시각은 시작 후 120초이며 정상 경로는 체결 직후 청산한다. 종료 시각이 지났다고 포지션이 사라진 것으로 처리하지 않는다. 거래소 휴일·특별 세션은 별도 검증이 필요하다. 공식 NH 모의 안내는 상품별 실제 거래시간과 같다고 명시하므로, 과거의 일률적인 07~24시 안내를 종목별 확인 대신 쓰지 않는다.

가격 제한은 **체결될 가격을 제한**한다. 급변장에서 미체결 포지션의 손실까지 보장하지 않는다. 조회 중단·취소 불명확·가격 제한 밖 이동 시에는 상태를 보존하고 NH 모의계좌에서 수동 확인/복구가 필요하다. 무인 상시 운영은 검증하지 않았다.

현재 실제 runner는 REST 주문내역/잔고를 조회한다. `execution_hint()`는 인증된 O1 소비자가 연결할 수 있는 중복 방지 힌트 인터페이스이며 실제 O1 연결은 이번 실행에서 검증하지 않았다. 힌트 자체로 체결을 확정하지 않는다. 부분 체결·취소 경쟁·장애 재시작은 오프라인 검증이며 이번 실서버 시험에서는 발생하지 않았다.

공유 상태는 저장소 형제 폴더 `nh-overseas-demo-state/<계좌 키 해시>/`에 남는다. 그 루트의 `KILL` 파일은 신규 진입을 차단한다. 해당 위치의 공통 계좌 lock과 모든 git worktree의 Week03 기존 lock을 함께 보유한다. 과거 미종결 상태가 있으면 새 실행을 막는다. 거래 이력 파일을 삭제하지 않는다.

## 이벤트와 LLM

`event_policy.py`는 US_EQUITY / EUR_GBP / EUR_CAD 필수 소스를 분리한다. Fed/BLS를 제거하지 않는다. FX는 해당 중앙은행과 발표 일정도 필요하다. `NOT_APPLICABLE`에 대한 승인된 일정 면제 규칙은 아직 없으므로 임의 면제는 거절한다. 일정 수집 미완성은 INCOMPLETE로 남는다.

BLS RSS/발표 원문/일정은 403이지만 공식 Public API v1/v2는 HTTP 200으로 조회됐다. 과거 시계열은 발표 시각·vintage를 보증하지 않으므로 신규 발표 자료의 대체 증거가 아니다. 원 관측/최초 입수/버전/수정 감지를 보존한다. 프록시·미러·봇 차단 우회는 사용하지 않는다.

BoC RSS 1.0/RDF의 명시적 `dc:date`를 지원한다. ECB의 로컬 CA 체인 문제는 `certifi`의 신뢰 CA를 사용해 TLS 검증을 유지하며 해결했다. ECB 개별 자료 검증 실패는 여전히 PARTIAL이다. 국내 삼성 RSS 시간대 복구 코드는 변경하지 않았다.

Claude Sonnet 5.5 설정과 기존 `provider.py`의 H1/H2/H3·결정론적 정책은 보존했다. 이번 시험의 실제 Claude 호출은 0이다. 새 페어의 전략 승인 어댑터는 intraday qualification과 완전한 이벤트 정책을 검증한 뒤 연결해야 한다. `strategy_permit=True` 같은 boolean만으로 실행할 수 없다. 기존 MES/MNQ Paper 경로와 해외 스모크를 서로 혼용하지 않는다.

## 파일 역할

| 파일 | 역할 |
|---|---|
| `catalog.py` | NH 실제 코드·명세·계좌·일봉·분봉 읽기 전용 탐색 |
| `pair_selection.py` | 양 방향 베타, rolling 안정성, 통계 진단, 정수 배분 |
| `event_policy.py`, `evidence.py` | 상품별 증거 정책, BLS API 버전, RSS/RDF·TLS |
| `demo_risk.py` | 당일 한도·비용·증거금·호가·계좌·청산 사전 검사 |
| `demo_execution.py` | 해외 필드 매핑, durable 상태, 중복 방지, 순차 체결·청산 대사 |
| `paper_smoke.py` | 실제 호가의 가상 주문; NH write 권한 없음 |
| `demo_run.py` | 읽기 전용 기본, 명시적 시험/복구, 공유 계좌 잠금 |
| `clock_probe.py`, `observe.py` | 실제 분봉 시각 검사와 원본 Quant 엔진 관측 |
| `../tests/test_overseas_demo_e2e.py` | 상품·증거·wire·복구·계좌·위험 회귀 검사 |

Week03의 고정 DEMO HTTP transport, strict Decimal/수량 parser, atomic JSON/fsync, OS process lock을 재사용했다. 국내 PairExecutor는 국내 WS provenance와 동시 레그 제출을 전제로 하므로 교체하지 않고 해외 순차 상태기계를 별도 구현했다. Opportunity Engine의 계산·후보·주문 소스는 이 브랜치에서 변경하지 않았다.

실행별 세부 원장과 주문/체결 ID·계좌 값은 Git에서 제외한다. 공유 가능한 집계만 [검증 JSON](../validation/overseas_demo_e2e_20261110.json)에 남긴다.
