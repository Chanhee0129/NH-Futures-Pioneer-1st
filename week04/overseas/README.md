# Week04 해외 DEMO 검증

2026-11-10 새 브랜치 `feat/week04-overseas-demo-e2e`에서 **M2KZ26 2계약 / MYMZ26 1계약의 실제 NH DEMO 진입·청산·계좌 대사**를 확인했다. 주문 4건, 진입·청산 각 3계약, 최종 포지션·미체결 0, 수수료 포함 -11 USD다. 이는 별도로 승인된 **API smoke 시험**이며 자연 신호·Claude 기반 전략 검증은 아니다. 전략은 분봉 시각, intraday OOS, 필수 이벤트 증거 미확인으로 차단된다.

새 실행 경로와 제한 사항은 [DEMO E2E 운영 안내](DEMO_E2E.md), 실측 결과는 [검증 보고서](../reports/OVERSEAS_DEMO_E2E_20261110.md)를 따른다. 기본은 읽기 전용이며 `demo_run --execute`만 명시적인 스모크 주문 권한을 갖는다. 기존 `run demo` 차단과 국내 실행 경로는 그대로다.

## 출발 커밋의 MES/MNQ Paper 구현

아래는 출발 커밋 `3ee56d6`의 **MES/MNQ 읽기 전용 + Paper** 경로다. 이 기존 경로의 NH 주문 기능은 계속 비활성화되어 있다. 국내 RSS 복구·859개 테스트·이전 Claude Sonnet 5.5 검증은 기반 커밋 `38fe9a6`에 보존했다. 국내 엔진·주문·청산 소스는 변경하지 않았다.

## MES/MNQ 경로의 상태

- `paper.overseas` 전용 인증과 고정 `https://apidemo.futures.co.kr` 서버를 사용한다. 앱의 만료 토큰이나 국내 키를 대신 사용하지 않는다.
- NH 마스터 + 품목 상세 + 만기 + 장운영 + 계좌를 새로 조회한다. MESZ26/MNQZ26 매핑을 확인한 뒤 사용한다. 단일 MES 과거 왕복과 MCL 거래 기록은 이번 두 레그 검증의 증거가 아니다.
- MNQ를 첫 레그, MES를 지수 레그로 둔다. 기존 `naver` 이름은 저장 슬롯이다. 베타, 신호 Z, 정수 헤지, 실행 Z, 비용 및 `accept_decision()`은 원래 엔진을 사용한다.
- 총명목 **1억원**은 NH 계좌의 USD/KRW 기준환율로 환산한다. 승수는 MNQ 2, MES 5 USD/point 그대로다. MNQ 최대 30 / MES 최대 1, 헤지 오차 5%, Z 2~3.5, 목표 .5, 손절 3.5, TTL 30초, 호가 5초·skew 2초를 유지한다.
- 당일 KST 15:45~22:30 신규 진입, 23:00 종료, 최대 보유 1,800초. 이번 버전은 KST 자정 이후 무인 운영을 지원하지 않는다. 시세의 거래일은 `America/Chicago` 세션으로 별도 확인한다. 주말·정기 점검·주가지수 일시 중단 구간은 차단한다. 휴일 특별 세션·만기일 주문 검증은 별도 필요하다.
- 수수료가 없으면 0으로 채우지 않는다. Paper executor 생성도 차단하고 `PAPER_BLOCKED_OBSERVATION`으로 실제 베타·Z와 게이트만 관측한다. 실제 계좌별 증거금/수수료는 아직 NOT VERIFIED다.
- 삼성 뉴스룸을 사용하지 않는다. 필수 Fed 공식 보도자료와 BLS 주요 지표 RSS를 읽고 공식 본문 제목을 대조한다. RSS 제목/요약만 인용하며 30일 범위를 명시한다. 전체 지수 구성기업 뉴스·긴급 지정학 사건을 모두 수집하는 체계는 아니다.
- 필수 소스 실패/격리 ⇒ INCOMPLETE ⇒ 모델 검토 미승인. 미래 시각을 보정하지 않는다. 기존 PIT/버전 저장소, exact citation, H1/H2/H3, 결정론적 FOLLOW_QUANT/VETO/PENDING을 재사용한다.
- 수집은 별도 스레드(60초), 후보 시점 이전 120초 내 스냅샷 선택. LLM은 기존 DecisionCoordinator 작업자에서 실행하며 엔진 승인은 owner loop에서 한다. 모델 장애를 Mock 승인으로 바꾸지 않는다.

2026-11-10 실측: 두 레그 최소 명목만 약 1.273억원으로 한도를 초과했다. BLS HTTP 403과 계좌 수수료 미확인도 남아 있다. **한도·필수 소스를 완화하지 않고 주문 0건으로 종료했다.** 상세 수치는 [실측 보고서](../reports/OVERSEAS_READINESS_20261110.md)를 참고한다.

## 실행

저장소 루트, Python 3.12 / PowerShell:

```powershell
python -m venv week04/.venv
& "week04/.venv/Scripts/python.exe" -m pip install -r week04/overseas/requirements.txt

# 인증/계좌/상품 읽기 전용. 설정은 ~/NHFutures/config/config.yaml의 paper.overseas.
& "week04/.venv/Scripts/python.exe" -m week04.overseas.run check

# 지금 수신한 분봉의 시작/종료 시각을 200초 관측. 새 출력 폴더 필요.
& "week04/.venv/Scripts/python.exe" -m week04.overseas.clock_probe `
  --output week04/data/overseas_validation/clock_new --duration 200

# 승인된 기존 Claude env 파일 경로만 지정. 파일의 NH 설정은 사용하지 않는다.
# ANTHROPIC_API_KEY, ANTHROPIC_MODEL=claude-sonnet-5-5, WEEK04_LLM_PROVIDER=anthropic
& "week04/.venv/Scripts/python.exe" -m week04.overseas.run paper `
  --bar-clock week04/data/overseas_validation/clock_new/clock.json `
  --llm-env "C:/path/to/approved.env" `
  --output week04/data/overseas_validation/paper_new --duration 300

# 외부 API를 호출하지 않는 합성 전체 경로
& "week04/.venv/Scripts/python.exe" -m week04.overseas.rehearsal `
  --output week04/data/overseas_validation/rehearsal_new

& "week04/.venv/Scripts/python.exe" -m pytest -q week04/tests "week04/trading/Opportunity Engine/tests" --tb=short
```

`--llm-env` 생략 시 미설정 제공자가 진입 승인을 거절한다. 실제 계좌별 수수료를 확인한 경우만 `--fee-manifest`로 파일을 지정할 수 있다. 구조는 `scope=paper.overseas`, `currency=USD`, `account_verified=true`, 시간대 포함 `verified_at`, 비어 있지 않은 `evidence_reference`, `fees={MES: 편도USD, MNQ: 편도USD}`다. 양쪽 양수 비용, 현재 거래소 세션, 24시간 이내를 검사한다. 예시 수수료나 과거 MES 비용을 현재 MNQ 비용으로 사용하면 안 된다. 이 설정도 NH 주문 기능을 활성화하지 않는다.

`run demo`는 명시적으로 실패한다. 현재 실제 한도에서 거래 불가이며 해외 pair 주문 어댑터·부분 체결·취소 확인·공유 계좌 잠금·복구·청산 대사를 검증하지 못했으므로 국내 주문 경로에 연결하지 않았다. 미완성 해외 기능을 국내 어댑터로 대체하지 않는다.

## 파일과 감사 기록

- `api.py`, `preflight.py`: week03 고정 DEMO HTTP 경계 재사용, 읽기 전용 허용목록, 비밀정보 없는 조회 결과.
- `clock_probe.py`, `market.py`: 실제 분봉 시각 검증, 거래소 세션/완료 봉/현재 호가 검증, 과거 초기 적재. 국내 `seed_history`의 KRX 시간 제약 때문에 초기 이력만 별도 검증하며 통계 함수는 그대로 쓴다.
- `evidence.py`, `provider.py`: 미국 거시 자료/PIT 캐시, 기존 두 단계 모델·정책 연결. 모델 캐시 이름에 `us-index-v1`을 포함한다.
- `run.py`: 실제 자료 관측 및 기존 Paper coordinator 연결. `rehearsal.py`: 명시적 합성 전체 경로.
- `reporting.py`: 공개 보고의 USD 표시. 원래 엔진/LLM 내부 감사 파일의 일부 `_krw` 키는 호환상 남아 있으며 **해외 실행에서는 USD 값**이다. 공개 보고는 `_usd`로 변환한다. 국내 1억원 한도는 KRW 그대로다. 해당 내부 레거시 키는 외부 회계에 직접 사용하지 않는다.
- 기존 파일 변경은 `week04/trading/llm_decision/assets.py`의 명시적 MNQ/MES 동일 월물 식별 분기뿐이다. 실제 계약 유효성은 별도 NH 사전 점검이 확인한다.

각 실행은 새 폴더를 만든다. `preflight.json`, `events.jsonl`, `observations.jsonl`, `candidates.jsonl`, `evidence.latest.json`, `macro_store`, `llm_audit`, `reviewed_candidates.jsonl`, `overseas_summary.json`을 확인한다. Paper executor가 구성된 경우 `execution.jsonl`도 생성한다. 수수료 미확인으로 executor를 생성하지 못한 실행에는 주문 원장이 없으며 주문 성공으로 해석하지 않는다. 원본 시장 캡처와 로컬 감사 DB는 Git에서 제외하고 정리된 검증 요약만 커밋한다.

거래소 기준: [CME Micro E-mini 공식 FAQ](https://www.cmegroup.com/articles/faqs/micro-e-mini-equity-index-futures-frequently-asked-questions.html), [CME 거래시간/휴일 안내](https://www.cmegroup.com/trading-hours.html). 수집원: [Fed 공식 RSS](https://www.federalreserve.gov/feeds/press_all.xml), [BLS 공식 RSS 안내](https://www.bls.gov/help/hlp_rss.htm). 공식 정규시간과 NH 응답 일치는 장중 주문 허용 또는 휴일 검증을 대신하지 않는다.
