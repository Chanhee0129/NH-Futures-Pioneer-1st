# 3주차 기반 원자재 방향성 전략 — MGC / MCL 단일 종목, NH 해외 DEMO 전용

브랜치 `feat/week03-competition-saed-mgc-mcl`. 기존 `week03/run.py`(MCLZ26 + 상원 Polymarket 확률)와 week04 제출물은 수정하지 않았고,
검증된 부분만 작은 어댑터로 재사용한다. **실계좌 주문 경로는 존재하지 않는다.**

> 결론부터: 실행 기술은 NH DEMO 실주문으로 검증됐다(`TECH_GO`). 예측력은 검증되지 않았다(`EDGE_INSUFFICIENT`, **NO VERIFIED EDGE**).
> 따라서 주문 모드는 1계약 한정 `EXPERIMENTAL_DEMO`이며, 이 문서의 어떤 수치도 "수익이 난다"는 주장이 아니다.

## 1. 무엇을 거래하나

| | 주력 | 보조 |
| --- | --- | --- |
| CME 상품 | Micro Gold (COMEX) | Micro WTI Crude (NYMEX) |
| NH 주문 심볼(마스터에서 동적 확정) | `MGCZ26` | `MCLF27` (Z26은 만기 7일 이내라 자동 제외) |
| 계약 단위 / 틱 | 10 oz, 0.10 USD/oz = 1 USD | 100 bbl, 0.01 USD/bbl = 1 USD |
| 인도 | 실물(최초통지일 2026-11-30) | 현금 |
| NH 거래시간 응답 | 08:00~07:00 KST | 08:00~07:00 KST |
| 2026-11-12 15:15 KST 호가 | 3984.0 / 3984.2 (3×2) | 85.15 / 85.17 (4×5) |
| 증거금(공시) / 수수료 | 2,209 USD / 편도 2 USD (계좌 차감 실측 일치) | 926 USD / 편도 2 USD |
| 신규 주문가능수량 | 매수·매도 45 | 매수·매도 107 |

한 번에 한 종목 1계약만 보유한다. 페어·스프레드·양방향 동시 보유는 없다. `HTI`, `FDXS`, `MHI`는 유니버스에 넣을 수 없다(설정 검증에서 거부).
운용 시간은 KST **15:00 진입 시작 / 17:50 신규 진입 중단 / 17:55 청산 / 18:00 종료**이며 week04의 `15:45/22:30/23:00`(`week04/overseas/market.py:79`)을 상속하지 않는다.

## 2. 기준 코드에서 확인한 결함과 처리

| 근거 | 내용 | 이 브랜치의 처리 |
| --- | --- | --- |
| `week03/run.py:41` | `NH_SYMBOL = "MCLZ26"` 고정 | `market/contracts.py`가 NH 마스터·만기·상품상세·호가로 심볼을 확정, 기대 심볼과 다르면 그 종목 차단 |
| `week03/run.py:580`, `:1820` | 민주당 상원 Polymarket 확률이 방향 신호 | 종료된 선거 시장은 `research/polymarket.py:is_excluded`로 배제, 어떤 주문에도 쓰지 않음 |
| `week03/run.py:1107` | `--daily-loss-usd` 기본 0 = 무제한 | 손실 한도 0 이하·500 초과는 설정 로드 단계에서 거부(기본 150 USD) |
| `week04/overseas/market.py:79` | 진입 15:45~22:30, 청산 23:00 | `config/default.json`의 15:00/17:50/17:55/18:00을 독립 적용 |
| `week04/overseas/demo_execution.py` | 두 레그 전용 실행기 | 재사용: `DemoOrderPort`(DEMO 전용 지정가 주문), `history_rows`, `positions`. 두 레그·헤지비율·Z-score 로직은 사용하지 않음 |

재사용한 검증 부품: week03 고정 호스트 전송기(`week03/archive/src/execution/nh_demo.py:20` `https://apidemo.futures.co.kr`, 리다이렉트 거부),
`process_lock`·`atomic_json`, week04 `catalog.discover`·`account_snapshot`·`public_costs`·`book`(호가 TTL 5초)·봉 시각 검증(`verify_clock`)·공유 계좌 잠금.

## 3. 구조

