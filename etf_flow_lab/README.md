# ETF Flow Lab — Disclosure-Aware Futures Alpha Discovery (Track 2)

ETF 공시 및 운용 규칙에 기반한 구조적 선물 수급 예측과 투자 전략 발굴. 독립 프로젝트로, 기존 `futures_alpha_graph/`
및 Track 1 산출물은 수정하지 않습니다.

**결론 (2026-11-29)**: 원 논문의 종가 괴리 현상은 재현(R0, 기울기 −0.82)되었으나 H1(Daily Reset)·H2(월물 교체)
전략은 비용 차감 전후 모두 근거가 없어 **NO-GO**. NH REAL/DEMO 주문 0건. 외부 LLM 비용 $0.027 (정가 기준).
전체 내용: [reports/FINAL_REPORT.md](reports/FINAL_REPORT.md)

## Phase 2 (2026-11-29) — 데이터 복구 · 구조적 알파 탐색
기존 R0/H1/H2와 동결 프로토콜은 그대로 두고, 별도 버전으로 진행했습니다.
- 버전: `configs/h3_design.json`, `configs/h1v2_design.json`, `configs/h2v2_design.json` (각각 SHA-256 고정).
- 추가 LLM API 호출 없음. NH REAL/DEMO 주문 없음.
- 요약: [reports/PHASE2_REPORT.md](reports/PHASE2_REPORT.md)
- KRX 인증키 신청 방법: [reports/KRX_DATA_ACCESS.md](reports/KRX_DATA_ACCESS.md)

```powershell
& $py -m etf_flow_lab.data.collectors.nh_controls --since 20251201   # 처치 2 + 대조 8 종목 연속 1분봉 (NH 읽기 전용)
& $py -m etf_flow_lab.research.price_crosscheck                     # 바스켓 역산 가격 vs NH 실제 종가
& $py -m etf_flow_lab.research.h3_reversal                          # H3 DiD (탐색적)
# KRX 인증키(secrets/krx.env) 등록 후
& $py -m etf_flow_lab.data.collectors.krx --what etf --start 20260527 --end 20261127
& $py -m etf_flow_lab.data.collectors.krx --what futures --start 20100104 --end 20261127
& $py -m etf_flow_lab.data.normalizers.krx_panels
& $py -m etf_flow_lab.research.phase2_flow                          # H1-v2 / H2-v2
```

## Phase 3 (2026-11-29) — 공공데이터포털 데이터로 H1-v2 · H2-v2 · R0 확장
KRX Open API는 서비스 승인 대기 상태라서 data.go.kr 데이터로 진행했습니다.
- 사용한 API: 금융위원회_증권상품시세정보, 금융위원회_파생상품시세정보
- 버전: `configs/phase3_design.json` (`efl-phase3-explore-v1`, SHA-256 고정)
- 모든 결과는 탐색적(Retrospective)입니다.
- 추가 LLM 호출과 NH 주문은 없습니다.
- 보고서: [reports/PHASE3_REPORT.md](reports/PHASE3_REPORT.md) · 표: [reports/phase3_tables.md](reports/phase3_tables.md)
- 웹: 11번 Phase 3 페이지

`secrets/krx.env`에 `DATA_GO_KR_SERVICE_KEY=`(Decoding 키)를 넣은 뒤 아래 명령을 실행합니다.
```powershell
& $py -m etf_flow_lab.data.collectors.krx --what etf --source datagokr --start 20260501 --end 20261201
& $py -m etf_flow_lab.data.collectors.krx --what futures --source datagokr --start 20200101 --end 20261127
& $py -m etf_flow_lab.data.normalizers.krx_panels
& $py -m etf_flow_lab.research.price_crosscheck
& $py -m etf_flow_lab.research.phase2_flow      # 등록 설계 그대로 (H1-v2 / H2-v2)
& $py -m etf_flow_lab.research.phase3           # 확장 군 · R0 확장 · H3-v2
& $py -m etf_flow_lab.research.phase2_tables    # 보고서 표 생성
```

## 구조
| 경로 | 내용 |
|---|---|
| `connectors/` | NH DEMO 읽기 전용 REST 클라이언트(주문 경로 없음), NH master 파서, KRX Open API · data.go.kr 읽기 전용 클라이언트 |
| `data/collectors/` | 운용사 PDF·NAV 수집(ACE/PLUS/SOL), NH 선물 일봉·1분봉, 정중한 HTTP fetcher |
| `data/normalizers/exposure_panel.py` | 일별 공시 선물 노출(FE), 근월·차월 비중, CU 가치 |
| `disclosures/` | 공식 문서 수집, D0 규칙 파서, GPT/로컬 추출, 평가(96 source-verified 사례) |
| `llm/` | OpenAI Structured Outputs 클라이언트, 비용 가드(최악 비용 선예약), 로컬 Ollama 클라이언트 |
| `quant/` | 계약 산술, 리셋 수요 L(L−1)·A·r, 노출, 롤, 비용 C0–C4 |
| `graph/` | ETF Flow Graph (문서·공시 근거만, 일별 스냅샷) |
| `research/` | R0 재현, H1, H2, 통계, 산출물 생성 |
| `trading/` | 서버측 주문 차단(order_guard), 읽기 전용 모니터 |
| `web/` | FastAPI + 11개 페이지 (기존 디자인 시스템 계승, 10 = Phase 2, 11 = Phase 3) |
| `configs/` | 유니버스 seed, 사전등록 설계(`research_design.json` + SHA-256), LLM 라우팅 정책 |
| `reports/` | 모든 보고서·CSV·스크린샷 |

## 설치
```powershell
python -m venv --system-site-packages etf_flow_lab\.venv
etf_flow_lab\.venv\Scripts\python -m pip install fastapi==0.115.12 uvicorn==0.34.2 pytest
```
`etf_flow_lab/.env` (git 제외)에 인증정보 **파일 경로만** 기록 — 형식: [configs/local.env.example](configs/local.env.example).

## 재현 (저장소 루트)
```powershell
$py = "etf_flow_lab\.venv\Scripts\python"
& $py -m etf_flow_lab.data.collectors.managers --start 2026-05-27 --end 2026-11-27
& $py -m etf_flow_lab.data.collectors.nh_futures
& $py -m etf_flow_lab.disclosures.collect
& $py -m etf_flow_lab.data.normalizers.exposure_panel
& $py -m etf_flow_lab.disclosures.pilot --methods D0            # 오프라인
& $py -m etf_flow_lab.disclosures.pilot --methods D1,D2         # GPT (비용 가드, 캐시)
& $py -m etf_flow_lab.graph.build
& $py -m etf_flow_lab.research.r0_replication
& $py -m etf_flow_lab.research.h1_reset
& $py -m etf_flow_lab.research.h2_roll
& $py -m etf_flow_lab.research.outputs
& $py -m pytest etf_flow_lab\tests -q
& $py -m etf_flow_lab.web.app                                   # http://127.0.0.1:8792
```

## 원칙
- NH REAL 주문 금지, DEMO 주문 사용자 별도 승인 전 금지 — 서버측 403 차단.
- 원시 데이터·문서 원문·스냅샷은 git 제외 (`reports/DATA_MANIFEST.json`에 해시와 재수집 명령).
- 공시 바스켓 ≠ 실제 체결·포지션, NAV 괴리 ≠ 거래 가능한 차익, 문서 규칙은 효력일 이전에 소급 적용 시 표시.
