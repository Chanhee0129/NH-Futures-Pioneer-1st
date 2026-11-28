# FUTURES ALPHA GRAPH — Beta

**LLM-guided Economic Graph for Intraday Futures Alpha Discovery** · NH선물 REST API Pioneer 최종 프로젝트

LLM을 트레이더가 아니라 **Quant Researcher**로 사용합니다.

```
NH 전체 선물시장 탐색 → 경제적 관계 발견(LLM) → LLM 금융 팩터 생성(DSL) → 정적·통계 검증
→ 시간순 백테스트(비용 반영) → 전략 동결 → Holdout 1회 평가 → (운영자 승인 시) NH DEMO
```

결과 요약과 한계는 [reports/FINAL_REPORT.md](reports/FINAL_REPORT.md), Overnight 다중 트랙 연구의 결론은
[reports/FINAL_RECOMMENDATION.md](reports/FINAL_RECOMMENDATION.md)와 [reports/CROSS_TRACK_COMPARISON.md](reports/CROSS_TRACK_COMPARISON.md)에 있습니다.

**현재 결론 (2026-11-29)**: Track A(일봉 횡단면, 논문 방식) · Track B(장중 graph-guided) · Track C(일봉 순위 → 15–18 KST 1회 거래)
어느 트랙도 거래비용·다중검정(DSR)·기간 안정성을 통과하지 못했습니다. 승인된 전략이 없으므로 NH DEMO 주문은 차단 상태(NO-GO)입니다.
누적 LLM 비용 $1.96 / 상한 $50, Overnight 단계 신규 LLM 호출 0회, NH 주문 0건.

## 디렉터리

| 경로 | 내용 |
|---|---|
| `connectors/nh_readonly.py` | NH DEMO 읽기 전용 REST 클라이언트 (주문 경로 없음, 응답 캐시) |
| `connectors/nh_master.py` | NH 공개 종목 master 파일 다운로드·파싱 |
| `universe/build.py` | Discoverable Universe (상품·월물 분리, 호가단위·승수·증거금·거래시간) |
| `data/collect.py`, `data/nh_bars.py` | 일봉·5분봉 수집 (페이지네이션) |
| `data/panel.py` | 연구용 연속선물(무예견 롤, 비율 백어저스트) vs 실제 계약 가격 |
| `data/quality.py` | 무결성 감사, Research / Tradable Universe 분리, DEMO 주문가능수량 조회 |
| `graph/` | 경제적 관계 LLM 추출·검토, 통계/예측 그래프 계층, 근거 자료 레지스트리 |
| `factors/dsl.py` | 제한된 팩터 표현식 언어 (AST allowlist, 음수 시차 불가) |
| `factors/llm_generate.py`, `factors/traditional.py` | LLM 팩터 생성, 기존 금융 팩터 템플릿 |
| `validation/` | 정적 검증(중복·단위·예견·정합성), 통계 검증(ADF·EG·반감기·Kalman·시차회귀) |
| `backtest/engine.py`, `backtest/dsr.py` | 이벤트 백테스트(다음 봉 체결, 비용, 정수 계약, FX), Deflated Sharpe |
| `research/pipeline.py` | 단계별 연구 파이프라인과 비교 실험 (B0/B1/B2/B3/PROPOSED/BASELINE) |
| `research/llm.py` | Claude 호출 + 전체 기록(`artifacts/llm/calls.jsonl`) |
| `risk/limits.py`, `trading/` | 위험관리, 승인 파일, DEMO 주문 게이트, 엔진 |
| `backend/app.py`, `frontend/` | FastAPI + 9개 페이지 연구 터미널 (Portfolio Lab 포함) |
| `tests/` | 오프라인 단위 테스트 |
| `reports/` | 자동 생성 보고서, 최종 보고서, 화면 캡처 |
| `artifacts/` | 생성된 연구 데이터 (raw NH 응답은 git 제외) |

## 설치

```powershell
python -m venv --system-site-packages futures_alpha_graph\.venv
futures_alpha_graph\.venv\Scripts\python -m pip install -r futures_alpha_graph\requirements.txt
```

