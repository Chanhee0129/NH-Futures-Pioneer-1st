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

**예측시장의 경제 이벤트를 통계로 연결하고, LLM으로 관계의 경제적 개연성을 평가하여 선물 매매 판단과 실제 실행 결과를 추적하는 연구 플랫폼이다.**

중간 프로젝트의 미국 중간선거·원유선물 연구에서 출발해, 다양한 경제 이벤트와 MES·ZT의 관계를 탐색하는 구조로 확장했다. **LLM은 관계의 우선순위**, **통계는 매매 표의 방향**, **전략·위험관리 엔진은 주문 가능 여부**를 담당한다.

| 확인 범위 | 핵심 결과 |
| --- | --- |
| NH 모의거래 · 12/07–12/10 | **비용 전 +$442.50 · 4건 청산 · 3승 1무** |
| 공개 기준 수익률 | **+0.4425%** · 기준자본 $100,000 대비, 실제 계좌 전체 수익률과 구분 |
| 공통 15일 백테스트 | 통계 **+$965.94** → LLM 재정렬 **+$1,250.00** · 차이 **+$284.06** |
| 판단 기록 | **17개** 최초·재판단 스냅샷 · **12개** 관계 후보 · MES / ZT |

**[Live Dashboard](https://semantic-alpha.pages.dev/)** · **[Research Archive](https://burly-jellyfish-fbd.notion.site/NH-REST-API-Pioneer-1-3eb5c117ceba8067bab2f01f1159c057)** · **[Final Presentation](week08/presentations/Semantic_Alpha_Final_Presentation.pdf)** · **[Quick Start](#quick-start)**

### 실제 관계 그래프 시연

![실제 Semantic Alpha에서 녹화한 선행 이벤트 → 후행 후보 → MES·ZT의 방향 흐름과 저장된 판단 근거](week08/docs/assets/semantic-alpha-relationship-flow.gif)

12월 9일 실제 운영 기록을 기반으로 최종 선정된 4개 경제적 관계와 상품별 투자 판단 근거를 시각화한 화면이다. 애니메이션은 선행 이벤트에서 후행 이벤트를 거쳐 선물상품으로 이어지는 관계의 방향을 표현한다. [원본 MP4](week08/docs/assets/semantic-alpha-relationship-flow.mp4) · [같은 날짜의 실제 화면](https://semantic-alpha.pages.dev/?date=2026-12-09&asset=MES&view=desk)

<a id="pipeline"></a>
## Research Pipeline

### Offline Research · 관계를 찾고 동결하기

```mermaid
flowchart TB
    subgraph candidates["① 데이터 수집과 후보 생성"]
        direction LR
        A["Kalshi 경제 이벤트의<br/>과거 확률 수집"] --> B["데이터 품질·<br/>유동성 검사"]
        B --> C["선행 A → 후행 B<br/>관계 후보 생성"]
    end
    subgraph ranking["② 관계 평가와 선물 연결"]
        direction LR
        D["Granger 검정<br/>통계 순위·A→B 부호 산출"] --> E["LLM으로 경제적 개연성 평가<br/>후보 순위 재정렬"]
        E --> F["후행 B → 선물 F<br/>사전 매핑"]
    end
    subgraph freeze["③ 전략 검증과 동결"]
        direction LR
        G["관계 선정·<br/>전략 구성"] --> H["백테스트·<br/>기준선과 비교"]
        H --> I["운영 전략·매핑·<br/>LLM 평가 동결"]
    end
    candidates --> ranking --> freeze

    classDef quant fill:#eaf2fa,stroke:#174a7e,color:#14243a;
    classDef semantic fill:#f1edf8,stroke:#6554a4,color:#342b51;
    class D,H quant;
    class E semantic;
```

**파랑은 통계 검증, 보라는 LLM의 관계 평가**입니다. LLM은 사건 설명을 읽고 경제적 전달 경로의 유무·강도·근거를 저장합니다. 운영 코드에서는 `none/low/medium/high`를 **0/1/2/3**으로 정렬하고 동점에 기존 통계 순위를 사용합니다. 이는 학습된 attention weight나 수익률 예측 점수가 아닙니다. [선정 함수](week08/strategies/strategy1/nh_3day/strategy.py) · [연구 입력과 재현 범위](week08/research/README.md)

### Online Trading · 동결된 관계를 당일 관측에 적용하기

```mermaid
flowchart TB
    subgraph observe["① 당일 데이터 확인"]
        direction LR
        A["당일 Kalshi<br/>확률 관측"] --> B["시각·신선도·중복·<br/>가격 충돌 검사"]
        B --> C["동결된 경제 관계·<br/>전략 적용"]
    end
    subgraph signal["② 상품별 매매 판단"]
        direction LR
        D["통계 부호로<br/>관계별 표 계산"] --> E["상품별<br/>순표 합산"]
        E --> F{"매매 방향<br/>판단"}
    end
    subgraph orders["③ 위험관리와 주문"]
        direction LR
        G["계좌·포지션·주문 상태<br/>및 위험관리 검사"] -->|통과| H["NH REST API<br/>모의주문"]
        H --> I["체결·청산<br/>확인"]
        G -->|미충족| K["주문 생략"]
    end
    J["손익·오류·복구 이력 저장"]
    observe --> signal
    signal -->|매수·매도| orders
    signal -->|관망·판단 불가| J
    orders --> J

    classDef quant fill:#eaf2fa,stroke:#174a7e,color:#14243a;
    classDef execution fill:#e8f4ef,stroke:#167d67,color:#163c32;
    class D,E quant;
    class G,H,I execution;
```

#### 관계별 표와 상품별 매매 신호

**① 관계별 표**　선행 이벤트 $A$의 현재 확률에서 직전 관측 확률을 뺀 값을 $\Delta p_i$라고 하면, 관계 $i$의 표는 다음과 같습니다.

$$
v_i = \text{sgn}(\Delta p_i) \cdot s_i^{A \to B} \cdot m_i^{B \to F}
$$

$s_i^{A \to B}$는 선행 이벤트 $A$와 후행 이벤트 $B$ 사이의 통계적 부호이고, $m_i^{B \to F}$는 후행 이벤트 $B$와 선물 $F$ 사이에 미리 정한 방향 부호입니다. 두 부호는 각각 $+1$ 또는 $-1$입니다. 확률 변화가 없으면 해당 관계의 표는 $0$입니다.

**② 상품별 매매 신호**　선물 $F$에 대해 전략이 선정한 관계 집합 $\mathcal{R}_F$의 표만 더합니다. 매수표와 매도표가 상쇄되면 관망합니다.

$$
V_F = \sum_{i \in \mathcal{R}_F} v_i,
\qquad
\text{신호}(F) =
\begin{cases}
\text{매수} & V_F > 0 \\
\text{관망} & V_F = 0 \\
\text{매도} & V_F < 0
\end{cases}
$$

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

위 두 운영 전략은 **모두 LLM 관계 선정 전략**입니다. 아래의 ‘통계 단독 vs LLM 결합’은 별도의 연구 실험입니다. Strategy 2의 [저장된 이론·가상 비교](week08/results/strategy_comparison.csv)를 실제 계좌 수익으로 표시하지 않습니다. 실행 사본의 출처와 동결 일정은 [상세 보고서](week08/README.md)에 정리했습니다.

## System Architecture

![Semantic Alpha 시스템 아키텍처: 조회 전용 웹·Cloudflare Functions·D1과 로컬 Kalshi 연구·NH 모의거래·공개 데이터 동기화](week08/docs/assets/semantic-alpha-system-architecture.svg)

## Experimental Results

### 통계 단독과 LLM의 역할 비교

| 공통 15일 · 비용 후 가상 손익 | 거래 수 | 손익(USD) |
| --- | ---: | ---: |
| 선물 가격 추세 | 30 | −724.38 |
| 통계로 관계·방향 선정 | 4 | +965.94 |
| **LLM으로 관계 재정렬 · 통계로 방향 결정** | **5** | **+1,250.00** |
| LLM으로 방향 판단 | 4 | −268.44 |
| LLM으로 관계·방향 모두 판단 | 3 | +674.06 |

수수료·슬리피지를 반영한 [원본 연구 CSV](week08/results/prior_research_202609_11.csv) 기준이다. 재정렬의 **+$284.06** 차이는 9월 16일 ZT 매도 한 건에서 발생했다. 소표본·사후 재구성 연구이며, 장기 우월성이나 통계적 선행성이 실제 인과관계임을 입증하지 않는다. Strategy 1·2 비교와 이 연구 비교는 별개다.

### 연구 방식별 손익 그래프

![저장된 공통 15일 백테스트 결과의 비용 후 손익](week08/docs/assets/research-comparison.svg)

### 실제 NH 모의거래 · 12월 7일–10일

![KST 실제 청산일 기준 비용 전 누적 실현손익](week08/docs/assets/actual-cumulative-pnl.svg)

**4건 청산 · 비용 전 +$442.50 · 3승 1무(75%)**. 12월 9일 MES 매수는 7,233.50에 진입해 다음 날 7,290.75에 청산했고 **+$286.25**를 실현했다. 마지막 청산 비용은 미확인이며, 비용을 확인한 앞선 3건 순손익 **+$120.25**와 전체 비용 전 손익을 구분한다. 12월 8일 관리자 시간 예외와 9일 지연 진입도 포함된 결과다.

[실제 체결 원장](week08/results/actual_demo_trades.csv) · [날짜별 판단·손익 기록](week08/public_futures/dist/data/public.json) · [상세 연구·운영 보고서](week08/README.md) · [중간 발표자료](week08/presentations/NH_Futures_Midterm_Presentation.pdf)

## NH REST API Engineering

| 활용 영역 | 검증·개선 내용 |
| --- | --- |
| 시세·계좌 | 호가·보유 포지션·주문 가능 수량·체결 내역을 주문 전후 대조 |
| 주문·체결·청산 | 주문 의도와 실제 체결을 분리하고 청산 후 잔여 포지션 확인 |
| 중복 주문 방지 | 계좌 잠금과 저장된 주문 의도 사용. 응답 유실 시 자동 재송신 대신 주문·잔고 재대조 |
| 장애 복구 | 관측 충돌, 청산 지연, 접수 미확정, 내부 예외를 구분하고 최초·재판단 이력 보존 |
| API 개선 제안 | 품목코드·오류코드 설명, 구독 코드, 조건부 필수 항목, 오류 응답 자료형을 확인 가능한 사례로 정리 |

[운영·주문 코드](week08/strategies/strategy1/nh_3day/) · [공개 가능한 API 검토 사례 5개](week08/public_futures/incident_reports.json) · [2주차 오류 분석](week02/README.md). API 명세 차이·실제 응답·내부 결함·외부 데이터 문제·원인 미확정을 구분한다. 정상 관망은 오류가 아니며, 제보 자료의 모든 항목이 거래 장애나 제공자의 결함 수정 완료를 뜻하지 않는다.

## Semantic Alpha Web Platform

**관계 분석·투자 판단 → 전략 비교·검증 → 거래 성과·운영**의 세 화면에서 날짜별 Thesis, 후보·선정 관계, 최초·재판단, 체결·손익 및 장애 복구를 연결한다. Thesis는 저장된 판단과 사전 평가를 설명한 문장이며, 당시 LLM 원문과 구분한다.

<table>
<tr><th>전략 비교 · PC 다크</th><th>거래 성과·운영 · PC 라이트</th></tr>
<tr><td><img src="week08/screenshots/readme/compare_chromium_1440_dark.png" alt="최신 배포 사이트의 전략 비교 화면"></td><td><img src="week08/screenshots/readme/performance_chromium_1440_light.png" alt="최신 배포 사이트의 성과와 손익 캘린더"></td></tr>
</table>

### 모바일 실제 화면

<p align="center"><img src="week08/screenshots/readme/desk_webkit_390_dark.png" width="280" alt="모바일 관계 분석·투자 판단"><img src="week08/screenshots/readme/performance_webkit_390_light.png" width="280" alt="모바일 거래 성과·운영"></p>

<p align="center"><a href="https://semantic-alpha.pages.dev/"><img src="week08/qr/Semantic_Alpha_QR.png" width="160" alt="Semantic Alpha 공개 웹사이트 QR"></a><br><a href="week08/qr/Semantic_Alpha_QR.png">PPT용 PNG</a> · <a href="week08/qr/Semantic_Alpha_QR.svg">SVG</a></p>

QR 접속 시 로그인 없이 Team 10 공개 포트폴리오를 표시한다. 공개 데이터에는 API 키·계좌번호·원시 시장 시계열을 넣지 않는다. [시장 데이터 공개 범위](week08/public_futures/MARKET_DATA_REVIEW.md)

<a id="quick-start"></a>
## Quick Start · main의 저장 기록 검증·조회

Python **3.10 이상**에서 실행한다. `week08/run.py`는 표준 라이브러리 기반의 오프라인 검증·기록 재생·정적 조회 도구이며, 아래 명령은 신규 주문이나 LLM 호출을 하지 않는다.

```bash
git clone --branch main --single-branch https://github.com/Chanhee0129/NH-Futures-Pioneer-1st.git
cd NH-Futures-Pioneer-1st/week08
python -m venv .venv
```

가상환경 활성화: Windows PowerShell은 `.\.venv\Scripts\Activate.ps1`, macOS·Linux는 `source .venv/bin/activate`.

```bash
python -m pip install -r requirements.txt
python run.py --verify
python run.py --analyze
python run.py --strategy 1 --date 2026-12-08
python run.py --strategy 2 --date 2026-12-08
python run.py --serve
```

브라우저에서 **http://127.0.0.1:8812/**를 연다. 검증·기록 조회에는 API 키가 필요 없다. 별도 API·전략 실험의 환경변수는 [`.env.example`](week08/.env.example)과 [week08 실행 안내](week08/README.md)를 따른다. 키는 개인 `.env`에만 보관하며, 이 Quick Start만으로 새 거래일 자동매매가 시작되지는 않는다.

## Team Collaboration

- **팀명**　Team10 주식리딩방03
- **팀원**　조찬희 · 지현준
- **활동 기간**　2026.10.21 ~ 2026.12.11 (8주)
- **주요 활동**　NH선물 REST API 시세 조회 · 국내외 선물 전략 설계 · 모의계좌 검증
- **최종 프로젝트**　Semantic Alpha · 예측시장 신호 분석 · 모의매매 기록 시각화

### [팀 노션 바로가기 ↗](https://burly-jellyfish-fbd.notion.site/NH-REST-API-Pioneer-1-3eb5c117ceba8067bab2f01f1159c057)

팀 노션에서 **팀원 개인별 리포트**, 주차별 활동 기록, 최종 프로젝트의 전략 설계·모의매매 결과·웹사이트 구현 과정을 볼 수 있다.

[![팀 노션 홈 화면. 주식리딩방03 팀 소개와 활동 기간, 과제 목록, Semantic Alpha 프로젝트 개요가 보인다.](week08/screenshots/team-notion.png)](https://burly-jellyfish-fbd.notion.site/NH-REST-API-Pioneer-1-3eb5c117ceba8067bab2f01f1159c057)

## 주차별 과제

주차를 누르면 해당 전략의 코드, 실행 방법과 증빙을 확인할 수 있다. 마감은 모두 2026년 해당일 23:59 KST다.

| 주차 | 마감 | 대상·과제 | 적용한 방법론 |
|---|---|---|---|
| [1주차](week01/README.md) | 10/23 | API 연결 · KOSPI200 선물 | 모의투자 인증으로 토큰을 발급받고, 현재가와 호가를 각각 조회해 응답을 확인했다. |
| [2주차](week02/README.md) | 10/30 | 국내 10년 국채선물 | 전일 종가와 당일 가격을 비교해 매매 방향을 정하고, 장 마감 전 정해 둔 시각에 진입·청산하는 모멘텀 전략을 구현했다. |
| [3주차](week03/README.md) | 11/06 | 마이크로 WTI 원유(MCL) | Polymarket의 미국 상원 선거 확률 변화를 원유 매매 신호로 바꾸고, 로컬 LLM으로 선거와 유가를 연결한 규칙의 경제적 근거를 검토했다. |
| [4주차](week04/README.md) | 11/13 | 삼성전자 주식선물·미니코스피200 | 두 상품의 일봉 수익률로 구한 베타에 맞춰 계약 수를 정했다. 1분봉 스프레드의 Z점수로 진입 후보를 찾고 Claude로 기업 뉴스가 가격 수렴 가정과 충돌하는지 검토했다. |
| [5주차](week05/README.md) | 11/20 | 마이크로 금(MGC) · 방향 예측 | 5분봉에서 가격·거래량 특징을 추출해 랜덤포레스트와 XGBoost를 비교했다. 선택한 XGBoost로 30분 뒤 가격 방향을 예측해 주문에 연결했다. |
| [6주차](week06/README.md) | 11/27 | 마이크로 금(MGC) · 위험관리 | 시간대별 변동성(ATR)으로 손절·익절 거리를 정했다. **PECO Risk Explorer**에서 신호, 손절·익절 발동, 실제 청산가를 시간순으로 대조했다. |
| [7주차](week07/README.md) | 12/04 | Event to Alpha · ZT·MES 연구 | 통계 순위와 LLM 재정렬로 고른 관계를 같은 기간에 백테스트했다. **Event to Alpha** 웹에서 날짜와 상품을 선택해 과거 신호와 가상 거래를 재생했다. |
| [8주차](week08/README.md) | 12/11 | Semantic Alpha · 최종 프로젝트 | Kalshi 경제 이벤트 계약과 선물 가격 사이의 관계를 바탕으로 미국 2년 국채선물(ZT)과 마이크로 S&P 500 선물(MES)을 모의매매했다. **Semantic Alpha** 웹에서 관계망, 재판단, 주문 상태와 체결을 연결해 신호가 실제로 어떻게 실행됐는지 추적했다. |

## Future Directions

- **Predictive API Monitoring:** 누적 오류 로그를 기반으로 장애 징후를 사전에 탐지하고, LLM 기반 원인 분석 및 대응 메커니즘을 고도화한다.
- **Collaborative Quant Research:** 개인정보와 독자적인 전략을 보호하면서 경제적 가설 및 검증 결과를 공유하는 공동 연구 환경으로 확장한다.
- **Cross-Market Expansion:** 다양한 선행·후행 경제 이벤트와 선물상품 간 관계를 탐색하고, 주식·ETF 시장으로 연구 범위를 확장한다.

## References

### Research Papers

- [LLM as a Risk Manager: LLM Semantic Filtering for Lead–Lag Trading in Prediction Markets](https://aclanthology.org/2026.acl-industry.68/) — ACL 2026
- [Kalshi and the Rise of Macro Markets](https://www.nber.org/papers/w34702) — NBER Working Paper, 2026

### Technical Documentation

- [NH선물 REST API 개발자센터](https://apidev.futures.co.kr/)
- [Kalshi API Documentation](https://docs.kalshi.com/welcome)
- [Cloudflare Pages](https://developers.cloudflare.com/pages/)
- [Cloudflare D1](https://developers.cloudflare.com/d1/)

---

**Semantic Alpha** · NH Futures Pioneer 1기 · Team 10 주식리딩방03

Statistical discovery. Semantic selection. Verified execution.
