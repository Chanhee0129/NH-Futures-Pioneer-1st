# European Open Price Discovery × AlphaTrend-style Research Agent (v2 audited)

> **2026-11-18 v2 patch:** The original addon had a material holdout breach: `--consume-test-once`
> evaluated Test even when Validation or minimum counts failed. This is now blocked
> in both `evaluate()` and the CLI; no consumption ledger is written on denial.
> The model now receives verified Train-only opening-range, volume, price-move,
> and baseline P&L summaries. When real model proposals are used, the fixed and
> LLM candidate pools are capped at an equal number (up to 4 per pool), and
> candidate sources are audited. Details and remaining gaps: `V2_CORRECTIONS.md`.

**연구 전용 구현 · NH REST 주문 0 · 라이브 CPI 수집기와 완전 분리**

이 모듈은 `week05/european_open/` 이하의 새 파일만 추가한다. 기존 `week05/live_cpi/`, Week03, NH 계좌, 거래 프로세스는 수정하지 않는다.

## 1. 경제적 가설 (검증 전)

유럽 주식시장 정규 개장(런던 현지 08:00) 즈음 글로벌 거래 참여·정보 반영 속도·유동성 구성이 변할 수 있다. 그러나 런던 주식시장 개장이 COMEX 금 선물의 **강제 매수·매도 수요를 일으킨다는 증거는 없다**. 다음은 서로 경쟁하는 두 가설이다.

- `opening_breakout`: 08:00–08:05 개장 범위를 08:05–08:30에 상향·하향 이탈할 때 이후 가격 발견이 지속된다.
- `failed_breakout_fade`: 동일 범위를 이탈했다가 범위 안으로 복귀할 때 초기 충격이 되돌아간다.

`08:00 Europe/London`은 영국 서머타임 기준 한국 16:00, 겨울 기준 한국 17:00이다. **코드가 날짜별로 자동 변환**한다. 런던 증권거래소는 평상시 08:00–16:30 런던 시간에 정규 거래를 한다. 오전 10:30의 LBMA 금 가격 경매는 **다른 이벤트**이며 이 전략에서 강제 수급 근거로 사용하지 않는다.

## 2. 구성

| 파일 | 역할 |
|---|---|
| `core.py` | 세션·월물·분봉 검증, 런던 개장 신호, 보수적 1계약 체결 재현 |
| `research_agent.py` | LLM이 두 검증된 전략 템플릿의 **유한한 파라미터 후보**를 생성, JSON 검증·추적 |
| `run_research.py` | 기간순 train/validation/test, Train 통계, 기준선, 후보 탐색예산 통제, 비용 스트레스, paired bootstrap, holdout 접근 게이트 |
| `sample_data.py` | **100% 합성** 테스트용 1분봉 생성 (시장 성과 증거 아님) |
| `test_european_open.py` | 표본누출·서머타임·날짜·시세 검증·체결 정책 테스트 |

Man AHL AlphaTrend와 동일한 내부 시스템이 아니라 공개된 **전문화된 노드형 연구 프로세스**를 참고한 구현이다. LLM이 코드를 무제한 생성·실행하게 하지 않는다. 모델이 시장 방향을 대신 정하는 SHADOW 시스템이 아니며, 연구 단계에서 모델은 후보 조건을 **실제로 변경하는 주체**다. 실시간 주문 판단은 향후 별도 실행 단계에 안전하게 연결해야 한다.

## 3. 입력 데이터 — 엄격한 스키마

본 ZIP에는 **실제 가격 분봉 원시 데이터가 포함돼 있지 않다**. 로컬 `week05/runtime/` 등에서 검증한 1분봉을 아래 CSV로 변환해서 넣어야 한다.

`bars.csv` 필수 컬럼:

```csv
timestamp_utc,symbol,open,high,low,close,volume,market_available_at_utc,timestamp_verified
2026-11-17T07:30:00Z,MGCZ26,2700.0,2700.2,2699.9,2700.1,123,2026-11-17T07:31:02Z,true
```

