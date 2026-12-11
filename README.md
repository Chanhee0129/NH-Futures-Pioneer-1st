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
| NH 모의거래 · 12/07–12/10 | **비용 후 +$402.50** · 비용 전 +$442.50 · 청산 4건 중 3승 1패 |
| 공개 기준 수익률 | **비용 후 +0.4025%** · 공개 기준자본 $100,000 대비 |
| 공통 15일 백테스트 | 통계 **+$965.94** → LLM 재정렬 **+$1,250.00** · 차이 **+$284.06** |
| 판단 기록 · 12/07–12/09 | 최초 판단과 재판단 **17건** · 체결가 전략의 후보 관계 **12개** · MES / ZT |

**[Live Dashboard](https://semantic-alpha.pages.dev/)** · **[Research Archive](https://burly-jellyfish-fbd.notion.site/NH-REST-API-Pioneer-1-3eb5c117ceba8067bab2f01f1159c057)** · **[Final Presentation](week08/presentations/Semantic_Alpha_Final_Presentation.pdf)** · **[Quick Start](#quick-start)**

### 실제 관계 그래프 시연

![실제 Semantic Alpha에서 녹화한 선행 이벤트 → 후행 후보 → MES·ZT의 방향 흐름과 저장된 판단 근거](week08/docs/assets/semantic-alpha-relationship-flow.gif)

12월 9일 실제 운영 기록을 기반으로 최종 선정된 4개 경제적 관계와 상품별 투자 판단 근거를 시각화한 화면이다. 애니메이션은 선행 이벤트에서 후행 이벤트를 거쳐 선물상품으로 이어지는 관계의 방향을 표현한다. [원본 MP4](week08/docs/assets/semantic-alpha-relationship-flow.mp4) · [같은 날짜의 실제 화면](https://semantic-alpha.pages.dev/?date=2026-12-09&asset=MES&view=desk)

<a id="pipeline"></a>
## Research Pipeline

### Offline Research · 관계를 찾고 동결하기

![Offline Research · 관계를 찾고 동결하기](week08/docs/assets/semantic-alpha-offline-pipeline.svg)

**파랑은 통계 검증, 보라는 LLM의 관계 평가**입니다. LLM은 사건 설명을 읽고 경제적 전달 경로의 유무·강도·근거를 저장합니다. 운영 코드에서는 `none/low/medium/high`를 **0/1/2/3**으로 정렬하고 동점에 기존 통계 순위를 사용합니다. 이는 학습된 attention weight나 수익률 예측 점수가 아닙니다. [선정 함수](week08/strategies/strategy1/nh_3day/strategy.py) · [연구 입력과 재현 범위](week08/research/README.md)

### Online Trading · 동결된 관계를 당일 관측에 적용하기

![Online Trading · 동결된 관계를 당일 관측에 적용하기](week08/docs/assets/semantic-alpha-online-pipeline.svg)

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

![Semantic Alpha 시스템 아키텍처 · 공개 포트폴리오 조회·Cloudflare Functions·D1과 로컬 Kalshi 연구·NH 모의거래·공개 데이터 동기화](week08/docs/assets/semantic-alpha-system-architecture.svg)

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

**청산 4건 · 비용 후 +$402.50 · 승률 75%**. 12월 9일 매수한 MES는 7,233.50에 진입해 10일 7,290.75에 청산했다. 비용 전 손익은 +$286.25이며 진입과 청산 수수료 각 $2를 차감한 순손익은 **+$282.25**다. 9일까지의 누적 순손익 +$120.25에 이 금액을 더하면 10일 누계와 일치한다.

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

**[관계 분석·투자 판단(Trading Intelligence)](https://semantic-alpha.pages.dev/?date=2026-12-09&asset=MES&view=desk)**에서 경제 이벤트 관계와 최초 판단·재판단을 확인한다. Investment Thesis는 저장된 사전 평가와 당일 판단을 바탕으로 작성한 설명이다.

[전략 연구(Strategy)](https://semantic-alpha.pages.dev/?date=2026-12-09&asset=MES&view=compare&page=archive-2026-12-09-trade)에서 관리자는 전략별 페이지와 하위 연구 기록을 만들고, 표와 그래프로 실험 결과를 정리한다. 수정 이력은 D1에 자동 저장된다. 방문자는 공개된 페이지만 읽을 수 있으며, 문서 편집은 매매 판단이나 주문에 영향을 주지 않는다.

[거래 성과·운영(Performance & Operations)](https://semantic-alpha.pages.dev/?date=2026-12-09&asset=MES&view=performance&pd=2026-12-09)에서 **12월 9일**을 선택하면 MES 매도 **−$4.00**과 ZT 매도 **+$101.19**의 청산 내역이 보인다. 이날 비용 후 실현손익은 **+$97.19**, 8일까지의 **+$23.06**을 더한 누적 순손익은 **+$120.25**다. 9일 새로 매수한 MES는 다음 날 청산돼 이 누계에서 제외했다.

> **2026년 12월 9일 · KST**　청산 3건 누적 · 비용 전 +$156.25 · 거래비용 $36.00 · **순손익 +$120.25 · 순수익률 +0.12025%**
>
> 날짜 선택은 거래 상세와 운영 이력에 적용된다. 성과 상단 지표는 전체 기간을 집계하므로, 9일 종료 시점의 누적액은 관계 분석·투자 판단 화면에서 확인한다.

<table>
<tr><th>전략 연구 · PC 다크</th><th>거래 성과·운영 · PC 라이트</th></tr>
<tr><td width="50%" valign="top"><a href="https://semantic-alpha.pages.dev/?date=2026-12-09&asset=MES&view=compare&page=archive-2026-12-09-trade"><img src="week08/screenshots/readme/compare_chromium_1440_dark.png" alt="12월 9일 공개 전략 연구 페이지와 판단 시점별 선정 관계 표"></a></td><td width="50%" valign="top"><a href="https://semantic-alpha.pages.dev/?date=2026-12-09&asset=MES&view=performance&pd=2026-12-09"><img src="week08/screenshots/readme/performance_chromium_1440_light.png" alt="12월 9일 순손익 97.19달러와 체결 3건 및 운영 이력"></a></td></tr>
</table>

### 모바일 실제 화면 · 2026년 12월 9일

<p align="center"><img src="week08/screenshots/readme/desk_webkit_390_dark.png" width="280" alt="12월 9일 종료 기준 누적 순손익 120.25달러와 MES 매수·ZT 관망"><img src="week08/screenshots/readme/performance_webkit_390_light.png" width="280" alt="12월 9일 당일 청산 2건과 신규 진입 1건"></p>

<p align="center"><a href="https://semantic-alpha.pages.dev/"><img src="week08/qr/Semantic_Alpha_QR.png" width="160" alt="Semantic Alpha 공개 웹사이트 QR"></a><br><a href="week08/qr/Semantic_Alpha_QR.png">PPT용 PNG</a> · <a href="week08/qr/Semantic_Alpha_QR.svg">SVG</a></p>

QR 접속 시 로그인 없이 Team 10 공개 포트폴리오를 표시한다. 공개 데이터에는 API 키·계좌번호·원시 시장 시계열을 넣지 않는다. [시장 데이터 공개 범위](week08/public_futures/MARKET_DATA_REVIEW.md)

<a id="quick-start"></a>
## Quick Start · main의 저장 기록 검증·조회

Team 10 수집기는 **35초 간격**으로 운영 기록을 D1에 동기화하고, 열려 있는 공개 화면은 **45초 간격**으로 갱신한다. 개인 기록 업로더의 기본 주기는 120초다. 실제 운영 장애와 별도 API 검토 사례는 구분해 표시한다. [통합 검증 범위](week08/docs/FINAL_INTEGRATION.md)

Python **3.10 이상**에서 실행한다. 아래 `week08/run.py` 명령은 표준 라이브러리 기반의 검증·기록 재생·정적 조회이며 신규 주문이나 LLM 호출을 하지 않는다. 개인 기록 동기화와 승인된 날짜 한정 운영은 별도 모드다.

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

브라우저에서 **http://127.0.0.1:8812/**를 연다. 로컬 정적 서버는 저장된 운영 기록을 조회하는 용도다. D1에 저장된 전략 연구 페이지는 [배포 사이트](https://semantic-alpha.pages.dev/?date=2026-12-09&asset=MES&view=compare&page=archive-2026-12-09-trade)에서 확인한다. 기록 검증에는 API 키가 필요 없다. 별도 실험의 환경변수는 [`.env.example`](week08/.env.example)과 [week08 실행 안내](week08/README.md)를 따른다. 이 절차는 자동매매를 시작하지 않는다.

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