```
week03/competition/
  config/default.json      유니버스, 시간창, 위험 한도, 비용, 가설 DSL, LLM·이벤트 설정
  market/                  contracts(계약 확정) · bars(완료 1분봉, 5분봉) · features(결정적 지표표)
  strategy/hypotheses.py   H0 WAIT / H1 Trend / H2 Breakout-Pullback / H3 이벤트 가중, 손절·목표·트레일링, 종목 선택
  research/                factors(팩터 DSL) · backtest(워크포워드·스트레스·엣지 판정) · studies(탐색 연구)
                           · polymarket(Gamma/CLOB, 선행성 검정) · llm_replay(B3)
  review/llm.py            비동기 자문형 LLM 검토(Indicator/Pattern/Trend/Risk + 가설 생성 + 이벤트 + 결정 검토)
  execution/               broker(DEMO·Paper 어댑터) · machine(주문 상태기계·복구) · runner(실시간 루프)
  preflight.py, cli.py     읽기 전용 점검과 서명된 readiness, 9개 명령
  tests/                   오프라인 테스트(가짜 브로커 장애 주입, 가짜 시계 루프 통합, 후보 엔진 포함)
  results/, screenshots/   마스킹한 증거. 원시 주문번호·시세·상태는 runtime/(git 제외)에만 남는다
```

### 가설 (논문 방법론의 반영 범위)

- **QuantAgent (arXiv:2509.09995)** — Indicator / Pattern / Trend / Risk 네 역할을 LLM 검토 스키마에 반영했다. 로컬의 `week04/overseas/quantharness.py`는 그 방법론을 참고한 별도 구현이며 논문 자체가 아니다. RSI·MACD·EMA·ATR·VWAP 등 모든 수치는 `market/features.py`가 계산하고 모델은 계산하지 않는다.
- **From Hypotheses to Factors (arXiv:2604.26747)** — 진입 조건을 팩터 DSL 문자열로 명시(`config/default.json`), 가설마다 반증 기준을 두고(`research/backtest.py:REGISTRY`), 평가한 모든 파라미터 조합을 `experiments.jsonl`에 추가만 하며, 일자 k의 파라미터는 k 이전 날짜만으로 고르는 확장형 워크포워드로 OOS를 만든다. 논문의 암호화폐 성과는 이 전략의 성과가 아니다.
- **LLM as a Risk Manager (arXiv:2602.07048)** — 원 논문은 예측시장 간 관계를 다뤘고 원유·금 선물 수익을 증명하지 않았다. 여기서는 Polymarket 확률 변화가 선물 수익률을 통계적으로 선행하는지 검정(Bonferroni 보정)하고, 통과한 경우에만 H3가 H1/H2 가중을 바꾼다.

| 가설 | 조건(요약) | 반증 기준 |
| --- | --- | --- |
| H0 WAIT | 아래 어느 것도 성립하지 않거나 기대 보상이 왕복 비용의 2배 미만 | — |
| H1 Trend | EMA9/21·5분 EMA·5/15분 수익률·MACD 히스토그램·VWAP 방향·동시간대 거래량 분위·변동성이 모두 같은 방향으로 **처음** 정렬된 봉 | OOS 거래당 순손익 95% 상한 < 0 |
| H2 Breakout/Pullback | 30분 고저 돌파(거래량 분위 조건)를 **기록만** 하고, 되돌림 후 지지 확인 또는 연속 종가 유지 + 신고가 종가일 때만 진입. 돌파 봉 자체는 사지 않음 | 동일 |
| H3 Event | 검증된 이벤트(`EVENT_VERIFIED`)만 H1/H2 가중을 강화·약화. 미검증이면 H1/H2는 그대로 | 선행성 검정 통과 시장 없음 |

손절은 ATR 손절과 가설 무효화 수준(H1: EMA21, H2: 돌파 레벨) 중 **진입가에 더 가까운 쪽**을 틱 그리드로 올림, 최소 8틱·최대 40틱. 목표는 R 배수, +1R 이후 ATR 트레일링, 최대 보유 40분.
개장 돌파(ORB)와 17시 런던 개장 효과는 `research/studies.py`에서 **검증 대상 후보**로만 다뤘고 거래 규칙에 넣지 않았다.

### LLM은 주문을 막지도 만들지도 않는다