- `timestamp_utc`는 해당 **1분봉 시작 시각**이어야 한다.
- `market_available_at_utc`는 **당시 해당 완성봉이 이용 가능했던 시각**을 증거와 함께 재구성한 값이다. `archive_downloaded_at`, 현재 수신 시간 등을 슬쩍 과거로 바꿔 넣지 않는다.
- 실시간 또는 과거 시세 수신 로그·거래소 시각과 1분봉 라벨을 비교해 참임을 검증하지 못했다면 `timestamp_verified=false`로 지정한다.
- 시장 누락 봉을 거래가 없었다고 임의 생성하지 않는다. 필요 구간은 런던 현지 **07:30부터 09:00 시작 봉까지 총 91봉**이다. 미완성 세션은 제외한다.
- 시세를 올바른 당시 **MGC 활성 월물**에 매핑해야 한다. `MGCZ26`을 모든 과거 날짜의 대표 월물로 고정하면 안 된다.
- MGC 계약은 10 트로이온스, 가격 틱 0.10달러/온스, 1틱 손익 **계약당 $1**로 설정됐다.

`sessions.csv` 필수 컬럼:

```csv
london_date,symbol,contract_verified,lse_open_verified,macro_calendar_verified,macro_event
2026-11-17,MGCZ26,true,true,true,false
```

- `contract_verified`는 **해당 거래일의 실제 거래 활성 월물**이 점검되었을 때만 `true`.
- `lse_open_verified`는 해당 날짜 런던 증시가 **정상 개장일**임을 휴장·조기폐장 달력으로 확인했을 때만 `true`.
- `macro_calendar_verified`는 이벤트 달력 검증 완료 시만 `true`.
- `macro_event`는 개장 전후 전략 성과에 영향을 줄 수 있는 동시·인접 경제 발표나 이례적 일정을 뜻한다. 사용한 정의·출처를 별도 문서에 기록한다. 기본 가설은 macro_event `true` 날짜를 제외한다.
- 별도 검증 없이 모두 `true`로 표시하는 것은 금지한다.

## 4. 실행 명령

저장소 루트에서:

```powershell
# 모듈 테스트. 라이브 프로세스·실계좌·DEMO 미접근
python -m pytest -q week05/tests week05/european_open/test_european_open.py

# 합성 예시 생성: 실제 투자 성과가 아님
python -m week05.european_open.sample_data --out week05/european_open/runtime/synthetic --days 125

# 합성 데이터로 처리 파이프라인 시험: 실제 LLM 호출 0회
python -m week05.european_open.run_research `
  --bars week05/european_open/runtime/synthetic/synthetic_mgc_bars.csv `
  --sessions week05/european_open/runtime/synthetic/synthetic_sessions.csv `
  --out week05/european_open/runtime/check

# 검증된 실제 히스토리컬 데이터로 연구 (LLM 호출 없이 시작)
python -m week05.european_open.run_research `
  --bars week05/european_open/runtime/verified_mgc_bars.csv `
  --sessions week05/european_open/runtime/verified_sessions.csv `
  --out week05/european_open/runtime/research_v1

# 실제 LLM이 후보 2~4개씩 생성하도록 실행 (환경변수와 비용·권한 확인 후에만)
# OPENAI_MODEL, OPENAI_API_KEY 또는 ANTHROPIC_MODEL, ANTHROPIC_API_KEY 필요
python -m week05.european_open.run_research `
  --bars week05/european_open/runtime/verified_mgc_bars.csv `
  --sessions week05/european_open/runtime/verified_sessions.csv `
  --out week05/european_open/runtime/research_llm_v1 `
  --provider anthropic --model YOUR_SUPPORTED_MODEL --model-calls 2
```

모델 호출을 하려면 **검증 완료된 91분 세션이 최소 30개**여야 한다. 조건 미달이면 유료 호출 전에 중단한다. 모델이 만든 신호 후보는 자동 백테스트에 사용되지만, **자동 주문은 발생하지 않는다**. `--provider none`의 고정 후보는 LLM 생성 결과로 표시하지 않는다.

### Holdout 봉인

기본적으로 `test` 기간의 **성과는 계산하지 않는다**. 학습·검증에서 1개 후보를 고정한 뒤 마지막 단 한 번 아래 옵션으로 평가한다.