`futures_alpha_graph/.env` (git 제외)에 **인증정보 파일의 경로만** 적습니다. 형식은
[configs/local.env.example](configs/local.env.example). 키·시크릿·토큰은 로그·산출물·프론트엔드에 기록되지 않습니다.

## 재현 명령 (저장소 루트에서)

```powershell
$py = "futures_alpha_graph\.venv\Scripts\python"
# 1) 데이터 (NH REST 읽기 전용; 원시 응답은 artifacts/raw 캐시, git 제외)
& $py -m futures_alpha_graph.universe.build                 # master + NH REST 상품
& $py -m futures_alpha_graph.data.collect --since 2026-07-01 # 일봉 + 5분봉 (약 25분)
& $py -m futures_alpha_graph.data.quality --orderable-check  # 품질 감사 + Universe 분리 + 주문가능수량 조회
& $py -m futures_alpha_graph.data.daily_panel --collect      # 해외 상장 월물 전체 일봉 (Track A/C 장기 이력)
& $py -m futures_alpha_graph.data.daily_universe --collect   # 국내 연결선물 일봉 (cidx_yn=1)
& $py -m futures_alpha_graph.universe.import_audit           # REST 접근성 감사 → 상태 단계
& $py -m futures_alpha_graph.data.universe_v2                # universe-v2 (holdout 미사용 선정, 시점별 편입)
& $py -m futures_alpha_graph.data.integrity                  # 세션 경계 중복 · 결측 분류 · 원월물 유동성
& $py -m futures_alpha_graph.data.manifest                   # git에 올리지 않는 데이터의 Manifest (DATA_MANIFEST.json)

# 2) 기존 연구 (동결 결과; LLM 캐시 재사용)
& $py -m futures_alpha_graph.research.pipeline               # 장중 Economic Graph 북 (Phase 2 v2 설정: FAG_RESEARCH_CONFIG=research_v2.json)
& $py -m futures_alpha_graph.research.paper_track            # v1 원 논문 방식 단면 포트폴리오 (구 37개)
& $py -m futures_alpha_graph.research.freeze --verify v2_retrospective_20261129   # 동결 스냅샷 SHA-256 검증

# 3) Overnight 다중 트랙 (사전 등록: configs/overnight_tracks.json, configs/overnight_universe_v2.json; LLM·NH 호출 없음)
& $py -m futures_alpha_graph.research.track_a --universe OV  # Track A 해외 일봉 횡단면 (B0/B1/B2, LS/LO, static/dynamic, C0–C4, IPCA)
& $py -m futures_alpha_graph.research.track_a --universe KR  # Track A 국내
& $py -m futures_alpha_graph.research.track_b                # Track B v2 검증 + 유동성 재비용 + 저회전 B-LT v1
& $py -m futures_alpha_graph.research.track_c                # Track C 일봉 순위 → 15–18 KST 1회 거래
& $py -m futures_alpha_graph.research.cross_track            # 비교표 + FACTOR_PERFORMANCE.csv + TRANSACTION_COST_COMPARISON.csv

# 4) 테스트 · 웹사이트 · 캡처
& $py -m pytest futures_alpha_graph	ests -q                 # 단위·회귀·통합 테스트 (오프라인)
& $py -m uvicorn futures_alpha_graph.backend.app:app --port 8790   # 웹사이트 http://127.0.0.1:8790
& $py -m futures_alpha_graph.reports.capture                 # 9개 페이지 캡처 + 브라우저 콘솔/API 오류 검사 (Playwright)
```

`research.pipeline --force-llm`은 LLM 관계·팩터를 새로 생성합니다(새 API 호출·비용 발생). 현재
`configs/llm_policy.json`의 `new_calls_allowed: false` 때문에 모든 신규 LLM 호출은 실행 전에 차단되고
`artifacts/llm/blocked_attempts.jsonl`에 기록됩니다.

## Forward Test (변경 금지 프로토콜)

두 개의 동결 프로토콜이 있으며 Overnight 연구 결과로 덮어쓰지 않습니다. 둘 다 2026-11-30 이후 새 데이터에서만 평가하고 주문하지 않습니다.