- 정량 엔진이 신호를 내면 주문은 바로 진행되고, 같은 순간 LLM 검토가 큐에 들어간다(`review/llm.py`, 워커 스레드, 큐 4, 중복 억제, 캐시 300초, 최소 간격 45초, 호출 한도 40, 타임아웃 30초).
- 출력 스키마에는 가격·수량·손절·증거금·주문번호 필드가 없다(테스트로 고정). 기록 모드는 `SHADOW`.
- 인용한 `evidence_id`가 입력에 없거나, 반대 근거 없이 `OPPOSE`하거나, 입력 없이 이벤트를 검증됐다고 쓰면 `INVALID`로 표시한다.
- 만기·장 종료·상품 불일치·이중 주문·시세 장애 같은 거래 불가 조건은 LLM이 아니라 결정적 게이트가 막는다. 모델·Polymarket이 죽어도 청산과 계좌 대사는 그대로 돈다.

## 4. 주문 상태기계

`PREFLIGHT → WARMUP → READY → INTENT → SUBMITTED → ACK → PARTIAL/FILLED → MANAGE → EXIT/CANCEL → BROKER_RECONCILED_FLAT → READY`

- 주문마다 안정적인 로컬 키(`<run>-T<n>-entry`, `-close-<k>`)를 쓰고 **전송 전에** 디스크에 기록한다. 같은 키는 두 번 보내지 않는다.
- 진실의 원천은 REST 주문내역·포지션·미체결이다. 응답을 못 받은 주문은 조회로 대조하며 재전송하지 않는다.
- NH DEMO는 취소된 해외 주문을 주문내역에서 지운다(감사 F36). 취소를 요청했고, 미체결이 0이며, 계좌 포지션이 원장의 체결 합과 정확히 같을 때만 취소로 본다.
- 청산 주문이 체결되지 않으면 평탄으로 기록하지 않는다. `RECOVERY_REQUIRED`로 멈추고 수동 청산 안내를 출력한다.
- 주문 직전 재확인(DemoBroker): 시간창, KILL 파일, 계좌 평탄·미체결 0, 만기, 신선한 호가(5초), 스프레드 ≤ 4틱, 잔량, 가격 보호(신호가 ±15틱), 명목 ≤ 1억원, 증거금, 주문가능수량, 손실 한도(−150 USD)·연속 손실 3회·쿨다운 5분·일 6회.
- 손절·목표는 서버 스톱이 아니라 약 1~2초 주기 호가 감시 후 1틱 유리한 지정가로 낸다. 갭이 나면 손절가보다 불리하게 체결될 수 있다.
- 같은 계좌의 week03/week04 러너와 `nh-overseas-demo-state/<계정>/account.lock`을 공유해 동시에 두 루프가 돌 수 없다.

## 5. 실행 방법 (PowerShell, 저장소 루트에서)

```powershell
$py = 'week04/.venv/Scripts/python.exe'      # Python 3.12, pip install -r week04/overseas/requirements.txt
$env:NH_ENV = 'DEMO'                          # NH 인증: ~/NHFutures/config/config.yaml (paper.overseas), Claude 키: week04/.env
$d = 'week04/data/overseas_validation'
$day = Get-Date -Format yyyyMMdd
```

**1) 점검 (14:30 이전, 전부 읽기 전용)**

```powershell
& $py -X utf8 -m week03.competition check
# 계약·호가·주문가능수량 탐색 → 봉 시각 검증(300초) → 과거 분봉
& $py -X utf8 -m week04.overseas.catalog --out "$d/discovery_${day}_mgcmcl" --roots MGC,MCL --months 202612,202701,202702 --min-days 7
& $py -X utf8 -m week04.overseas.stream --out "$d/clock_${day}_mgcmcl" --duration 300 --roots MGC,MCL --discovery "$d/discovery_${day}_mgcmcl/discovery.json"
& $py -X utf8 -m week04.overseas.market_data calibrate --capture "$d/clock_${day}_mgcmcl/capture.jsonl" --out "$d/clock_${day}_mgcmcl/clock.json" --roots MGC,MCL --discovery "$d/discovery_${day}_mgcmcl/discovery.json"
& $py -X utf8 -m week04.overseas.market_data history --out "$d/history_${day}_mgcmcl" --days 30 --max-pages 200 --roots MGC,MCL --discovery "$d/discovery_${day}_mgcmcl/discovery.json"
# 서명된 readiness (당일만 유효, 주문 0건)
& $py -X utf8 -m week03.competition preflight --clock "$d/clock_${day}_mgcmcl/clock.json"
# 워크포워드 연구와 엣지 판정 (선택: --llm-env week04/.env 로 B3 리플레이)
& $py -X utf8 -m week03.competition research --history "$d/history_${day}_mgcmcl" --discovery "$d/discovery_${day}_mgcmcl/discovery.json"
```