```powershell
python -m week05.european_open.run_research `
  --bars ... --sessions ... --out week05/european_open/runtime/final_once `
  --provider anthropic --model YOUR_SUPPORTED_MODEL --model-calls 2 `
  --consume-test-once
```

`HOLDOUT_CONSUMPTION_LEDGER.json`이 생성되고 동일 출력 폴더에서 재실행은 차단된다. 다른 폴더로 반복 평가하는 것을 기술적으로 완전히 막을 수 없으므로 **사용자가 봉인 규칙을 준수해야 한다.** 한 번 본 test 결과를 바탕으로 후보를 수정한다면 그 test는 더 이상 독립 OOS가 아니다.

## 5. 비용 및 검증

- 표준 가정: 왕복 수수료 $2, 스프레드 2틱, 양방향 슬리피지 각 1틱 → **왕복 약 $6/계약** 가정. 실제 NH 계약 수수료가 아니다. 로컬 계약 내역으로 교체해야 한다.
- 동일 세션의 `B1` 단순 개장 범위 돌파 기준선과 비교한다.
- 한 거래일 최대 1회 진입, 1계약. 신호는 **완료봉 수신 이후** 생성하며, 그때 이미 시작된 1분봉의 시가에는 체결시키지 않는다.
- 손절과 익절이 같은 1분봉에서 모두 닿으면 손절을 먼저 적용한다. 실제 틱·호가가 없는 OHLC 가격은 **가상·근사 체결**임을 기록한다.
- Train 60%로 후보 선택 → Validation 20%로 veto → Test 20%는 봉인. 추후 보수적으로 train≥60, val≥30, test≥30 **완전 세션**을 요구하며 유효 거래 수와 CI·비용 스트레스도 본다. 80세션은 이 최소선에 미달한다.
- 기본 모델 가설 후보와 LLM 후보를 동일 검색 예산에서 비교해야 하며, LLM이 만들어내는 후보 수가 많아질수록 다중검정·데이터 스누핑 위험이 증가한다.
- 창이 겹치는 뉴스 발표와 런던 개장, 영국 DST, LSE 휴장일, 만기·월물 교체, 유동성 부족, 체결호가 부재를 별도로 감사해야 한다.
- 지표로는 거래수, 독립 날짜, 하루당 순손익(무거래일 0 포함), 비용, 손실폭, paired baseline 개선 CI를 제공한다. **손실은 그대로 보고**한다.

## 6. 실제 16:00 CPI와 상호운용

기존 `week05/live_cpi/` 수집기 프로세스 및 파일을 건드리지 않는다. **이 모듈은 NH 실시간 세션·계좌·주문 기능이 전혀 없다.** CPI와 런던 개장 전략을 결합하려면 먼저 경제 이벤트 시간 필터의 이력·인과적 효과를 검증하고 새로운 주문 어댑터를 별도로 만들 것. 검증된 OOS 에지, NH 원장 대사, 실제 호가·증거금·수수료, 브로커 승인 없이 절대 주문을 활성화하지 않는다.

## 7. 아직 완료되지 않은 것

- 실제 과거 1분봉·호가/체결 원본 및 월물·휴장·경제 캘린더 인증
- 실제 시장 표본에서의 비용 차감 백테스트와 독립 OOS
- 실제 외부 LLM 모델 호출 (API 자격증명은 이 환경에 없음)
- 유럽 개장 전용 NH 실시간 `LONG/SHORT/WAIT/EXIT` 및 주문·체결·청산 어댑터
- 최종 시나리오별 스트레스, 고장 복구, 실제 DEMO 운용

위 항목을 완료했다고 주장해서는 안 된다. 현재 제공되는 것은 **테스트된 연구·전략 시뮬레이션 모듈**이다.

참고: [Man AHL AlphaTrend](https://www.man.com/insights/alphatrend-agentic-research-workflows), [LSE 정규장](https://www.londonstockexchange.com/en/press-releases/2026/london-stock-exchange-launch-lse-24), [CME MGC](https://www.cmegroup.com/markets/microsuite/metals), [LBMA 가격 경매](https://www.ice.com/iba/lbma-precious-metals).
