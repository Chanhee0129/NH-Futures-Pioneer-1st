# Semantic Alpha · Research, Execution & Verification

**EVENT-DRIVEN FUTURES RESEARCH** · NH Futures Pioneer 1기 · Team 10 주식리딩방03

[프로젝트 소개](../README.md) · [공개 웹사이트](https://semantic-alpha.pages.dev/) · [최종 발표](presentations/Semantic_Alpha_Final_Presentation.pdf) · [문서 검증 기록](docs/FINAL_README_AUDIT.md)

이 폴더는 **2026년 12월 7일–10일 NH 모의운영 기록**, 두 전략의 소스, 기존 연구 코드, Semantic Alpha 웹사이트와 동기화 코드를 포함합니다. `week08`만 복사해 기록 검산·분석·재생·공개 화면 조회를 실행할 수 있습니다. 전체 원시 연구 데이터 재배포나 새로운 날짜의 주문 자동 활성화는 포함하지 않습니다.

## 1. 확인된 결과와 자료 경계

| 범위 | 확인 결과 | 근거 |
| --- | --- | --- |
| 실제 모의거래 | 4건 청산, 비용 전 +$442.50, 3승 1무 | [실제 체결 CSV](results/actual_demo_trades.csv) |
| 비용 확인 범위 | 앞선 3건 순손익 +$120.25, 마지막 청산 비용 미확인 | [날짜별 손익](results/actual_demo_daily.csv) |
| 공개 기준 수익률 | $100,000 대비 비용 전 +0.4425% | 실제 계좌 잔고 기반 수익률과 구분 |
| 과거 판단 | 최초 3개·재판단 12개·관리자 실행 전 2개, 총 17개 | [공개 보존 데이터](public_futures/dist/data/public.json) |
| 연구 비교 | 공통 15일 통계 +$965.94, LLM 관계 재정렬 +$1,250.00 | [별도 연구 CSV](results/prior_research_202609_11.csv) |
| 운영 전략 비교 | 상품별 Top 2와 전체 Top 2의 저장된 판단·이론 결과 | [가상 비교 CSV](results/strategy_comparison.csv) |

연구 백테스트, 실제 NH 모의체결, 운영 전략의 이론 비교는 각각 다른 자료입니다. 전체 비용 후 순손익·현재 실제 계좌 수익률·독립 Strategy 2 실체결은 이 자료에서 확인되지 않습니다.

### 날짜별 실제 운영

| 날짜 KST | 당시 판단·실행 | 실현손익 귀속 |
| --- | --- | ---: |
| 12/07 | ZT 매수, MES 관망. ZT 1계약 진입 | $0.00 |
| 12/08 | 초기 관측 충돌 이후 MES·ZT 매도 재판단. 기존 ZT 청산, 관리자 시간 예외로 두 상품 진입 | +$39.0624 비용 전 |
| 12/09 | MES 매수, ZT 표 상쇄 관망. 전일 두 포지션 청산, MES 지연 진입 | +$117.1876 비용 전 |
| 12/10 | MES 청산. 신규 판단 스냅샷 없음 | +$286.25 비용 전 |

12월 8일 기본 화면은 실제 진입 전 저장된 **매도 판단**입니다. 최초 판단 불가와 후속 재판단을 시각별로 구분합니다. 12월 10일의 빈 판단 영역을 최신 관계나 새 LLM 응답으로 채우지 않습니다. [12월 9·10일 상세 증빙](results/ACTUAL_TRADES_DEC09_10.md)

<a id="strategy-and-execution"></a>
## 2. Strategy & Execution

### 관계 선정과 신호

[Strategy 1](strategies/strategy1/nh_3day/strategy.py)과 [Strategy 2](strategies/strategy2/nh_3day/strategy.py)는 저장된 LLM 관계 강도를 우선하고, 동점에는 통계 순위·계약 식별자·시차를 사용합니다. 메커니즘이 없으면 0, 강도 `low/medium/high`는 1/2/3입니다. 수익을 예측한 확률이나 학습된 신경망 가중치가 아닙니다.

```text
vote = sign(current_probability - previous_probability)
       × statistical_sign(A→B) × mapping_sign(B→F)
net  = sum(vote for selected relationships of the product)
```

| 조건 | 결과 |
| --- | --- |
| 필수 관측이 유효하고 net > 0 / < 0 | BUY / SELL |
| 필수 관측이 유효하고 net = 0 | WAIT: 무변화 또는 표 상쇄 |
| 필수 관측 결측·충돌, 이전 확률 0, 매핑 미확인 | UNDETERMINED |
| 전체 후보 10개 미만 | UNDETERMINED |
| Strategy 1에서 상품별 관계 2개 미확보 | UNDETERMINED |
| Strategy 2에서 해당 상품 선정 관계 없음 | WAIT |
| 선정 관계가 모두 종료됨 | INACTIVE |

`p1()`은 판단 시각 이후 자료를 제외하고, 24시간 초과·반복 체결·동일 시각 가격 충돌·불완전 페이지 수집을 구분합니다. 경제 가설의 참·거짓을 검증하는 조건과 데이터 유효성 조건은 다릅니다.

| 항목 | Strategy 1 | Strategy 2 |
| --- | --- | --- |
| 관계 선정 | 상품별 2쌍: MES 2 + ZT 2 | 전체 2쌍: 현재 ZT 2 |
| 코드 출처 | 실제 운영 사본 | 기존 전체 Top 2 제출 사본 |
| 실제 체결 | 공개 원장 4건 | 독립 체결 원장 미확인 |
| 진입 일정 | 12/07·08·09, 최종 청산 12/10 | 같은 동결 날짜 |
| 일정·복구 구현 | 저장된 운영 정책의 변경 이력 포함 | 별도 사본의 정책·활성화 조건 적용 |

두 사본의 위험관리·복구 정책이 모든 버전에서 같다고 가정하지 않습니다. 최신 파일이 과거 모든 시점에 적용됐다고 소급하지 않습니다. [원본·이관 해시](strategies/PROVENANCE.json) · [Strategy 1 운영 설명](strategies/strategy1/nh_3day/README.md) · [Strategy 2 운영 설명](strategies/strategy2/nh_3day/README.md)

### LLM, 통계 모델, 전략 엔진의 역할

| 주체 | 담당 | 하지 않는 일 |
| --- | --- | --- |
| 통계 분석 | 후보 선행성 검정·순위·A→B 부호 | 경제적 인과관계를 확정하지 않음 |
| 사전 LLM 평가 | 사건의 의미·전달 경로·강도·근거 평가 및 재정렬 | 운영 투표 방향을 새로 결정하지 않음 |
| 사전 매핑 | B→F 대상 상품과 부호 | 경제 가설을 경험적 확정 사실로 대체하지 않음 |
| 전략·위험관리 엔진 | 당일 관측 검증·순표·주문 가능 조건·체결 대조 | 관망·판단 불가를 강제 진입으로 변경하지 않음 |
| Thesis 생성기 | 동결 평가의 공개 요약과 확정된 판단을 문장으로 설명 | 미확인 이유·가격·LLM 원문을 새로 생성하지 않음 |

## 3. Standalone Quick Start

Python 3.10 이상에서 `week08` 폴더로 이동합니다. 외부 패키지 없이 실행할 수 있습니다.

```powershell
python -X utf8 run.py --verify
python -X utf8 run.py --analyze
python -X utf8 run.py --strategy 1 --date 2026-12-08
python -X utf8 run.py --strategy 2 --date 2026-12-08
python -X utf8 run.py --serve --port 8812
```

| 명령 | 실제 동작 |
| --- | --- |
| `--verify` | 공개 필드, 표 합계·판단, 가격·수량·승수·체결 손익, 날짜별 누적값 검산 |
| `--analyze` | 저장된 실제 거래와 전략 이론 비교를 `.local/`에 분석 |
| `--strategy 1/2 --date ...` | 해당 날짜의 저장된 전략 판단 재생, 주문 없음 |
| `--serve` | `http://127.0.0.1:8812/`에서 공개 정적 파일만 조회 |

명시적 `--verify`·`--serve`는 `.env`에 개인 연동 설정이 있어도 주문·동기화를 시작하지 않습니다. 인자 없는 `run.py`는 개인 연동 모드가 설정된 경우 기존 원장 동기화를 시작할 수 있으므로, 첫 실행은 `--verify`를 권장합니다.

### 설정과 동기화

[`.env.example`](.env.example)은 비어 있는 키와 경로 예시만 제공합니다.

| 환경변수 | 용도 |
| --- | --- |
| `SEMANTIC_ALPHA_MODE` | `personal`: 개인 기록 동기화 |
| `FAG_SOURCE_DIR` | 본인의 기존 `nh_3day` 운영 기록 경로 |
| `NH_APP_KEY`, `NH_APP_SECRET` | 본인의 NH 모의계좌 인증정보, 로컬에만 보관 |
| `NH_CONFIG_FILE` | [모의계좌 설정](nh-config.example.yaml)의 로컬 사본 |
| `NH_SHARED_LOCK_DIR` | 계좌 중복 실행 방지용 로컬 잠금 경로 |
| `WEEK08_RESEARCH_ROOT` | 별도로 허가받은 연구 입력 경로 |

```powershell
# 기존 원장을 개인 전용 공간에 동기화
python -X utf8 run.py --personal --sync-once
python -X utf8 run.py --personal
python -X utf8 run.py --sync-status

# Team 10 게시 자격·입력 설정을 가진 운영자만 사용
python -X utf8 run.py --public-sync --sync-once
```

**NH 키만으로 새 기간의 매매가 실행되지는 않습니다.** 두 엔진 사본의 날짜·전략·활성화 증빙은 동결 상태입니다. 기존 원장이 없으면 개인 동기화는 기록을 기다리며 가짜 체결을 만들지 않습니다. 인증정보·계좌 원장·연동 키·`view-link.txt`는 커밋하지 않습니다. [개인 연동 안내](public_futures/PERSONAL_SYNC.md)

## 4. Research Reproducibility

[research/backtest/](research/backtest/)에는 후보 탐색·통계 검정·저장된 LLM 캐시 재정렬·신호·가격 기준선·비용 검산 코드가 있습니다. 원시 시장 데이터·계약 원문·비공개 캐시는 공개하지 않았습니다.

| 검증 수준 | 제출본만으로 가능 여부 |
| --- | --- |
| 12월 저장 기록 재생·실현손익 검산·웹 조회 | 가능 |
| 공통 15일 연구 집계와 보존 원장 비교 | 저장 자료 범위에서 가능 |
| 원체결 수집부터 통계 후보·LLM 평가 전체 재실행 | 별도 입력·이용권한 필요 |
| 신규 NH 모의주문·새 날짜 자동 운영 | 본인 환경·별도 활성화 및 검증 필요 |

9–11월 연구는 60일 후보 창·30일 평가 창을 사용한 사후 재구성입니다. 공통 15일에서 통계 +$965.94, LLM 관계 재정렬 +$1,250.00이며 차이는 한 거래에서 발생합니다. 비용은 연구의 수수료·슬리피지 가정입니다. 12월 실제 비용·체결과 합치지 않습니다. [입력 명세](research/backtest/INPUTS.example.json) · [연구 범위](research/README.md)

## 5. Web Platform & Historical Records

**관계 분석·투자 판단 → 전략 비교·검증 → 거래 성과·운영**의 세 화면을 제공합니다. 검색 가능한 날짜 입력, 최초·재판단 선택, 상품 필터, 날짜·상품·스냅샷 URL 공유, 모바일 그래프 확대·이동을 지원합니다.

- **관계 네트워크:** 실제 188개 탐색 이벤트의 주제 묶음, 관계 후보 12개, MES·ZT 연결. 사전 검사에서 제외된 181개 계약에는 검증하지 않은 연결선을 만들지 않습니다.
- **중요도 표현:** 저장된 LLM 강도·통계 순위·최종 순위·선정 여부를 사용합니다. 학습된 attention weight가 아닙니다. [NETWORK_DESIGN](public_futures/NETWORK_DESIGN.md)
- **Investment Thesis:** 당시 판단·순표·관계별 표·기존 평가 요약의 규칙 기반 설명. 생성 시각과 판단 시각을 분리하고 실패 시 저장된 판단을 표시합니다.
- **성과:** 실제 청산일 KST에 귀속. 거래비용이 불완전하면 전체 표·캘린더·곡선·승률·MDD를 비용 전 기준으로 일치시키고 확인 순손익을 구분합니다. [PERFORMANCE_DESIGN](public_futures/PERFORMANCE_DESIGN.md)
- **장애:** 9개 운영 장애 그룹과 5개 API 검토 사례를 구분. 동일 재시도를 묶고 정상 관망을 제외합니다.

경제 관계의 성립·붕괴 임계값, 당시 경제 조건의 충족 여부, 일부 정책 적용 시각과 일부 LLM 검토 완료 시각은 미확인입니다. 데이터 유효성 검사 통과를 경제 가설 입증으로 표시하지 않습니다.

### 개인 포트폴리오

| 방식 | 데이터·인증 | 검증 범위 |
| --- | --- | --- |
| 기존 계좌 연동 키 | 개인 원장의 정제 기록, 조회/쓰기 키 분리, D1에 키 해시 저장 | 서로 다른 테스트 계정의 읽기·쓰기 격리와 증분 동기화 |
| NH App Key·Secret 직접 조회 | HTTPS 요청 중만 인증, DEMO 고정, 허용된 조회 API만 사용 | 실제 모의계좌 1개와 서버 응답 대조 |

NH 직접 조회는 누적 실현 손익·미실현 손익·보유 포지션·제공 범위 내 체결을 표시합니다. 웹 주문과 새 전략 판단은 없습니다. 개인 화면에서는 투자 판단·전략 비교 메뉴를 숨깁니다. 인증정보를 D1·파일·로그·브라우저 저장소에 영구 보관하지 않고, 갱신 시 재입력합니다.

서로 다른 두 실제 NH 계좌의 동시 조회, 비영 보유 포지션의 실계좌 자료 대조, 물리 iPhone/Android는 미검증입니다. Chromium·WebKit의 화면 검증과 실제 기기 인증을 구분합니다. [NH_PERSONAL](public_futures/NH_PERSONAL.md) · [실제 API 검증 요약](results/validation/nh_cloud_verification.json)

## 6. Publication & Security

독립된 게시 작업이 **120초 간격**으로 운영 원장을 읽습니다. 허용된 필드만 정제·검증한 뒤 D1을 갱신하므로 데이터 추가에 매일 웹 코드 재배포가 필요 없습니다. 새로고침은 최신 동기화 완료본을 조회하며 엔진 실행이나 주문을 요청하지 않습니다. API 실패 시 정적 보존본으로 복귀합니다.

판단·설명·네트워크·완료 체결의 삭제나 기존 확정 값 변경은 차단합니다. 설명 생성기 버전이 바뀌면 새 설명을 추가하고 이전 설명을 보존합니다. 공개 검수된 경제적 설명이 없는 신규 후보는 미확인으로 표시합니다. 주문 실행 경로에 설명 생성·배포 대기를 넣지 않습니다.

| 공개 가능 | 제외 |
| --- | --- |
| 정제된 자기 모의체결·파생 손익·판단 요약·운영 오류 유형 | NH 키·계좌번호·주문번호·토큰·원본 계좌 응답 |
| 실제 계약을 구분한 익명 노드·관계 순위·평가 요약 | 원시 호가·분봉·확률 시계열·계약 원문·원시 LLM 입력/응답 |

위 표는 **공개 웹 데이터의 범위**입니다. 과거 연구 폴더의 보존 자료는 각 주차 문서와 사용권한에 따릅니다. [시장 데이터 검토](public_futures/MARKET_DATA_REVIEW.md)

배포 대상은 `public_futures/dist/`와 Pages Functions이며 운영 엔진·개인 원장은 업로드하지 않습니다. [웹 배포 설명](public_futures/README.md) · [site.json](public_futures/site.json) · [wrangler.jsonc](public_futures/wrangler.jsonc)

Cloudflare Pages·Workers·D1 Free 범위에서 운영하며 유료 플랜·도메인·자동 결제는 추가하지 않았습니다. 무료 사용량·업로드 크기 제한이 있고 무제한 접속을 보장하지 않습니다. 기존 `futures-alpha-graph-team10.pages.dev`는 과거 경로·쿼리를 보존하여 새 주소로 이동합니다. [QR PNG](qr/Semantic_Alpha_QR.png) · [QR SVG](qr/Semantic_Alpha_QR.svg)

## 7. Submission Map

| 경로 | 내용 |
| --- | --- |
| `run.py`, `.env.example`, `nh-config.example.yaml` | 검산·분석·조회·개인 동기화와 비밀값 없는 설정 예시 |
| `strategies/` | 두 운영 코드 사본·판단·주문·복구·출처 해시 |
| `research/` | 이전 연구 코드·입력 형식·재현 경계 |
| `results/` | 실제 체결·일별 손익·연구 요약·검증 보고 |
| `public_futures/` | 최신 웹 소스·정적 파일·서버 함수·정제·동기화·배포 설정 |
| `presentations/` | 최종·중간 PDF, 파일 출처 및 수치 차이 |
| `docs/` | README 검증·협업 근거·시각화 재생성 코드 |
| `screenshots/readme/` | 이번에 실제 배포 주소에서 캡처한 대표 화면 |
| `qr/` | 공식 주소 고해상도 PNG·SVG |

기존 운영 검증은 [FINAL_REPORT](results/FINAL_REPORT.md)와 [STATUS](results/validation/STATUS.json), 이번 문서·패키지 검증은 [FINAL_README_AUDIT](docs/FINAL_README_AUDIT.md)를 참고합니다. 이전 검증 일자·범위를 이번 재검증으로 바꿔 쓰지 않습니다.

이번 제출은 **`feat/semantic-alpha-final`**입니다. 기반은 `codex/week08-public-history`의 `fa7bf92`이며, `main`·week01–07·기존 전략·거래 데이터는 변경하지 않습니다. Pages의 production branch 설정명 `main`과 GitHub 병합 여부는 별개입니다.