봉 시각 검증 파일은 24시간만 유효하다. 2026-11-12 15:12 KST에 만든 파일은 11-13 15:12에 만료되므로 대회 당일 14:30 이전에 다시 만든다.

**2) 시작**

```powershell
# 모의 체결(주문 엔드포인트 미사용)
& $py -X utf8 -m week03.competition paper --history "$d/history_${day}_mgcmcl" --edge-mode EXPERIMENTAL_DEMO --llm-env week04/.env
# NH DEMO 1계약 왕복 주문 테스트(전략 신호 아님)
& $py -X utf8 -m week03.competition demo --roundtrip MGC --demo-orders
# NH DEMO 전략 실행: --demo-orders 가 없으면 주문 없이 관찰만 한다
& $py -X utf8 -m week03.competition demo --demo-orders --edge-mode EXPERIMENTAL_DEMO --history "$d/history_${day}_mgcmcl" --llm-env week04/.env
```

`--edge-mode`의 기본값은 `VERIFIED_ONLY`(검증된 셀만 거래)다. `EXPERIMENTAL_DEMO`는 엣지가 `INSUFFICIENT`인 셀까지 1계약으로 거래하고 `FAIL` 셀은 거래하지 않는다.

**3) 중단·복구**

```powershell
New-Item -ItemType File week03/competition/runtime/STOP          # 보유분 청산 후 루프 종료 (다음 시작 전에 삭제)
New-Item -ItemType File D:\PycharmProjects\nh-overseas-demo-state\KILL   # 신규 진입만 차단, 보유분은 규칙대로 청산
& $py -X utf8 -m week03.competition health --account             # 심박 + 계좌 포지션·미체결·평가금액(읽기 전용)
& $py -X utf8 -m week03.competition recover                      # 보고만
& $py -X utf8 -m week03.competition recover --demo-orders        # 미종결 실행을 조회로 대사하고 취소·청산(재진입 없음)
```

**4) 사후 보고**

```powershell
& $py -X utf8 -m week03.competition report                       # results/<run>/ 에 마스킹한 원장, pnl.csv, summary.md
& $py -X utf8 -m pytest -q week03/competition/tests
```

실행 폴더 `runtime/<run>/`에 `signals.jsonl`, `events.jsonl`, `orders.jsonl`, `fills.jsonl`, `positions.jsonl`, `risk.jsonl`, `llm_reviews.jsonl`,
`health.json`, `valuation_start.json`, `summary.json`이 남는다. 대회 성적은 `valuation_start`(15:00 이후 첫 조회)와 `valuation_end`(종료 시 조회)의
`tot_acc_aset_wth_amt`(NH 예탁자산 조회값, 복원값 아님) 차이로 본다.

## 6. 연구 결과 (2026-11-12 기준, `results/research_20261112/`)

데이터: NH DEMO 1분봉, MGC 22거래일·MCL 17거래일의 15~18시(NH가 제공한 최대 범위, 중복·충돌·무거래 봉 0). 체결 모형: 신호 봉 다음 봉 시가 ± 반스프레드 + 1틱 슬리피지, 수수료 별도(호가 비용 이중 공제 없음), 손절·목표가 한 봉에 겹치면 손절 우선.

| 셀 | OOS 거래 | 승률 | 거래당 순손익(USD) | 95% 구간 | 판정 |
| --- | ---: | ---: | ---: | --- | --- |
| MGC:H1 | 38 | 39% | −5.26 | −16.48 ~ +5.96 | INSUFFICIENT |
| MGC:H2 | 41 | 22% | −14.27 | −23.05 ~ −5.49 | **FAIL** |
| MCL:H1 | 30 | 30% | −6.97 | −15.51 ~ +1.57 | INSUFFICIENT |
| MCL:H2 | 32 | 9% | −12.06 | −16.26 ~ −7.86 | **FAIL** |

