# 4주차 · 복수상품·스프레드 전략

## 최종 구성 (2026-11-12 갱신, 해외 DEMO · 2026-11-13 KST 15~18시 대회용)

상세 검증 기록은 [QUANTHARNESS_INTRADAY_20261112.md](QUANTHARNESS_INTRADAY_20261112.md), 실행 명령은 [overseas/COMPETITION.md](overseas/COMPETITION.md),
산출물은 `results/`(백테스트·DEMO 실행 원장 집계)와 `screenshots/`(렌더링한 실행 요약·차트)에 있다.

### 전략

- **상품**: CME Micro E-mini Russell 2000 `M2KZ26`(기준) / Micro E-mini Dow `MYMZ26`(헤지), NH 라우팅 `FCME`, 만기 2026-12-18. 정수 헤지 **M2K 2 : MYM 1**.
- **A. Spread Mean Reversion (채택, 기존 4주차 전략)**. 완료 1분봉 수익률로 60개 OLS 베타 $\beta$를 추정하고, 기준가 $P^A_0, P^B_0$에 대한 누적수익률 스프레드
  $s_t = \dfrac{P^A_t}{P^A_0}-1-\beta\left(\dfrac{P^B_t}{P^B_0}-1\right)$ 의 과거 60봉 평균·표준편차로 $z_t=(s_t-\mu)/\sigma$를 만든다.
  $2.0\le|z_t|<3.5$ 에서 진입($z>0$: M2K 매도·MYM 매수 = SHORT_SPREAD, $z<0$: 반대), 진입 시 고정한 $\mu,\sigma,\beta_{eff}$로
  $z$가 0.5 이하로 돌아오면 목표 청산, 3.5 이상이면 손절, 1,800초 보유 또는 17:55 강제 청산. 재무장 $|z|\le1.0$, 쿨다운 60초.
  진입 조건에 **기대이익 > 1.5 × (왕복 수수료 + 호가차 + 1틱 슬리피지)** 비용 필터가 포함된다.
- **B. Relative Momentum (비교만, 미채택)**. $m_t=(s_t-s_{t-10})/\sigma$, $|m_t|\ge1.0$이고 $|z_t|\ge0.5$이며 부호가 같을 때 괴리 방향으로 진입,
  $m_t$ 부호 반전·1σ 역행·보유 한도·강제 청산으로 종료. 14거래일 15~18시 백테스트에서 비용·사이징 게이트를 통과한 진입이 0건이라 성능을 측정하지 못했다.
  두 전략은 LLM 판단으로 전환하지 않으며 각각 독립적으로 검증한다.
- **LLM(Claude Sonnet 5.5)의 역할**: 정량 후보가 생긴 뒤 **후보당 1회** 호출되는 QuantHarness형 검토(`overseas/quantharness.py`).
  입력은 엔진이 계산한 지표표(RSI·MACD·모멘텀·추세·돌파/반전·변동성·거래량·반감기)·후보 방향/수량·실행 Z·실제 비용·남은 거래시간·포지션/위험 상태이고,
  출력은 `decision(ALLOW|VETO|DEFER)`, `market_regime`, `reason`, `evidence`, `counter_evidence`, `evidence_timestamp`, `confidence`, `review_valid_until` JSON이다.
  ALLOW만 엔진 재검사로 넘어가며 모델은 거래를 만들거나 가격·수량·목표·손절을 바꾸지 못한다. 호출 실패·시간 초과는 후보 포기로 처리되고 기존 포지션 청산은 영향을 받지 않는다.

### 선행연구

