<p align="center">
  <img src="week08/docs/assets/semantic-alpha-banner.svg" alt="Semantic Alpha — EVENT-DRIVEN FUTURES RESEARCH" width="100%">
</p>

<p align="center"><strong>NH Futures Pioneer 1기 · Team 10 주식리딩방03</strong></p>

<p align="center">
  <img src="https://img.shields.io/badge/Python-3.10%2B-3776AB?style=flat-square" alt="Python 3.10 이상">
  <img src="https://img.shields.io/badge/NH_REST_API-DEMO-174A7E?style=flat-square" alt="NH REST API 모의계좌">
  <img src="https://img.shields.io/badge/Kalshi-Economic_Events-167D67?style=flat-square" alt="Kalshi 경제 이벤트">
  <img src="https://img.shields.io/badge/LLM-Semantic_Reranking-6554A4?style=flat-square" alt="LLM 경제적 재정렬">
  <img src="https://img.shields.io/badge/Cloudflare-Pages_%2B_D1-E87627?style=flat-square" alt="Cloudflare Pages와 D1">
</p>

**예측시장의 경제 이벤트를 통계로 연결하고, LLM으로 관계의 경제적 개연성을 평가하여 선물 매매 판단과 실제 실행 결과를 추적하는 연구 플랫폼입니다.**

LLM은 **어떤 관계를 우선할지**, 통계 부호는 **어느 방향으로 표를 낼지**, 전략·위험관리 엔진은 **실제로 주문할 수 있는지**를 담당합니다. 이 역할을 분리하여 관계 탐색부터 NH 모의체결과 장애 복구까지 근거를 남깁니다.

| 실제 NH 모의거래 · 2026.12.07–12.10 | 비교 연구 · 공통 15일 | 설명 가능한 운영 기록 |
| --- | --- | --- |
| **+$442.50** 비용 전 실현손익 | **+$284.06** LLM 관계 재정렬 추가 손익 | **17개** 최초·재판단 스냅샷 |
| **4건 청산 · 3승 1무** | 통계 +$965.94 → LLM 결합 +$1,250.00 | **12개** 후보 관계 · MES / ZT |
| 기준자본 $100,000 대비 **+0.4425%** | 수수료·슬리피지 반영 가상 손익 | 판단·체결·장애를 날짜별로 복원 |