```powershell
& $py -m futures_alpha_graph.research.forward collect        # runs/forward_protocol_20261130 (spec SHA 998505b9…) 신규 일자 수집
& $py -m futures_alpha_graph.research.forward evaluate       # 동결 전략의 forward 성과 (가상 체결 없음, 신호·백테스트식 평가)
& $py -m futures_alpha_graph.research.forward_test --collect # configs/frozen_design.json (da9f94c8…) 기반 forward test
```

universe-v2 기반의 새 forward 실험이 필요하면 새 버전으로 별도 사전 등록합니다 (FINAL_RECOMMENDATION 4절).

## Git에 포함하지 않는 데이터

NH 시세 데이터(5분봉·일봉 캐시 `artifacts/data/`, 원시 응답 `artifacts/raw/`)와 이를 포함한 정적 웹사이트(`site/`, `site.zip`)는
재배포하지 않습니다. 파일별 행 수·기간·SHA-256과 재수집 명령은 [DATA_MANIFEST.json](DATA_MANIFEST.json)에 있습니다.
인증정보는 `futures_alpha_graph/.env`(git 제외)에 **인증정보 파일 경로만** 적고, 형식은 [.env.example](.env.example)을 따릅니다.

## 웹사이트 정적 스냅샷 (서버 없이 열기)

`site/index.html`을 Chrome·Edge에서 더블클릭하면 서버와 인터넷 연결 없이 9개 페이지가 모두 열립니다.
압축본은 `site.zip`입니다. 모든 수치는 실제 백엔드 코드가 생성한 API 응답 1,160건을 `site/data.js`에 저장한 것으로,
라이브 사이트와 같습니다. NH 시세가 포함되므로 저장소에는 올리지 않고 위 명령으로 로컬에서 생성합니다. 용량을 줄이려고 상품 상세 차트는 2시간봉, 페어 차트는 약 700포인트로 줄였습니다.
라이브 서버에서만 되는 기능은 임의 페어·기간 조회와 내보내기 이후의 DEMO 엔진 상태입니다.
정적 스냅샷에는 경제적 관계 페어와 |corr| ≥ 0.6 통계 페어가 포함됩니다.

```powershell
& $py -m futures_alpha_graph.reports.build_static_site     # site/ 와 site.zip 재생성 (약 40초, git 제외 — 로컬 생성)
```

## NH DEMO 거래 엔진

```powershell
& $py -m futures_alpha_graph.trading.engine --check                         # 읽기 전용 연결 점검
& $py -m futures_alpha_graph.trading.engine --strategy STR-<factor> --once  # 신호만 기록 (주문 없음, 기본)
```

주문은 아래 조건이 **모두** 충족될 때만 나갑니다: 전략 상태 `OOS_PASSED`, 운영자가 직접 작성한
`configs/demo_approval.json`(spec hash 일치·유효 시간), 환경변수 `FAG_ENABLE_DEMO_ORDERS=1`, `--demo-orders`,
`trading_state/KILL_SWITCH` 없음, 위험 검사 통과. REAL 계좌 주문 경로는 구현되어 있지 않습니다(DEMO 호스트 고정).
이 저장소의 어떤 코드도 승인 파일을 자동으로 만들지 않습니다.

## LLM 비용 통제

프로젝트 전체 상한은 $50입니다. 매 호출 전에 비용을 추정해 상한을 넘으면 차단하고, $40 이상에서는 필수 호출만 허용하며, $30에 도달하면 보고합니다.
관계·팩터 생성 결과는 `artifacts/`에 캐시해 재사용합니다. 모델별 토큰·호출 수·누적 비용은 `artifacts/llm/calls.jsonl`과
Overview 페이지에 표시됩니다. 백테스트·forward test·DEMO 엔진에서는 LLM을 호출하지 않습니다.

## 데이터 출처

- 시세·상품·거래시간·증거금: NH선물 REST API (DEMO 서버, 읽기 전용) 및 NH 공개 master 파일.
- 외부 데이터는 사용하지 않았습니다. NH가 제공하지 않는 변수(현물·재고·Basis·해외 시장 OI)는 없는 상태로 둡니다.