- QuantHarness (arXiv:2509.09995, [코드](https://github.com/Y-Research-SBU/QuantHarness)): 지표·패턴·추세·위험 에이전트를 분리한 LLM 가격 분석. 여기서는 네 관점을 한 번의 구조화 호출로 압축하고 수치 계산은 전부 결정적 코드가 맡는다.
- QuantRocket calspread ([코드](https://github.com/quantrocket-codeload/calspread)): 스프레드 정의·베타 헤지·비용 차감 평가의 참고.
- 팀 4주차 Opportunity Engine / LLM Bridge / 해외 두 레그 실행기(11/10 M2K/MYM DEMO E2E)와 11/11 국내 검증 결과를 그대로 재사용했다.

### 상품 특성 (2026-11-12 NH DEMO 실측)

| 상품 | 승수 | 틱/틱가치 | 통화·인도 | 증거금(USD) | 수수료(편도, 공개요율) | 15~18시 KST 호가 잔량 |
| --- | ---: | --- | --- | ---: | ---: | --- |
| M2KZ26 | 5 USD/pt | 0.1 / 0.5 USD | USD·현금 | 1,249 | 2 USD | 2~6계약 |
| MYMZ26 | 0.5 USD/pt | 1 / 0.5 USD | USD·현금 | 1,692 | 2 USD | 2~6계약 |

거래시간은 NH 응답 08:00~07:00 KST(Globex). 15~18시는 시카고 00~03시로 가장 얇은 시간대라 마켓어블 지정가도 5~20초 뒤에 체결되거나 미체결될 수 있다.
MCL–NG(일별 베타 −0.05, NG는 full-size·실물인도), MGC–SIL(SIL 미상장), MNQ–MES(1억원 명목 한도 초과)는 탈락했다.

### 실행 방법

```powershell
$py = 'week04/.venv/Scripts/python.exe'   # Python 3.12, pip install -r week04/overseas/requirements.txt
$env:NH_ENV = 'DEMO'                       # NH 인증: ~/NHFutures/config/config.yaml paper.overseas / Claude: week04/.env
# Paper(주문 없음): 당일 탐색 → 시각 검증 → 15:00~17:55 전략 실행
& $py -X utf8 -m week04.overseas.competition --llm-env week04/.env --duration 7200
# 승인된 범위에서만: NH DEMO 주문 허용
& $py -X utf8 -m week04.overseas.competition --llm-env week04/.env --duration 7200 --demo-strategy-orders
# 백테스트 재현 (최근 14거래일 15~18시)
& $py -X utf8 -m week04.overseas.window_backtest --history <history_dir> --discovery <discovery.json> --clock <clock.json> --out <out> [--llm-env week04/.env]
& $py -X utf8 -m pytest -q week04/tests 'week04/Opportunity Engine/tests'
```

### 2026-11-12 검증 결과 요약

- DEMO 두 레그 신규주문·체결·청산·손익 대사: **성공**(M2K 2·MYM 1 진입 후 청산, 순 −8.5 USD). 30초 TTL·청산 envelope·복구 키 결함을 수정했다.
- 14거래일 15~18시 워크포워드: Mean Reversion(비용 필터) 5거래 승률 20% 순 **−52.5 USD**, 비용 필터 해제 22거래 **−358 USD**, Momentum 0거래,
  Quant+LLM VETO는 5건 모두 VETO(회피 손실 57 USD, 포기 이익 4.5 USD). **어느 변형도 양(+)의 기대치가 검증되지 않았다.**
- 자연 후보→Claude→NH 전략 주문 경로는 Paper로만 검증(11/12 09:20 관측 Z −0.18~0.78, 후보 0). 실제 전략 주문은 승인 범위가 없어 제출하지 않았다.

---

**어제 하루 고정 5거래일 분석:** [일회성 수집·분석 명령](PIPELINE_RUN.md#고정-5거래일-기준으로-어제-하루-분석)을 사용한다. `--evaluation-date 2026-11-10`은 11/3·4·5·6·9를 기준으로 11/10을 평가하며, 60봉 비교·실시간 반복 관측·LLM·주문은 실행하지 않는다. 현재 매매 설정과 별도의 과거 가격 분석이다.

**현재 국내 운용 설정(2026-11-11):** 삼성전자 `A116C000`·미니코스피200 `A056C000`의 **2026년 12월물**을 사용한다. 만기는 두 종목 모두 12월 10일이다. Z 기준은 이전 완료 1분봉 **60개**, 최대 보유는 **60분**이며, **LLM 검토를 켜고 기본 자동 위험 정책의 비용·수익성 필터를 끈다.** `daily_beta_window: 20`으로 12월물의 일별 수익률 베타를 준비하며 11월물 베타는 재사용하지 않는다. 실행과 5거래일 분봉 병행 분석 명령은 [통합 실행 안내](PIPELINE_RUN.md#12월물-60봉-운용과-병행-분석)를 따른다.

M2K/MYM 재보정은 [2026-11-10 재보정 결과](M2K_MYM_RECALIBRATION_20261110.md)와 [재현 명령](overseas/RECALIBRATION.md)을 따른다. 실제 정렬 분봉 58,284개·216개 설정을 비교했지만 충분한 독립 OOS 표본을 확보하지 못했다. **Z=2.0·lookback 60·목표 0.5·손절 3.5를 유지하며 전략 주문 자격은 부여하지 않는다.** 실제 Paper 관측은 후보 0건, Claude 호출 0건, NH 신규 주문 0건이다.

M2K/MYM 전략 연결은 [전략 E2E 운영 안내](overseas/STRATEGY_E2E.md)와 [2026-11-10 검증 결과](OVERSEAS_STRATEGY_E2E_20261110.md)를 따른다. 기존 Quant 계산과 국내 실행기는 그대로 사용한다. 분봉 시각 검증·해외 전략 연결·실제 Paper 관측을 추가했으며, 실행 가능한 호가/PIT를 포함한 OOS 표본 부족으로 **STRATEGY_E2E_SUCCESS는 NOT VERIFIED**다. 과거 DEMO API 왕복 성공과 구분한다.

해외 확장은 [해외 DEMO E2E 보고서](OVERSEAS_DEMO_E2E_20261110.md)와 [별도 운영 명령](overseas/DEMO_E2E.md)을 따른다. 11/10 M2K/MYM 실제 DEMO 두 레그 스모크의 체결·청산·계좌 대사는 성공했다. 자연 Quant 신호·Claude 기반 해외 전략은 아직 미검증이며 국내 실행 명령과 분리한다.

2026-11-10 2차 검증은 [후보 0건·인증·일봉 신선도 보고서](PHASE2_READINESS_20261110.md)를 따른다. 해당 검증 환경에서 자동 발급 DEMO 계좌 조회와 합성 삼성 후보의 실제 Claude→Paper는 성공했지만, 일봉은 11/06까지만 반환되어 최신 베타 준비가 차단됐다. 현재 사용자 환경에서도 같은 상태인지는 실행 시 확인해야 한다. 실제 시장 후보의 NH 주문·체결·청산은 미검증이다. `diagnose-candidates`는 저장 원장만 분석하며, `llm-paper-rehearsal`은 NH 통신 없이 합성 후보를 가상 체결까지 검사한다.

2026-11-10 RSS 시간대 오류 수정과 실제 HTTP·Claude·NH 검증 결과는 [RSS 검증 기록](RSS_FIX_VALIDATION_20261110.md)에 구분해 기록한다. 과거 계좌 조회 성공은 현재 토큰의 유효성을 보장하지 않는다. 실행·회귀 검사는 Python 3.11 이상을 사용한다.

**삼성전자 주식선물–미니코스피200 선물의 베타 조정 스프레드**를 먼저 구현하고, 이후 SK하이닉스로 확장합니다. 실행은 **[삼성전자 실행 안내](<Opportunity Engine/SAMSUNG_SETUP.md>)**를 먼저 참고합니다.

현재 [Opportunity Engine](<Opportunity Engine/README.md>)은 **시세 → 규칙 후보 → 선택적 Claude 검토 → 최신 가격·계좌 재검사 → 주문·청산**을 연결합니다. `python -X utf8 week04/run.py`는 기본적으로 LLM 검토와 가상 주문을 사용하며, `--demo-orders`를 추가하면 NH 모의계좌에 주문합니다. **`--no-llm`은 뉴스 수집·모델 호출 없이 규칙 후보를 직접 재검사해 주문**하고, `--llm`은 Claude 검토를 다시 사용합니다. 두 모드 모두 동시에 한 페어만 보유하고 정상 청산 확인 후 자동 재진입합니다. LLM 사용 시 NH 인증과 Claude 설정을 같은 `week04/.env`에 작성합니다. 규칙 모드에는 Claude 키가 필요 없습니다. 설정과 자동 수집 범위는 [통합 실행 안내](PIPELINE_RUN.md)를 따릅니다. 실제 서버의 주문·체결·청산 종단 검증은 남아 있습니다.

```powershell
# 규칙 기반 모의 매매: 앱 토큰 사용, LLM·뉴스 수집 없음
python -X utf8 week04/run.py --demo-orders --use-app-token --no-llm

# LLM 검토를 다시 사용하는 모의 매매
python -X utf8 week04/run.py --demo-orders --use-app-token --llm
```

모드 전환은 기존 실행 종료와 청산·복구 상태를 확인한 뒤 새 실행에서 적용합니다. 기본 매매 규칙·60분 최대 보유·15:30 청산은 두 모드에 동일하게 적용합니다. 규칙 모드에서 LLM 판단·뉴스 수집의 정상 여부를 검증한 것으로 기록하지 않습니다.

**비용 조건 선택:** `--no-cost-filter`를 추가하면 엔진의 `목표 수렴 시 총이익 > 예상 왕복비용 × cost_buffer` 조건을 해제합니다. 현재 배수는 1.5입니다. 기본 자동 위험 정책(`native_quant`)에서는 LLM 검토 전·승인 후의 추정 순이익 양수·최소 보상위험비 검사도 함께 끕니다. 비용·목표 및 손절 도달을 가정한 손익 수치는 계속 기록합니다. 잘못된 손절 설계(예상 손실 0 이하)·최대 손실 한도·Z점수·수량·계약·총명목 한도·최신 시세·계좌·진입 및 청산 검사는 유지합니다. `--cost-filter`는 기존 수익성 검사를 다시 켜며, 옵션을 생략하면 시장 설정의 `cost_filter_enabled`를 따르고 해당 항목이 없으면 켜집니다. 비용 조건을 끄면 목표에 도달해도 비용 차감 후 손실인 거래가 허용됩니다.

```powershell
# LLM과 비용 대비 이익 조건을 모두 끄고 규칙 기반 모의 매매
python -X utf8 week04/run.py --demo-orders --use-app-token --no-llm --no-cost-filter
```

전환은 새 실행부터 적용되며 설정 파일을 덮어쓰지 않습니다. 실행 시작 출력·결과 요약의 `cost_filter_enabled`로 적용 상태를 확인합니다. LLM 모드에서는 실제 모델의 유효한 승인이 계속 필요합니다. 별도 `--llm-risk-config`로 지정한 수동 위험 정책의 순이익·보상위험비 검사는 유지합니다. 실행 중인 프로세스에는 재시작 전까지 이번 수정이 적용되지 않습니다.

2026-11-09의 **11월물 검증 기록**은 최근 20개 일별 수익률의 베타 1.1736664199, R² 0.9671546044였고, 가격 기간은 10월 8일~11월 6일이었다. **현재 12월물의 베타·R²는 시작 시 새 자료로 계산한 값**을 사용한다. 장중 Z점수는 현재 봉을 제외한 최근 완료 1분봉 60개로 계산한다. 높은 R²만으로 당일 수렴·수익성을 보장하지 않는다.

| 확인 항목 | 현재 상태 |
| --- | --- |
| 주식선물 | 삼성전자 2026-12, `A116C000`, 승수 10 |
| 지수선물 | 미니코스피200 2026-12, `A056C000`, 승수 50,000 |
| 계약 수 | 미니코스피200 1계약 고정, 삼성전자 선물은 베타에 맞춘 정수 계약 수. 삼성 최대 30계약·헤지 오차 5% 이내이며 충족하는 조합이 없으면 진입하지 않음 |
| 명목금액 | 양쪽 합산 총명목금액 1억원 이하. 실제 납부 증거금·계좌 잔고와는 다름 |
| 진입·청산 | 신규 진입은 15:00 전, 현재 로컬 최대 보유시간 `max_holding_seconds=3600`(60분)과 당일 15:30 중 먼저 오는 시각에 청산. 11/10 별도 검증 당시의 30분 설정과 구분. 수렴 목표 Z 절댓값 0.5·손절 3.5는 유지 |
| 만기 | 두 종목 모두 2026-12-10. 만기 당일 진입 차단 |
| 비용 | 공개 HTS 기본 정률(주식 0.0085%, 미니 0.00145%)로 예상 비용 계산. 개인 모의계좌 실제 요율 미확인 |
| 장중 검증 | 삼성전자 WS 참조 확보 → 같은 두 코드의 REST 분봉 검증 → Z점수 관측 순서 |
| LLM | Sonnet 5.5의 두 단계 실제 API 응답 확인. 시험 입력은 합성 NAVER 자료이며 삼성전자 장중 판단·매매 검증은 별도. 기본 자동 자료는 삼성 공식 뉴스룸이고 공시·전체 언론 수집은 아님 |

새 실행·계좌 코드의 오프라인 검사와 합성 진입→청산 리허설은 통과했습니다. 실계좌는 지원하지 않으며, 실제 체결 평균가격이 확인되지 않으면 손익을 임의 복원하지 않습니다. 명령어와 미종결 거래 기록 처리는 [삼성전자 실행 안내](<Opportunity Engine/SAMSUNG_SETUP.md>)를 따릅니다.

2026-11-09 실제 Claude 연결 시험은 **합성 NAVER 자료**로 Sonnet 5.5를 2회 호출했습니다. 사건 분석 6.65초·후보 검토 7.05초로 합계 13.70초였고, 입력 8,923·출력 1,122토큰을 사용했습니다. 토큰 기준 추정 비용은 **0.029066달러**이며 확정 청구액이 아닙니다. 결과는 `FOLLOW_QUANT`였지만 최신 호가 검사에서 오래된 호가로 차단되어 **승인 적용·주문은 0건**입니다. 이 결과는 API 연결·응답 검증이며 삼성전자 전략의 수익성이나 실제 체결 검증이 아닙니다.

## 폴더 구성

| 경로 | 역할 |
| --- | --- |
| `week04/Opportunity Engine/` | 시세·정량 후보·위험 재검사·주문·체결·청산과 통합 실행 |
| `week04/llm_decision/` | 기업 자료 수집·증거 스키마·실제 모델 API 전송·검토 기록 지원 |
| `week04/riskcollector/` | 공용 위험 검토 지원 코드·저장소·기존 모델 연결 호환 모듈 |
| `week04/data/` | LLM 실행·감사 기록. 실행 코드는 포함하지 않음 |
| `week04/reports/` | 분석 보고서와 공유 자료 |

기존 저장소 루트의 `riskcollector/`와 `data/`는 위 4주차 경로로 모았습니다. NH·Claude 인증 설정은 모두 `week04/.env`를 사용합니다.

### 기존 NAVER 구현·검증 이력

아래 기록은 삼성전자 전환 전에 확보한 NAVER·미니코스피200 자료입니다. 삼성전자 실측 결과로 해석하지 않습니다.

2026-11-09 국내 모의 인증·종목 조회와 두 상품의 실제 체결·호가·분봉 수신을 확인했습니다. 과거 초기 공급은 10:24 참조 구간 누락·시간초과, 10:41 추가 페이지 HTTP 401, 10:53 좁은 시간창 응답의 개수 검증에서 실패했습니다. 이후 **저장된 10:53 응답을 이전 웹소켓 기록들과 함께 대조해 공통 67개 분봉 검증·초기 공급·베타 계산을 확인**했습니다. 새 API 호출 없이 실제 저장자료를 재검증한 결과입니다.

11:06의 수정 후 실제 `check-history` 실행은 조회 2건으로 공통 94개 분봉 초기 공급에 성공했습니다. 09:01~10:34 봉을 확보했으며, 마지막 60개 1분 수익률로 계산한 베타는 0.3611815, R²는 0.1560037입니다. 표본 확보·계산 성공이며, 여러 거래일 관계나 평균회귀 수익성 검증 완료는 아닙니다. 과거 분봉 진단 확대를 멈추고 일별 종가를 확인했으며, **12:07 일봉 조회는 공통 37개 가격 확보에 성공**했습니다. 이를 이용한 36개 수익률의 예비 베타는 0.116258, R²는 0.031946입니다. 상세 한계는 [일별 종가 예비 분석](reports/daily_beta_review_20261109.md)에 정리했습니다. 당시 NAVER 엔진의 베타는 분봉 기준이었으며, 현재 삼성전자 설정은 위의 일봉 고정 방식으로 전환했습니다. 시장 관계·장시간 안정성·실제 LLM 판단·주문·청산 통합 검증은 남아 있습니다.

실제 저장자료의 공통 봉 종료 시각은 09:01~10:07이며, 마지막 60개 1분 수익률(종료 시각 09:08~10:07)의 베타는 0.3383556, R²는 0.1221431입니다. 과거 자료 반영 지연이 있으므로 현재 시점의 베타나 전략 수익성으로 해석하지 않습니다. 상세 기록은 `Opportunity Engine/results/history_validation_replay_20261109_110146_6cf078/report.json`에 있습니다.

상세 구현 현황, LLM 입력·응답 형식, 남은 작업은 [Opportunity Engine 설명](<Opportunity Engine/README.md>)을 참고합니다. 아래의 API 오류 감사는 별도로 진행했던 작업입니다.

저장 자료를 이용한 **[장중 수렴 탐색](reports/intraday_spread_20261109/report.md)**도 구현·실행했습니다. 평가일 이전 일봉으로 베타를 고정하고, 연속된 이전 60분의 평균·표준편차로 괴리를 찾은 뒤 신호 당시 기준을 고정해 추적합니다. 11월 6일 잠정 분봉의 3건은 목표 1·손절 1·30분 종료 1건이었고, 11월 9일 오전 1건은 자료 종료로 결과 미관측입니다. 이 30분은 당시 연구 조건이며 현재 운용의 최대 보유 60분과 구분합니다. 수익률·체결 검증이 아니며, 분석 당시 운용 조건과 엔진을 변경하지 않았습니다. 분석 중 API 요청·주문은 0회입니다.

## 인증 설정

`week04/README.md`와 같은 폴더에 **`.env` 파일을 직접 만들고 UTF-8로 저장**합니다. 위치는 `week04/.env`이며, 파일 이름이 `.env.txt`가 되지 않도록 합니다. 이미 파일이 있다면 다시 만들거나 덮어쓰지 않습니다.

**NH 국내 모의 인증과 Claude API 키·모델 설정을 모두 이 파일 하나에 작성**합니다. 기존 NH 값은 그대로 두고 빠진 Claude 항목만 추가합니다. 아래 키 문자열은 자리표시자이므로 본인 값으로 바꾸며, 이 예시로 기존 파일 전체를 덮어쓰지 않습니다.

```dotenv
NH_ENV=DEMO
NH_APP_KEY=발급받은_국내_모의_APP_KEY
NH_APP_SECRET=발급받은_국내_모의_APP_SECRET

WEEK04_LLM_PROVIDER=anthropic
ANTHROPIC_API_KEY=발급받은_CLAUDE_API_KEY
ANTHROPIC_MODEL=claude-sonnet-5-5
ANTHROPIC_EFFORT=low
ANTHROPIC_MAX_OUTPUT_TOKENS=4096
```

`ANTHROPIC_MAX_OUTPUT_TOKENS`는 응답 출력 상한이며 매번 사용하는 토큰 수가 아닙니다. 빈 설정 틀은 [.env.example](.env.example)에 있습니다.

- `week04/run.py`와 `live`, `check-api`, `check-history`, `check-history-range`, `check-history-windows`, `check-history-daily`, `compare-stocks`는 현재 터미널 위치와 무관하게 기본 `week04/.env`를 자동으로 읽습니다.
- 파일이 있으면 해당 파일의 인증정보만 사용합니다. 빠진 값이나 오류를 다른 환경변수로 보충하지 않습니다. 기존 NH 조회 명령은 기본 파일이 없을 때만 환경변수를 사용하지만, `week04/run.py`는 지정한 `.env` 파일이 필요합니다.
- 이미 발급한 국내 모의 토큰을 쓰려면 `NH_ACCESS_TOKEN`을 추가할 수 있습니다. 이 값이 있으면 키·시크릿보다 우선하므로, 키로 새 토큰을 발급받을 때는 해당 항목을 비워 두거나 제거합니다.
- 별도 인증 파일을 쓰려면 해당 명령에 `--env-file "인증파일경로"`를 지정합니다.
- `.env`는 기존 Git 제외 규칙에 포함됩니다. 실제 키는 README나 공유 파일에 작성하지 않습니다. 팀원도 이 안내에 따라 자신의 `.env`를 만듭니다.
- `demo`, `replay`, `ws-replay`, `prepare-stock`은 인증 파일을 읽거나 API에 접속하지 않습니다. LLM 설정도 기본 `week04/.env`를 사용하며 다른 주차의 파일을 자동으로 읽지 않습니다.

## 실행

2026-11-10 앱에 저장된 국내 모의 토큰으로 계좌 조회 9건이 모두 성공했다. 같은 인증 경로를 통합 실행에 사용하려면 `python -X utf8 week04/run.py --demo-orders --use-app-token`을 사용한다. 베타 준비·분봉·웹소켓·계좌·주문에서 같은 인증 객체를 공유하며, 앱 토큰 오류 시 자체 발급으로 대체하지 않는다. 이 계좌 검사는 실제 매매·체결·청산의 성공을 뜻하지 않는다.

아래 명령은 프로젝트 루트에서 실행합니다. 현재 통합 경로는 다음과 같습니다.

```powershell
python -X utf8 week04/run.py --check-config
python -X utf8 week04/run.py
```

`--check-config`는 외부 접속 없이 키·설정 파일의 유무만 검사하며 인증 성공을 검증하지 않습니다. 기본 실행은 실제 시세·실제 Claude 판단·가상 주문입니다. **NH 국내 모의계좌 주문**까지 연결하려면 `python -X utf8 week04/run.py --demo-orders`를 사용합니다. 기업 자료·위험 정책의 자동 준비와 한계는 [통합 실행 안내](PIPELINE_RUN.md)에 있습니다.

삼성 뉴스룸만 검사하려면 `python -X utf8 -m week04.check_newsroom`을 사용합니다. `.env`·NH·Claude를 사용하지 않고 실제 RSS와 기사 본문을 수집합니다. 반복 갱신은 `--cycles 3 --interval 60`으로 확인합니다. 결과는 `week04/results/news_check_*`의 `report.json`에 저장하며, 모든 회차가 `COMPLETE`이고 검증된 본문이 있을 때 성공입니다. 이 명령은 LLM 호출·주문을 하지 않습니다.

Z점수의 `baseline_window=60`은 최근 완료 봉 **60개**를 뜻합니다. 시간상 연속된 60분을 보장하지 않으며, 과거 초기 자료와 당일 관측을 연결하면 전일 자료나 관측 공백을 포함할 수 있습니다. 최대 보유 60분과는 별개입니다. 저장된 삼성 자료의 60·120·240개 비교와 한계는 [Z 기준 표본 비교](reports/z_window_review_20261111.md)를 참고합니다. 기본값은 아직 변경하지 않았습니다.

11월물·12월물의 네 계약을 함께 비교하려면 `python -X utf8 -m week04.compare_contract_months --use-app-token`을 사용합니다. 공개 마스터와 현재가에서 종목·월물·만기·승수를 대조하고 거래량·미결제약정·호가를 읽습니다. 앱에 저장된 국내 모의 토큰만 사용하며 자동 발급·계좌 조회·LLM·주문·설정 변경은 하지 않습니다. 장외 스냅샷이나 거래소 호가 시각이 없는 값은 장중 체결 가능성 검증으로 보지 않습니다. 이전 저장 자료의 비교와 5거래일 Z 적용안은 [월물·5거래일 검토](reports/contract_months_and_five_sessions_20261111.md)에 있습니다.

`week04/run.py`의 기본 실행 시간은 23,400초(6시간 30분)입니다. 동시에 한 페어만 보유하며, 청산 후 잔고·미체결이 없는 상태가 확인되면 60초 대기와 `|Z| ≤ 1` 재준비 조건을 거쳐 다음 후보를 기다립니다. 재진입도 새 후보마다 최신 시세·계좌를 재검사하며, LLM 사용 시 새 승인이 필요합니다. 신규 진입은 15:00 전, 당일 청산은 15:30까지이며 복구 필요·시세 단절·종료 상태에서는 재진입하지 않습니다. `--duration`으로 더 짧게 지정하면 최대 보유 60분에 도달하기 전이라도 실행 종료 시 포지션 청산을 시도합니다.

기존 가상 시세로 후보 생성 흐름만 확인할 때는 인증정보 없이 실행할 수 있습니다.

```powershell
python "week04/Opportunity Engine/run.py" demo
```

실제 웹소켓 수신 전에는 다음 진단으로 국내 모의 인증과 실제 종목 자료부터 확인합니다. 추가 패키지 설치 없이 실행할 수 있으며 주문은 하지 않습니다.

```powershell
python "week04/Opportunity Engine/run.py" check-api --config "week04/Opportunity Engine/config.local.json"
```

결과는 `Opportunity Engine/results/api_check_.../report.json`에 저장됩니다. 그 결과와 `Opportunity Engine/config.example.json`을 참고해 **실제 종목코드·월물 등 상품 설정을 담은 `config.local.json`**을 준비해야 합니다. 예시 파일은 삼성전자용 설정 틀이며 실제 종목·월물과 수수료는 확인해야 합니다. 11월 9일 로컬 설정에는 위 표의 삼성전자·미니 코드와 당일 일봉 베타를 반영했습니다. 진단·웹소켓 명령의 자세한 범위는 [Opportunity Engine 설명](<Opportunity Engine/README.md>)에 있습니다.

```powershell
python -X utf8 -m pip install -r "week04/Opportunity Engine/requirements.txt"
python "week04/Opportunity Engine/run.py" live --config "week04/Opportunity Engine/config.local.json" --duration 300
```

`live`는 국내 모의 API에 접속하여 시세를 수집하고 후보를 기록합니다. 현재 주문·체결·자동 청산은 실행하지 않습니다.

기존 정상 수집 기록이 있다면 먼저 다음 명령으로 과거 분봉 조회와 통계 준비 상태만 확인합니다. 접근토큰과 REST만 사용하며 웹소켓 접속키 발급·실시간 수신 대기·주문은 하지 않습니다. 별도 패키지 설치 없이 실행할 수 있습니다.

```powershell
python "week04/Opportunity Engine/run.py" check-history `
  --config "week04/Opportunity Engine/config.local.json"
```

결과는 `results/domestic_demo_history_check_.../history_check_summary.json`과 `warmup_report.json`에 저장됩니다. `history_loaded`, `sufficient_samples`, `calibration_ready`와 `reason`을 먼저 확인합니다. HTTP 오류가 나면 `http_status`·`api_error_codes`도 표시하며 인증정보·서버 메시지 원문은 기록하지 않습니다. 응답 형식 오류는 보고서 각 요청의 `response_shape`에 자료형·선언 개수·실제 배열 길이를 남깁니다. 준비되면 `beta`, `r_squared`도 표시되지만 수익성이 검증됐다는 의미는 아닙니다. `--history-reference "기준관측파일/observations.jsonl"`로 대조할 기존 자료를 지정할 수도 있습니다.

조회·검증이 성공한 뒤 다음 `live --warmup`으로 과거 표본과 실시간 수신을 연결합니다. `--warmup`을 생략하면 기존의 실시간 수집 동작을 유지합니다.

```powershell
python "week04/Opportunity Engine/run.py" live `
  --config "week04/Opportunity Engine/config.local.json" `
  --warmup --duration 300
```

두 명령은 최근 20개 웹소켓 파일 중 두 종목의 유효한 완료 봉이 3개 이상인 기록들을 함께 사용해 REST 분봉의 종가·거래량·시각을 검증합니다. 최근 7일 이내 자료만 사용하고 파일별 마지막 40개 봉까지 사용하며, 중복은 제거하고 같은 봉의 가격·거래량 충돌은 차단합니다. 기준 기록이 없을 때만 먼저 위의 5분 `live` 수집을 진행합니다. `--history-reference`를 지정하면 해당 파일만 사용하며, `live`에서는 `--warmup`과 함께 지정합니다. 선택 파일들은 `reference_files`에 기록됩니다. 초기 공급에 실패하면 이유를 `warmup_report.json`에 남기고 일반 웹소켓 표본 준비를 계속합니다. 성공한 초기 자료는 `warmup_history.jsonl`과 재생용 `ws_messages.jsonl`에 기록됩니다.

현재 삼성전자 설정은 일봉 베타를 별도로 고정하므로 장중 기준용 완료 분봉 60개가 필요합니다. `beta_calibration=null`인 이전 분봉 베타 모드만 60개 수익률에 최소 61개 과거 가격이 필요합니다. 초기 자료를 넣는 순간 후보·호가·LLM 판단을 만들지 않으며, 첫 실시간 완료 봉부터 평가합니다. 추가 페이지를 생략하고 필요한 시간창으로 조회하며 과거 조회 시작 사이에 최소 0.25초 간격을 두도록 보완했습니다. 이는 초기 자료 일괄 조회의 속도 조절이며 실시간 시세 폴링은 아닙니다. 11:06 실제 초기 공급은 성공했지만, 여러 날의 조회 범위·상품 정보·수수료 확정과 수익성 검증은 남아 있습니다. 조회 제한·검증 조건·재생 방법은 [상세 설명](<Opportunity Engine/README.md#과거-분봉으로-초기-표본-공급>)에 있습니다.

### 이전 여러 날의 자료 확보 여부

`check-history`는 필요한 표본이 모이면 조회를 멈춥니다. 여러 날의 자료가 있는지 확인할 때는 다음 명령을 사용합니다.

```powershell
python "week04/Opportunity Engine/run.py" check-history-range --config "week04/Opportunity Engine/config.local.json" --weekdays 20
```

오늘을 제외한 최근 20개 평일을 두 종목 각각 1회씩 조회합니다. 2026-11-09 실행 기준 대상은 10월 12일~11월 6일이며, 주말은 제외하고 공휴일 여부는 별도로 확정하지 않습니다. 같은 월물만 조회하고 다른 월물로 자동 연결하지 않습니다. 웹소켓·주문·베타 계산 없이, 차트 최대 40회와 아래 조건의 인증 비교 최대 1회를 조회하며 기존 0.25초 간격 제한을 적용합니다.

차트 점검 시작 후 60초가 지나면 새 요청을 중단합니다. 진행 중 요청과 사전 인증은 각각 최대 10초가 추가될 수 있습니다. HTTP 401·403·429 또는 연속 2건의 통신·서버 오류가 발생하면 중단하고 미조회 날짜를 구분합니다.

`401 / EGW023`에만 시간 예산 안에서 동일 토큰으로 미니선물 현재가 경로를 1회 비교하고 `auth_control`에 기록합니다. 분봉 재시도·토큰 재발급 없이 원래 실패와 수집 중단 상태를 유지합니다. `request_auth`는 클라이언트 요청 객체의 인증 헤더·Bearer 토큰 유무만 기록하며, 토큰 값이나 서버 수신 여부를 저장하지 않습니다.

결과는 `results/domestic_demo_history_range_check_.../history_range_report.json`과 `history_range_summary.json`에 저장됩니다. `weekdays_with_both_legs`는 두 종목에서 같은 시각의 양수 거래량 자료를 함께 확보한 날짜 수이며 `common_bars`는 그 공통 봉 수입니다. 상세 보고서에서 날짜별 반환 시간 범위·누락 시간·0 거래량·응답 형식 오류를 확인할 수 있습니다. 빈 결과만으로 휴장·무체결·자료 미제공을 구분하지 않습니다.

날짜별 첫 페이지의 확보 범위를 보는 진단이므로 하루 전체가 수집됐다는 뜻은 아닙니다. 과거 날짜별 시각·거래량의 독립 대조와 매매용 표본 검증은 별도이며, `history_loaded=false`·`time_label=unverified`는 이 진단의 정상 표기입니다. 기존 베타 추정 기간·매매 설정은 변경하지 않습니다.

11:29 실제 점검에서는 20개 평일 중 6개를 조회한 뒤 60초 예산으로 중단됐습니다. 11월 6일 NAVER 362개·미니 366개 중 공통 362개(라벨 09:00~15:34)를 확보했습니다. 11월 5일·4일·3일·2일·10월 30일은 미니가 각 395개를 반환했지만 NAVER는 모두 10초 시간초과였습니다. 나머지 14일은 미조회입니다. 따라서 NAVER의 더 오래된 자료 부재나 보존기간 제한으로 단정할 수 없습니다.

### 시간초과 날짜의 작은 구간 점검

다음 명령은 **현재 설정의 주식선물만** 11월 5일 09:40~09:59와 13:00~13:19의 두 20분 구간으로 나눠 조회합니다. 현재 삼성전자 설정에서는 삼성전자를 조회하며, 아래 NAVER 결과는 전환 전 이력입니다. 미니와 이미 성공한 날짜를 재조회하지 않습니다.

```powershell
python "week04/Opportunity Engine/run.py" check-history-windows --config "week04/Opportunity Engine/config.local.json" --date 2026-11-05 --leg stock
```

명시한 과거 평일·선택 레그의 두 시간창만 조회하며 각 요청은 최대 10초입니다. 결과는 `results/domestic_demo_history_windows_check_.../history_windows_report.json`에 저장합니다. `windows`의 개별 성공·빈 응답·실패와 `outside_time_rows`를 함께 확인합니다. 서버가 시간조건을 무시하면 범위 밖 행은 제외하고 기록합니다. 두 창에서 자료가 확보되어도 전일 수집이나 여러 날 베타 검증 완료를 뜻하지 않습니다. 날짜는 오늘 이전 최근 60일 이내 평일만 지정할 수 있습니다.

11:39 실제 실행에서는 11월 5일 NAVER 09:40~09:58의 19개 봉을 약 7.1초에 받았습니다. 오후 13:00~13:19 요청은 10초 시간초과였습니다. 해당 날짜의 과거 자료 존재는 확인됐지만 오후 자료 부재나 서버 내부 원인은 확정할 수 없습니다. 09:59가 빠진 이유도 무체결·시간조건 경계·응답 누락 중 무엇인지 미확정입니다.

### 베타 추정용 일별 종가 확보 여부

```powershell
python "week04/Opportunity Engine/run.py" check-history-daily --config "week04/Opportunity Engine/config.local.json"
```

오늘을 제외한 과거 180달력일 범위에서 **현재 설정된 두 선물의 동일 월물 일봉**을 각각 1회 조회합니다. `/trade/v1/domestic/chart-daily`를 사용하며, 종목별 요청 건수는 300개·요청 제한시간은 10초입니다. 응답 필드의 종가를 사용하고 정산가로 간주하지 않습니다. 다른 월물·현물·연결선물로 자동 전환하지 않습니다.

`common_close_count`는 같은 날짜에 두 종목 모두 양수 종가·거래량을 가진 일봉 수입니다. 60개 일간 수익률에는 최소 61개 가격이 필요하므로 `close_count_sufficient`로 개수만 점검합니다. 오늘·미래·주말·요청 범위 밖 자료와 충돌 자료는 사용하지 않습니다. 거래일 누락 여부와 일간 베타의 장중 적용성은 별도 검증이며, `calibration_ready=false`·`history_loaded=false`는 정상입니다. 이 조회 진단 자체는 현재 베타와 매매 설정을 변경하지 않습니다.

결과는 `results/domestic_demo_daily_history_check_.../daily_history_report.json`과 `daily_history_summary.json`에 저장됩니다. `legs`에서 각 종목의 확보 개수·기간·오류를, `common_close_count`와 `first_common_date`·`last_common_date`에서 공통 범위를 확인합니다. 현재 월물의 거래 이력이 부족하면 180일을 요청해도 61개 가격을 확보하지 못할 수 있습니다.

11:57 첫 실행은 NAVER 요청이 HTTP 401·`EGW023`으로 거절돼 종가를 확보하지 못했습니다. 공식 오류표상 “Authorization 헤더 누락”이며 원인은 아직 미확정입니다. 같은 명령을 다시 실행하면 헤더 구성 여부를 비밀 값 없이 기록하고, 같은 오류일 때만 동일 토큰으로 미니 선물 목록을 한 번 비교해 `auth_control`에 남깁니다. 비교 성공만으로 일봉 문제 해결이나 서버 결함을 확정하지 않습니다. 재인증·일봉 재시도·주문은 추가하지 않았습니다.

12:07 재실행에서는 두 일봉 조회 모두 성공해 비교 조회를 하지 않았습니다. NAVER 56개 중 앞부분 19개는 거래량 0이었고, 양수 거래량 공통 종가 37개(9월 11일~11월 6일)를 확보했습니다. 기존 61개 가격 조건은 미충족입니다. 저장 자료만으로 전체 36개 수익률과 최근 20개 수익률을 예비 계산했지만, 당시에는 거래일 목록의 독립 검증·운용 베타 전환·장중 평균회귀 검증이 남아 있었습니다. 현재 삼성전자 베타 전환은 별도의 13:34 비교 보고서를 사용했습니다. [분석 보고서](reports/daily_beta_review_20261109.md)를 참고합니다.

### NAVER·삼성전자·SK하이닉스 비교

```powershell
python "week04/Opportunity Engine/run.py" compare-stocks --config "week04/Opportunity Engine/config.local.json"
```

`week04/.env`로 인증하고 공개 마스터에서 **설정과 같은 월물**의 세 주식선물을 찾습니다. 현재가 응답의 종목코드·이름·만기·승수를 대조하고, 미니코스피200을 포함한 네 종목의 과거 일봉을 각각 한 번 조회합니다. 현재 설정은 2026년 11월물이며 다른 월물로 자동 변경하지 않습니다.

- **베타·R²:** 네 종목 모두 자료가 있는 같은 날짜쌍의 일별 수익률로 10·20·30·60개 표본을 비교합니다. 부족한 기간은 추정 불가로 표시하고, 전체 가용 표본의 탐색치도 별도로 제공합니다.
- **유동성:** 조회 시 누적 거래량·미결제약정·매수/매도 호가 차이와 최근 최대 20개 공통 날짜의 거래량 중앙값을 표시합니다. 계약 수 기준 거래량은 종목별 거래대금과 다릅니다.
- **조회 범위:** 공개 마스터 1회, 현재가 최대 4회, 일봉 최대 4회와 필요한 인증 1회입니다. 일봉은 오늘을 제외한 과거 180달력일의 첫 페이지이며, 수신 행 중 거래량 0·누락 날짜를 건너뛰어 수익률을 만들지 않습니다. 요청 시작 간격은 최소 0.25초, 요청별 제한은 10초이며 401·403·429 이후에는 추가 시세 조회를 중단합니다.

결과는 `results/domestic_demo_stock_comparison_.../stock_comparison.md` 표와 `stock_comparison_report.json` 상세 자료에 저장합니다. `stock_comparison_summary.json`은 콘솔과 같은 요약입니다. R²가 높아도 당일 수렴·수익성이 검증된 것은 아니며, 다음 단계에서 장중 수렴과 비용·정수 계약 헤지를 확인해야 합니다. 현재가는 순차 스냅샷으로 호가 잔량·거래소 갱신시각을 검증하지 않습니다. **기존 엔진의 선택 종목·베타·임계치 설정은 변경하지 않으며 주문하지 않습니다.** 비교 코드의 오프라인 검증과 실제 API 실행 여부를 구분합니다.

## 기존 API 오류 감사

4주차 과제(복수상품·스프레드 전략)에 앞서 수행한 **API·공식 문서·공개 SDK 오류 제보용 감사**입니다. 결과 전체는 [error_audit/](error_audit/README.md) 에 있고, 팀원이 바로 읽을 문서는 [error_audit/reports/NOTION_ERROR_REPORT.md](error_audit/reports/NOTION_ERROR_REPORT.md) 입니다.

### 결과 한눈에 (2026-11-06)

| 구분 | 건수 |
| --- | --- |
| 확인된 독립 오류 | 24 (SDK 버그 1, 문서 오류 9, 명세≠실응답 14) |
| 제출 추천 | 24 |
| 서버 의심 / 정책 확인 / 미재현 | 2 / 5 / 1 |
| 기존 제보 중복(제외) | 3 |

제보 가치 상위: 해외 현재가 다종목 요청 시 빈 본문(F24), 해외 주문 성공코드 `00000` vs 문서 `0`(F08), 국내 주문상태 코드 3 다의미(F32), 해외 정정·취소 이력 소멸(F36), 국내 차트 페이징 미작동(F16).

### 검증 범위

- 정적: 개발자센터 명세 49개 + 백엔드 IO 포맷, 오류코드 문서 3종, 공식 Java SDK(jar 바이트코드 포함)
- 로그 재생: week02·week03 DEMO 응답 25,000행 이상, 제3자 캡처 152건
- 모의서버 실측: 읽기 전용 87회 + WebSocket 2세션, 모의주문 10건(국내 10KTB, 해외 MCL) — 모두 잔고 0·미체결 0 확인, 실계좌 0회

제출 전 남은 일: 팀 오류-문의 채널 최신 글과 중복 대조.