- "과거 성적이 양수인 파라미터가 있을 때만 거래"하는 게이트형 워크포워드는 모든 OOS 일자에 H0(무거래)를 골랐다. 즉 정량 규칙 스스로의 결론도 **거래하지 않는 것**이다.
- MGC:H1은 비용 전 손익이 −48 USD(38거래)로 0에 가깝고, 수수료 152·스프레드 114·슬리피지 76 USD가 손실의 대부분이다. 비용을 이길 근거가 없다.
- 스트레스(추가 슬리피지 0~3틱, 지연 1~20초, 다음 봉 거래량 하한, 수수료 2배)에서도 부호가 바뀌는 셀은 없다.
- B0 무거래 0 / B1 가격 퀀트(단일 포지션) 74거래 −491 USD, 거래당 −6.64 (95% −13.05 ~ −0.22) / B2는 검증된 이벤트가 없어 B1과 동일 / B3는 아래 / B4(3주차 선거 규칙)는 시장이 종료돼 재현하지 않았고 주문에도 쓰지 않는다.
- 탐색 연구: 17시 이후 변동성은 MCL에서 1.32배로 유의하게 커지고(MGC 1.05배, 유의하지 않음), 16:30~17:00 방향 추종과 15:00~15:14 개장 범위 돌파는 비용 차감 후 평균이 음수이며 구간이 0을 포함한다.

**EDGE_STATUS = INSUFFICIENT (NO VERIFIED EDGE).** 이 상태에서 주문을 내는 것은 실행 경로 검증 목적의 `EXPERIMENTAL_DEMO`일 뿐이다.

## 7. 이벤트(Polymarket)

Gamma API는 정상(활성 시장 884개 중 MGC 관련 352, MCL 관련 259개 매칭: 연준 12월 금리, 이란·호르무즈, 원유 신고가 등). 가격 이력 API(`clob.polymarket.com`)는 이 네트워크에서
HTTP 451로 차단되어 분 단위 이력을 받을 수 없었고, 우회하지 않았다. 선행성 검정을 할 수 없으므로 상태는 `EVENT_API_UNAVAILABLE` → H3는 `EVENT_UNVERIFIED`이며
어떤 신호도 바꾸지 않았다. 2026 상원·하원 선거 시장은 배제 목록으로 걸러낸다.

## 8. 거래 빈도 분석과 진입 구조 후보 (연구 전용)

상세: [results/candidate_research_20261112/README.md](results/candidate_research_20261112/README.md).

- H1의 조건별 통과율·단독 차단 봉 수·시간대별 분포·매수/매도 비대칭·신호 누락 사유를 `research/frequency.py`로 측정했다. H1은 과거 기준 하루 5.5건(MGC)·8.1건(MCL) 발화하고 2.8건·3.4건이 거래된다. 최초 진입 제한은 빈도 저하의 주원인이 아니다(조건 지속 평균 1.7~2.2봉).
- 후보 4종은 `config/candidates.json`·`strategy/candidates.py`에만 있고 실시간 러너는 읽지 않는다: H1S(필수 추세 + 보조 점수), H1C(눌림목·모멘텀 확장 재진입), H1SC(재진입 + 점수), H2R(돌파 후 재확인 개선형).
- 같은 기간·비용·워크포워드 비교(`research/candidates_eval.py`)에서 **어느 후보도 현행 H1을 이기지 못했다.** 거래는 늘지만 거래당 손실이 −9 ~ −13.6 USD로 커진다(현행 −5.3 / −7.0). DEMO 적용 후보 없음.
- 독립 실행 테스트(`execution/replay.py`): 기록된 하루를 실제 러너 루프에 흘려 1계약·단일 포지션·주문 키 유일·15:00~17:50 진입·17:55 청산·손실 한도·평탄 종료를 원장으로 확인한다. NH 접속·계좌 잠금 없이 돌며 실행 중인 러너와 무관하다.

```powershell
& $py -X utf8 -m week03.competition.research.candidates_eval --history "$d/history_${day}_mgcmcl" --discovery "$d/discovery_${day}_mgcmcl/discovery.json"
& $py -X utf8 -m week03.competition.execution.replay --history "$d/history_${day}_mgcmcl" --discovery "$d/discovery_${day}_mgcmcl/discovery.json" --day 2026-11-11 --engine H1C
```

## 9. 2026-11-12 DEMO 리허설 결과 (`results/demo-20261112T064159-ccc7/`)

NH 해외 DEMO, `EXPERIMENTAL_DEMO`, 1계약. 15:41:59 KST에 시작해 18:00:05에 `COMPLETED`로 끝났다. 첫 실행은 15:41에 `block()` 키워드 충돌로 주문 전 중단됐고(커밋 `3f7fdb9`에서 수정), 그 전 구간(15:00~15:42)은 거래하지 않았으며 소급하지 않았다.

