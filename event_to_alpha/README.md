# Event-to-Alpha

**LLM-Augmented Daily Cross-Market Event Intelligence & Quant Research Platform** — 미국 금융 이벤트 → 경제적 메커니즘 → 국내 금융선물 4종.

최종 상태: **PRODUCT READY / RESEARCH ONLY** (근거는 [docs/FINAL_REPORT.md](docs/FINAL_REPORT.md)). REAL·DEMO 주문 0건.

## 구성

| 경로 | 내용 |
|---|---|
| `configs/RESEARCH_PROTOCOL.json`, `PROTOCOL_AMENDMENTS.json`, `PROTOCOL_FREEZE.json` | 결과 전 사전등록(커밋 2d03a99)과 수정 A1·A2(d39472b) |
| `data/` | KRX·FRED·NH DX 시장 패널(`market.py`), ALFRED·Fed 공식 발표(`official.py`), GDELT GFG(`gdelt_gfg.py`)·GKG(`gdelt_gkg.py`) |
| `events/` | 헤드라인 선택·근거 ID(`news.py`), LLM 구조화·검증(`llm.py`), 일별 레코드(`build.py`), 평가(`evaluate.py`) |
| `graph/` | 4계층 Cross-Market Graph(`cross_market.py`), 데이터 엣지 통계(`stats.py`) |
| `research/` | 특징(`features.py`), walk-forward·백테스트·통계(`engine.py`), H1–H3(`event_study.py`), 어트리뷰션, 전체 실행(`run_all.py`) |
| `query/engine.py` | 자연어 → 제한된 Query Spec → 고정 코드 실행 |
| `api/app.py`, `web/` | FastAPI Quant Data API + 웹사이트 (127.0.0.1:8797) |
| `nh/readiness.py` | NH 읽기 전용 점검, 주문 차단 |
| `outputs/` | 커밋되는 집계 결과(CSV/JSON, 스크린샷) |
| `docs/` | 보고서·화이트페이퍼·PRD·런북 |
| `data_local/` | git-ignored 원자료·파생 패널(KRX 공공누리 4유형, 헤드라인, FRED 지수값) |

실행 방법은 [docs/REPRODUCTION_COMMANDS.md](docs/REPRODUCTION_COMMANDS.md)에 있다.