실제 모의거래의 마지막 청산 비용은 미확인입니다. 위 수익률은 프로젝트 기준금액 대비 값이며 실제 계좌 전체 수익률이 아닙니다. 연구 손익 차이는 한 거래에서 발생했습니다. [성과와 한계](#results)

**[Live Dashboard](https://semantic-alpha.pages.dev/)** · **[Research Archive](https://burly-jellyfish-fbd.notion.site/NH-REST-API-Pioneer-1-3eb5c117ceba8067bab2f01f1159c057)** · **[Final Presentation](week08/presentations/Semantic_Alpha_Final_Presentation.pdf)** · **[Quick Start](#quick-start)** · [NH REST API](https://apidev.futures.co.kr/)

![Semantic Alpha의 실제 배포 화면 — 관계 분석·투자 판단, 2026년 12월 9일](week08/screenshots/readme/desk_chromium_1440_dark.png)

**5분 탐색:** [연구 질문](#overview) → [파이프라인](#pipeline) → [전략](#strategies) → [성과](#results) → [NH API 엔지니어링](#nh-engineering) → [협업](#team). 상세 실행·검증은 [week08 보고서](week08/README.md)에 정리했습니다.

<a id="overview"></a>
## Project Overview & Research Questions

중간 프로젝트는 **미국 중간선거의 예측시장 확률과 원유선물**을 연결했습니다. 특정 정치 이벤트가 끝나면 신호의 적용 범위도 좁아졌고, 그럴듯한 경제 시나리오와 실제 가격 반응이 다를 수 있음을 확인했습니다. 최종 프로젝트는 이를 **여러 경제 이벤트의 선행·후행 관계를 탐색하는 구조**로 확장했습니다. [중간 발표 PDF](week08/presentations/NH_Futures_Midterm_Presentation.pdf) · [week03 연구](week03/README.md)

1. 특정 이벤트에 의존하지 않고 경제적 관계를 탐색하여 상시 매매 **판단**이 가능한가?
2. 예측시장 정보가 기존 선물 가격 기반 매매 판단에 추가적인 가치를 제공하는가?
3. LLM의 경제적 지식이 통계적으로 선정한 관계 후보의 재정렬에 도움이 되는가?

상시 판단은 매일 강제 거래한다는 뜻이 아닙니다. 정보가 유효해도 표가 상쇄되면 **관망**, 필수 관측이 없거나 충돌하면 **판단 불가**를 기록합니다. Granger 검정의 통계적 선행성이나 LLM의 설명을 검증된 인과관계로 해석하지 않습니다.

<a id="pipeline"></a>
## Research Pipeline

### Offline Research · 관계를 찾고 동결하기

```mermaid
flowchart TB
    A["Kalshi 경제 이벤트·과거 확률 수집"] --> B["데이터 품질·유동성 검사"]
    B --> C["선행 A → 후행 B 후보 생성"]
    C --> D["Granger 검정·통계 순위·A→B 부호"]
    D --> E["LLM: 경제적 개연성 평가·후보 재정렬"]
    E --> F["후행 B → 선물 F 사전 매핑"]
    F --> G["관계 선정·전략 구성"]
    G --> H["백테스트·기준선·비교 검증"]
    H --> I["운영 전략·매핑·LLM 평가 동결"]
    classDef quant fill:#eaf2fa,stroke:#174a7e,color:#14243a;
    classDef semantic fill:#f1edf8,stroke:#6554a4,color:#342b51;
    class D,H quant;
    class E semantic;
```

**파랑은 통계 검증, 보라는 LLM의 관계 평가**입니다. LLM은 사건 설명을 읽고 경제적 전달 경로의 유무·강도·근거를 저장합니다. 운영 코드에서는 `none/low/medium/high`를 **0/1/2/3**으로 정렬하고 동점에 기존 통계 순위를 사용합니다. 이는 학습된 attention weight나 수익률 예측 점수가 아닙니다. [선정 함수](week08/strategies/strategy1/nh_3day/strategy.py) · [연구 입력과 재현 범위](week08/research/README.md)

### Online Trading · 동결된 관계를 당일 관측에 적용하기

```mermaid
flowchart TB
    A["당일 Kalshi 확률 관측"] --> B["시각·신선도·중복·가격 충돌 검사"]
    B --> C["동결된 경제 관계·전략 적용"]
    C --> D["통계 부호 기반 관계별 표 계산"]
    D --> E["상품별 순표 합산"]
    E --> F{"매수 / 매도 / 관망 / 판단 불가"}
    F -->|매수·매도| G["계좌·포지션·주문 상태·위험관리 검사"]
    G -->|조건 통과| H["NH REST API 모의주문"]
    H --> I["실제 체결·청산 확인"]
    I --> J["손익·오류·복구 이력 저장"]
    F -->|관망·판단 불가| J
    G -->|조건 미충족| J
    classDef quant fill:#eaf2fa,stroke:#174a7e,color:#14243a;
    classDef execution fill:#e8f4ef,stroke:#167d67,color:#163c32;
    class D,E quant;
    class G,H,I execution;
```

```text
관계별 표 vᵢ = sign(선행 이벤트 확률 변화)
             × A→B 통계 부호 × B→F 사전 매핑 부호

상품별 순표 V = Σ vᵢ  (해당 전략이 선정한 관계만 합산)
V > 0: 매수   |   V < 0: 매도   |   V = 0: 관망
```

필수 관측·매핑 검증 실패 시 표를 임의로 0으로 바꾸지 않고 판단 불가로 처리합니다. 전체 후보가 10개 미만이거나 상품별 2쌍을 확보하지 못하면 해당 조건에 따라 판단을 중단합니다. Strategy 2에서 선정 관계가 없는 상품은 관망이며, 선정 관계가 모두 종료된 경우는 `INACTIVE`로 구분합니다. [실제 투표·판단 구현](week08/strategies/strategy1/nh_3day/strategy.py)

<a id="strategies"></a>
## Strategy Design

| 항목 | Strategy 1 · 상품별 Top 2 | Strategy 2 · 전체 Top 2 |
| --- | --- | --- |
| 선정 범위 | 상품마다 상위 2쌍 | 모든 상품 후보 중 상위 2쌍 |
| 정렬 기준 | 동결된 LLM 경제적 강도 → 통계 순위 | 동일 |
| 동결 후보의 실제 선정 | MES 2쌍 + ZT 2쌍 | ZT 2쌍, MES 선정 없음 |
| 방향 계산 | 통계 부호와 사전 매핑 부호 | 동일 |
| 설계상 특성 | 상품별 판단을 유지하나 낮은 상대 순위도 포함 가능 | 높은 순위에 집중하나 한 상품에 편중 가능 |
| 실제 운영 증거 | 12월 공개 모의거래 4건 | 독립 실체결 원장 미확인 |
| 안전한 기록 재생 | `python run.py --strategy 1 --date 2026-12-08` | `python run.py --strategy 2 --date 2026-12-08` |

위 두 운영 전략은 **모두 LLM 관계 선정 전략**입니다. 아래의 ‘통계 단독 vs LLM 결합’은 별도의 연구 실험입니다. Strategy 2의 [저장된 이론·가상 비교](week08/results/strategy_comparison.csv)를 실제 계좌 수익으로 표시하지 않습니다. 실행 사본의 출처와 동결 일정은 [상세 보고서](week08/README.md#strategy-and-execution)에 정리했습니다.

<a id="architecture"></a>
## System Architecture

```mermaid
flowchart TB
    subgraph LOCAL["연구·운영 환경"]
      K["Kalshi 수집·품질 검사"] --> Q["정량 분석·LLM 관계 평가"]
      Q --> Z["동결된 후보·매핑·평가"]
      K --> S["전략 엔진·위험관리"]
      Z --> S
      S --> N["NH 모의 API·주문·체결·포지션 검증"]
      N --> L["운영 원장·판단 스냅샷·복구 기록"]
      L --> P["별도 게시 작업: 정제·Thesis·검증"]
    end
    subgraph CLOUD["Cloudflare · 조회 전용"]
      P -->|허용 필드만 HTTPS 동기화| D["D1: 공개·개인 권한 분리"]
      D --> F["Pages Functions"]
      F --> W["Semantic Alpha 웹사이트"]
      B["정적 공개 보존본"] --> W
      U["개인 NH 모의계좌 HTTPS 조회"] --> R["요청 중 인증·허용된 조회 API만"]
      R --> W
    end
```

주문 엔진과 웹 게시 작업은 분리되어 있습니다. 기본 게시 주기는 **120초**이며, 웹 새로고침은 최신 동기화 완료본을 조회합니다. PC가 꺼져도 마지막 공개 기록은 유지되지만 새 기록 생성·전송에는 운영 환경이 필요합니다.

공개 데이터에는 계좌번호·인증정보·원시 시장 시계열을 넣지 않습니다. 개인 기록 동기화는 조회·쓰기 권한을 분리하고, 설치 없는 NH 모의계좌 조회는 요청 중에만 인증정보를 처리합니다. **웹 주문 기능은 없습니다.** [보안·개인 동기화](week08/public_futures/PERSONAL_SYNC.md) · [NH 직접 조회 범위](week08/public_futures/NH_PERSONAL.md) · [시장 데이터 공개 범위](week08/public_futures/MARKET_DATA_REVIEW.md)

<a id="results"></a>
## Experimental Results

### A. 예측시장 정보의 추가 가치

2026년 9월 1일–11월 29일의 기록 중, 두 상품·다섯 방식이 공통으로 평가 가능한 **15일**을 비교했습니다. 선물 가격 추세 기준선은 비용 후 **−$724.38**, Kalshi 통계 관계 전략은 **+$965.94**였습니다. 거래 횟수도 30건과 4건으로 달라, 이 차이를 정보 하나만 추가한 엄격한 인과적 효과로 해석하지 않습니다.

### B. 통계 단독 대비 LLM 경제적 재정렬

| 공통 15일 · 비용 후 가상 손익 | 관계 선정 | 방향 | 거래 수 | 손익 |
| --- | --- | --- | ---: | ---: |
| 선물 가격 추세 | 경제 관계 미사용 | 가격 추세 | 30 | −$724.38 |
| 통계 단독 | 통계 순위 | 통계 부호 | 4 | +$965.94 |
| **LLM 관계 재정렬** | **LLM 경제적 강도** | **통계 부호** | **5** | **+$1,250.00** |
| LLM 방향 판단 | 통계 순위 | LLM 부호 | 4 | −$268.44 |
| LLM 관계·방향 판단 | LLM 경제적 강도 | LLM 부호 | 3 | +$674.06 |

![저장된 공통 15일 결과를 이용한 전략별 비용 후 가상 손익 비교](week08/docs/assets/research-comparison.svg)

LLM 관계 재정렬의 차이 **+$284.06**은 **9월 16일 ZT 매도 한 건**에서 발생했습니다. LLM 방향 판단까지 적용한 결과는 더 낮았습니다. 당시 LLM 결과를 사후 재구성한 탐색적 백테스트이며, 원래 시점의 전향적 성과나 장기 우월성 검증으로 주장하지 않습니다. [원본 집계 CSV](week08/results/prior_research_202609_11.csv) · [일별 연구 원장](week07/results/signal_ledger.csv) · [기존 연구 검증](week07/results/VERIFICATION.json)

### C. 실제 NH 모의거래 · 2026년 12월 7일–10일

| 상품·방향 | 진입 KST | 청산 KST | 비용 전 실현손익 | 비용 확인 |
| --- | --- | --- | ---: | --- |
| ZT 매수 1계약 | 12/07 08:35:08 | 12/08 08:35:14 | +$39.06 | $16 |
| MES 매도 1계약 | 12/08 11:34:10 | 12/09 08:30:45 | $0.00 | $4 |
| ZT 매도 1계약 | 12/08 12:22:09 | 12/09 08:30:10 | +$117.19 | $16 |
| MES 매수 1계약 | 12/09 08:38:43 | 12/10 08:35:15 | +$286.25 | 미확인 |
| **합계 · 4건 청산** | | | **+$442.50** | 전체 순손익 미확정 |

![실제 청산일 KST에 귀속한 비용 전 누적 실현손익](week08/docs/assets/actual-cumulative-pnl.svg)

**대표 사례:** 12월 9일 MES 매수 1계약은 **7,233.50 → 7,290.75**에 청산되어 비용 전 **+$286.25**를 기록했습니다. 순표·지연 진입·실제 체결을 분리하여 [당일 판단 화면](https://semantic-alpha.pages.dev/?date=2026-12-09&asset=MES)과 [실제 원장](week08/results/actual_demo_trades.csv)에서 확인할 수 있습니다. 시각은 원장에 저장된 체결 확인 시각입니다.

**성과 해석의 범위**

- 비용 전 기준 **3승 1무·승률 75%**입니다. 비용이 확인된 3건만의 순손익 **+$120.25**를 전체 순손익과 구분합니다.
- **+0.4425%**는 공개 기준자본 $100,000 대비 비용 전 수익률입니다. 개인 계좌 전체 손익·입출금·잔고 기반 수익률이 아닙니다.
- 청산 지점의 비용 전 MDD는 **0%**이나 장중 위험이나 비용 후 전체 MDD를 의미하지 않습니다.
- 12월 8일 두 진입은 **관리자 승인 시간 예외**, 12월 9일 MES는 지연 진입입니다. 정규 시간 전략만의 성과로 일반화하지 않습니다.
- 12월 10일은 청산 결과가 있으며 신규 판단 스냅샷은 없습니다. 최신 관계나 사후 판단을 채워 넣지 않았습니다.

[날짜별 손익 CSV](week08/results/actual_demo_daily.csv) · [12월 9·10일 증빙 대조](week08/results/ACTUAL_TRADES_DEC09_10.md) · [발표자료 수치 대조](week08/presentations/README.md)

<a id="platform"></a>
## Semantic Alpha Web Platform

| 화면 | 확인할 수 있는 내용 |
| --- | --- |
| **관계 분석·투자 판단** | 날짜·상품·판단 시각, Investment Thesis, 후보·선정·제외 관계, 관계별 표와 실제 체결 |
| **전략 비교·검증** | 상품별 Top 2와 전체 Top 2의 구조·선정 관계·판단 차이, 저장된 LLM 기여 근거 |
| **거래 성과·운영** | 비용 기준을 일치시킨 KPI·손익 캘린더·누적 그래프, API 및 시스템 장애·복구 이력 |

<table>
<tr><th>전략 비교 · PC 다크</th><th>성과·운영 · PC 라이트</th></tr>
<tr><td><img src="week08/screenshots/readme/compare_chromium_1440_dark.png" alt="실제 배포된 전략 비교 화면"></td><td><img src="week08/screenshots/readme/performance_chromium_1440_light.png" alt="실제 배포된 성과와 손익 캘린더"></td></tr>
<tr><th>관계 분석 · 모바일 다크</th><th>성과·운영 · 모바일 라이트</th></tr>
<tr><td align="center"><img src="week08/screenshots/readme/desk_webkit_390_dark.png" width="300" alt="390px WebKit 관계 분석 화면"></td><td align="center"><img src="week08/screenshots/readme/performance_webkit_390_light.png" width="300" alt="390px WebKit 성과 화면"></td></tr>
</table>

<details>
<summary><strong>실제 후보 관계 네트워크와 선정 근거 보기</strong></summary>

![실제 배포된 12개 관계 후보와 MES·ZT 선정 경로](week08/screenshots/readme/network_desktop_dark.png)

</details>

Thesis는 **당시 동결된 LLM 평가의 검수 요약과 저장된 판단을 규칙 기반으로 설명한 문장**입니다. LLM 원문·사전 평가 시점·당일 판단·설명 생성 시각을 구분합니다. 관계 그래프의 밝기·굵기는 저장된 점수·순위·선정 여부를 표현하며, 빛의 흐름은 관계 방향을 나타냅니다. 실시간 자금 흐름이나 학습된 attention을 뜻하지 않습니다.

**개인 포트폴리오:** QR 접속은 로그인 없는 Team 10 화면이 기본입니다. 개인은 기존 계좌 연동 키로 자기 기록을 조회하거나, NH 모의계좌 키로 잔고·보유·체결·손익을 직접 조회할 수 있습니다. 실제 모의계좌 **1개**의 응답 대조가 완료되었으며, 서로 다른 실제 계좌 2개의 동시 조회와 물리 휴대전화 테스트는 미검증입니다. 개인 NH 화면에는 성과만 제공하며 전략 판단을 생성하지 않습니다. [검증 범위](week08/public_futures/NH_PERSONAL.md)

<p align="center"><a href="https://semantic-alpha.pages.dev/"><img src="week08/qr/Semantic_Alpha_QR.png" width="180" alt="Semantic Alpha 공식 공개 URL QR코드"></a><br><a href="week08/qr/Semantic_Alpha_QR.png">PPT용 고해상도 PNG</a> · <a href="week08/qr/Semantic_Alpha_QR.svg">벡터 SVG</a></p>

<a id="nh-engineering"></a>
## NH REST API Engineering

| 영역 | 구현·검증 내용 | 근거 |
| --- | --- | --- |
| 시세·계좌 조회 | 상품·호가·체결 내역·잔고·미결제·누적 손익을 용도별 대조 | [NH 연동 코드](week08/strategies/strategy1/nh_3day/) · [개인 조회 필드](week08/public_futures/NH_PERSONAL.md) |
| 주문·체결·청산 | 주문 의도와 실제 체결을 구분, 청산 후 포지션 확인, 부분·미확정 상태 처리 | [실제 체결 원장](week08/results/actual_demo_trades.csv) |
| 중복 주문 방지 | 계좌 잠금·저장된 주문 의도·잔고/주문내역 재대조, 응답 유실을 무조건 재전송하지 않음 | [운영 전략 코드](week08/strategies/strategy1/nh_3day/) |
| 장애 복구 | 관측 충돌·청산 지연·접수 미확정·내부 예외를 원인별 분리하고 재판단 이력 보존 | [운영 감사](week08/public_futures/audit_history.py) · [장애 공개 변환](week08/public_futures/incidents_public.py) |
| API 개선 제안 | 명세 차이·자료형 일관성·조건부 필수 항목·구독 코드 차이를 실제 확인 범위로 정리 | [검증된 제보 사례 5개](week08/public_futures/incident_reports.json) · [2주차 오류 분석](week02/README.md) |

운영 화면의 **9개 장애 그룹**과 **5개 API 검토 사례**는 별도 분류합니다. 반복 재시도는 한 장애로 묶고 정상 관망은 오류로 집계하지 않습니다. NH 응답 오류, 문서 불일치, 내부 코드 결함, 외부 관측 문제, 원인 미확정을 구분합니다. **HTTP 401이나 주문 응답 유실만으로 NH API 결함을 단정하지 않습니다.**

이 기록은 사용자가 주문 상태와 복구 가능 여부를 이해하게 하고, 제공자에게는 재현 조건·기대 응답·관측 차이를 전달하는 기반입니다. 모든 사례의 제보 접수나 제공자 수정 완료를 확인했다는 뜻은 아닙니다.

<a id="quick-start"></a>
## Quick Start

**Python 3.10 이상. 아래 명령은 저장된 기록의 검증·재생·조회이며 주문을 전송하지 않습니다.** `week08`만 복사해도 실행할 수 있고 기본 검증에는 외부 패키지나 API 키가 필요 없습니다.

```powershell
git -c core.longpaths=true clone --branch feat/semantic-alpha-final --single-branch https://github.com/Chanhee0129/NH-Futures-Pioneer-1st.git
cd NH-Futures-Pioneer-1st/week08
python -m venv .venv
# Windows PowerShell. macOS/Linux에서는 source .venv/bin/activate
.venv/Scripts/Activate.ps1
python -m pip install -r requirements.txt
python -X utf8 run.py --verify
python -X utf8 run.py --analyze
python -X utf8 run.py --strategy 1 --date 2026-12-08
python -X utf8 run.py --strategy 2 --date 2026-12-08
python -X utf8 run.py --serve
```

마지막 명령으로 [로컬 공개 화면](http://127.0.0.1:8812/)을 엽니다. 분석 결과는 `.local/`에 생성됩니다. `.env`는 위 검증에 필요하지 않습니다.

<details>
<summary><strong>개인 기록 연동과 NH 모의계좌 설정</strong></summary>

`.env.example`을 `.env`로 복사하고 **이미 기록을 생성하는 본인의 운영 원장 경로**를 `FAG_SOURCE_DIR`에 지정합니다. `NH_APP_KEY`, `NH_APP_SECRET`, `NH_CONFIG_FILE`, `NH_SHARED_LOCK_DIR`는 로컬 전용 설정이며 공개 저장소에 넣지 않습니다. [설정 예시](week08/.env.example) · [NH 모의 설정 형식](week08/nh-config.example.yaml)

```powershell
python -X utf8 run.py --personal --sync-once
python -X utf8 run.py --personal
python -X utf8 run.py --sync-status
```

이 명령은 **기존 개인 기록을 동기화**합니다. NH 키만으로 새 기간의 전략 매매를 시작하지 않습니다. 기본 운영 사본은 12월 7·8·9일 진입, 10일 최종 청산으로 동결되어 있으며 자동 활성화되지 않습니다. 주문 재개에는 본인 모의계좌·동결 입력·운영 승인 증빙과 별도 검증이 필요합니다. [상세 연동 절차](week08/public_futures/PERSONAL_SYNC.md)

Team 10 소유자는 기존 게시 설정과 쓰기 자격을 갖춘 환경에서 `python run.py --public-sync --sync-once`로 데이터를 게시합니다. 일반 방문자에게 공개 쓰기 권한을 제공하지 않습니다. 웹 코드 배포·무료 인프라 설정은 [배포 문서](week08/public_futures/README.md), 전체 연구 재계산에 필요한 별도 입력은 [연구 문서](week08/research/README.md)를 참고합니다.

</details>

### Repository Structure

```text
NH-Futures-Pioneer-1st/
├── README.md                   # 프로젝트 랜딩 페이지
├── week01/ … week07/           # 기존 주차별 연구·코드·기록 보존
└── week08/
    ├── README.md               # 상세 연구·실행·검증 보고서
    ├── run.py / .env.example   # 안전한 기록 검산·재생·조회·동기화
    ├── strategies/            # Strategy 1·2 운영 코드와 출처
    ├── research/backtest/      # 연구 코드·입력 명세
    ├── results/                # 실제 모의체결·연구 요약·검증 보고
    ├── public_futures/         # 웹 소스·Functions·정제·동기화·배포 설정
    ├── presentations/          # 최종·중간 발표 PDF 및 대조 기록
    ├── docs/assets/            # 브랜드·성과 시각화
    ├── screenshots/            # 실제 배포 PC·모바일 화면
    └── qr/                     # 공식 URL PNG·SVG
```

<a id="journey"></a>
## Project Journey · 8주간의 연구 발전

| Week | 과제 | 연구 및 개발 내용 |
| --- | --- | --- |
| [01](week01/) · [보고서](week01/README.md) | 준비과정 | GitHub·Notion 협업 기반, NH API 인증·현재가·호가 조회 확인 |
| [02](week02/) · [보고서](week02/README.md) | 국내상품 전략 | 국채선물 모멘텀 전략, 체결가격·주문 오류 분석 |
| [03](week03/) · [보고서](week03/README.md) | 해외상품 전략 | 예측시장 기반 원유선물 전략과 LLM 경제 시나리오 평가 |
| [04](week04/) · [보고서](week04/README.md) | 스프레드 전략 | 상대가치 매매와 LLM 위험관리 연구 |
| [05](week05/) · [보고서](week05/README.md) | 데이터 기반 전략 | XGBoost 금선물 방향 예측과 거래비용 평가 |
| [06](week06/) · [보고서](week06/README.md) | 위험관리 | ATR 위험관리와 PECO Risk Explorer |
| [07](week07/) · [보고서](week07/README.md) | 최종 프로젝트 연구 | Kalshi 선후행 탐색, LLM 재정렬, 공통 평가일 비교 |
| [08](week08/) · [보고서](week08/README.md) | 최종 프로젝트 | Semantic Alpha, 실제 NH 모의거래, 운영 복구·공개 조회 |

<a id="team"></a>
## Team Collaboration

**주식리딩방03 · 조찬희 · 지현준** — 활동 기간 **2026.10.21–2026.12.11**.

| 기여 영역 | 기록으로 확인한 역할·산출물 |
| --- | --- |
| Research & Strategy | 조찬희의 주차별 전략 구현·실행 리포트와 week02–06 제출 커밋, 지현준의 예측시장·경제 경로 연구 및 week07 비교 연구 |
| Trading Engineering | 조찬희의 모의거래 실행·과제 통합 기록, 팀원 복구 코드를 바탕으로 실행 흐름을 개선한 공동 검토 기록 |
| LLM Research & Evaluation | 지현준의 LLM Risk Manager 프롬프트·Kalshi 재정렬 연구, 팀 전략에 통합된 평가·비교 결과 |
| Web Platform & Visualization | 지현준의 PECO Risk Explorer·Semantic Alpha 보고서와 week08 웹·동기화 제출 커밋 |
| API Testing & Reliability | 지현준의 NH 체결가격 오류 검증·제보 기록, 팀의 주문 복구·실행 결과 대조 |

기여율이나 단독 소유권을 추정하지 않았습니다. Git 커밋 작성자와 공개 Notion의 개인 리포트 구분을 함께 확인했고, 공동 검토 기록은 공동 수행으로 표시했습니다. [기여 근거와 커밋](week08/docs/COLLABORATION.md)

[Research Archive](https://burly-jellyfish-fbd.notion.site/NH-REST-API-Pioneer-1-3eb5c117ceba8067bab2f01f1159c057)의 **개인 리포트·주차별 과제·To-Do List·일정**을 연결해 연구와 실행을 추적합니다. [Git Convention](https://burly-jellyfish-fbd.notion.site/Git-convention-4025c117ceba80e8b9fac16bde69e8cd)은 작업별 브랜치와 상대 팀원 리뷰 후 병합을 원칙으로 합니다. 이번 최종본도 **`feat/semantic-alpha-final`에서 검토하며 `main`에는 병합하지 않았습니다.**

## Future Directions

- **Predictive API Monitoring:** 정제된 오류 기록을 이용한 사전 이상 탐지와 LLM 보조 분석.
- **Collaborative Quant Research:** 사용자 동의와 데이터 권한을 전제로 경제 가설·검증 결과를 공유하는 협업 연구.
- **Cross-Market Expansion:** 다양한 선행·후행 관계와 선물상품, 이후 주식·ETF 시장으로 확장.

위 항목은 후속 연구 방향이며 현재 검증 완료 기능으로 제시하지 않습니다.

## References

- Kim et al. (2026), **[LLM as a Risk Manager: LLM Semantic Filtering for Lead–Lag Trading in Prediction Markets](https://aclanthology.org/2026.acl-industry.68/)**, ACL Industry Track, pp. 979–989. 통계 후보를 경제적 개연성으로 재정렬하는 연구 설계의 출발점입니다. 논문 성과와 우리 프로젝트 성과는 별개입니다.
- Diercks, Katz & Wright (2026), **[Kalshi and the Rise of Macro Markets](https://www.nber.org/papers/w34702)**, NBER Working Paper 34702. 거시 기대를 예측시장 데이터로 읽는 보조 연구의 참고 자료. [저자 데이터 페이지](https://econfutures.com/)
- **[NH선물 REST API 개발자센터](https://apidev.futures.co.kr/)** · [공식 SDK API 목록](https://github.com/NHFutures/Rest-Api-SDK/blob/main/docs/API.md).
- **[Kalshi API Documentation](https://docs.kalshi.com/welcome)** · [데이터 이용약관](https://kalshi-public-docs.s3.amazonaws.com/kalshi-data-terms-of-service.pdf).
- **[Cloudflare Pages](https://developers.cloudflare.com/pages/)** · [Workers Free 운영 범위](https://developers.cloudflare.com/workers/platform/pricing/) · [D1 운영 범위](https://developers.cloudflare.com/d1/platform/pricing/).

---

[상세 연구·실행 보고서](week08/README.md) · [최종 문서 검증 기록](week08/docs/FINAL_README_AUDIT.md) · [데이터 공개 범위](week08/public_futures/MARKET_DATA_REVIEW.md)

공개 코드는 연구·검토 목적의 제출물입니다. 별도 라이선스가 명시되지 않은 자료와 외부 시장 데이터에는 일괄적인 재배포 권한을 부여하지 않습니다.