| # | 진입~청산 (KST) | 종목 | 가설·방향 | 진입 | 청산 | 사유 | 총손익 | 수수료 | 순손익 USD |
| --- | --- | --- | --- | ---: | ---: | --- | ---: | ---: | ---: |
| 1 | 15:50:05~15:53:22 | MGCZ26 | H1 매도 | 3976.1 | 3971.4 | 목표가 | 47 | 4 | +43 |
| 2 | 16:11:05~16:32:32 | MGCZ26 | H1 매도 | 3970.1 | 3963.1 | 목표가 | 70 | 4 | +66 |
| 3 | 17:12:05~17:21:49 | MGCZ26 | H1 매도 | 3963.7 | 3958.5 | 목표가 | 52 | 4 | +48 |
| 4 | 17:30:06~17:30:24 | MCLF27 | H1 매수 | 86.35 | 86.21 | 손절 | −14 | 4 | −18 |
| 5 | 17:41:04~17:47:20 | MGCZ26 | H1 매도 | 3951.7 | 3945.5 | 목표가 | 62 | 4 | +58 |
| 합계 | | | | | | | 217 | 20 | **+197** |

- **계좌 대사**: 예탁 조회 총자산 99,952.25 → 100,149.25 USD(+197.00), 청산손익 −3.75 → 213.25(+217.00), 수수료 44 → 64(+20.00). 전략 장부와 1센트까지 일치한다. MCL 수수료도 왕복 4 USD로 실체결에서 확인됐다.
- **주문**: NH 주문 요청 10건, 접수 10건, 미확인 주문·복구 진입 0건. 거래마다 `BROKER_RECONCILED_FLAT`으로 끝났다.
- **종료 안전**: 마지막 진입 17:41, 17:50 이후 신규 진입 없음, 17:55 시점 보유 없음. 18:00:05(러너)와 18:00:36(별도 `health --account` 조회) 모두 포지션 0, 미체결 0.
- **신호 40건**: 거래 5건, 보유 중이라 건너뜀 10건, 쿨다운 6건, 미거래 19건(H2 FAIL 셀 11건, 기대 보상이 왕복 비용의 2배 미만 8건). MGC H1 매도 10건 중 4건, MCL H1 매수 13건 중 1건을 거래했고 H2 17건은 한 건도 거래하지 않았다.
- **LLM(SHADOW, 주문 권한 없음)**: 19회 호출, 실패 0, 지연 중앙값 12.7초, 추정 비용 0.49 USD. 신호 검토 11건은 모두 `CAUTION`, 맥락 검토 8건은 `NO_OPINION` 7건과 `CAUTION` 1건. 주문 경로는 한 번도 LLM을 기다리지 않았다.
- **이벤트**: Polymarket 가격 이력이 계속 HTTP 451이라 `EVENT_API_UNAVAILABLE`, H3는 발동하지 않았다.
- 차트: `screenshots/session_demo-20261112T064159-ccc7.png`, `screenshots/summary_demo-20261112T064159-ccc7.png`.

**해석**: 이 결과는 실행 경로(신호 → 주문 → 목표·손절 청산 → 계좌 대사 → 시간 종료)가 실제 DEMO 서버에서 설계대로 동작한다는 증거다. 수익성의 증거는 아니다. 이날 15:45~18:00에 금은 3,979에서 3,936으로 거의 한 방향으로 내렸고 H1 매도 4건이 모두 그 흐름 안에 있었다. 같은 규칙의 워크포워드 OOS는 MGC 38거래에서 거래당 −5.26 USD(95% 구간 −16.48 ~ +5.96)이며, 5거래를 더해도 판정은 `EDGE_INSUFFICIENT`에서 바뀌지 않는다.

## 10. 한계

- 표본은 NH가 제공한 22/17거래일뿐이다. 과거 호가가 없어 스프레드는 2026-11-12 관측값(중앙 2틱, 90% 3틱)을 고정 적용했다.
- 1분봉으로는 초 단위 지연을 정확히 재현할 수 없어 지연 스트레스는 다음 봉 내 선형 보간 근사다.
- 손절은 클라이언트 감시 방식이라 REST 장애나 급변 시 지정 손절보다 불리해질 수 있다(45초 이상 호가를 못 받으면 청산을 시도한다).
- 수수료는 MGC 1계약 왕복에서 계좌 차감 4 USD(편도 2 USD)로 확인했다. MCL도 2026-11-12 리허설의 1계약 왕복에서 4 USD로 확인했다.
