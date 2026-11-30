# REPRODUCTION_COMMANDS

저장소 루트에서 실행한다. 인터프리터는 Futures Alpha Graph venv(Python 3.10, pandas 2.3, scikit-learn 1.7, statsmodels 0.14, FastAPI 0.115, Playwright 1.64)를 **읽기 전용으로 재사용**한다(`event_to_alpha/run.sh`가 경로를 지정, `E2A_PY`로 변경 가능).
머신별 경로는 git-ignored `event_to_alpha/configs/local.json`에 둔다(`fag_artifacts`, `ollama_runtime_dir`). 비밀값은 저장소에 없다.

## 0. 사전 조건

- Track 1 KRX 패널: `<fag_artifacts>/track1_dataset/kr/kr_panel.parquet`, `kr_futures_all_rows.parquet` (data.go.kr, 공공누리 4유형 — 재배포 불가라 커밋하지 않음)
- NH 해외 연속 종가: `<fag_artifacts>/track1_dataset/continuous/nh_leading_unadjusted_close.parquet`
- 로컬 LLM: `powershell -File event_to_alpha/scripts/start_llm.ps1` (전용 포트 11437, 다른 세션의 11434/11435/11436과 분리)

## 1. 데이터

```bash
event_to_alpha/run.sh -m event_to_alpha.data.market fred          # FRED CSV (키 불필요)
event_to_alpha/run.sh -m event_to_alpha.data.market build         # MARKET_PANEL + PIT 점검
event_to_alpha/run.sh -m event_to_alpha.data.official             # ALFRED 최초값 + FOMC (약 15분, 캐시됨)
event_to_alpha/run.sh -m event_to_alpha.data.gdelt_gfg plan       # 표본일(수익률 무관, linspace) — 이미 configs에 동결
event_to_alpha/run.sh -m event_to_alpha.data.gdelt_gfg collect pilot30
event_to_alpha/run.sh -m event_to_alpha.data.gdelt_gfg collect sample240          # 파일당 약 250MB 스트리밍, 필터 결과만 저장
event_to_alpha/run.sh -m event_to_alpha.data.gdelt_gkg collect since 2025-01-01    # GFG 소멸 구간 대체
```

## 2. 이벤트·LLM·평가

```bash
event_to_alpha/run.sh -m event_to_alpha.events.build              # 헤드라인 선택 → 근거 ID → Qwen3-8B → 검증 → EVENT_DATASET
event_to_alpha/run.sh -m event_to_alpha.events.evaluate event_to_alpha/data_local/llm/reference_annotation_pilot.json
```

LLM 출력은 `data_local/llm/cache/<date>_<sha>.json`에 캐시된다(프롬프트·모델·입력 해시). 같은 입력이면 재호출하지 않는다.

## 3. 실험·보고

```bash
event_to_alpha/run.sh -m event_to_alpha.research.run_all          # 이벤트 스터디, B0–B4, 비용, 자본, 그래프 통계, 어트리뷰션
event_to_alpha/run.sh -m event_to_alpha.reports.data_docs         # DATA_MANIFEST, POINT_IN_TIME_AUDIT
event_to_alpha/run.sh -m event_to_alpha.nh.readiness check        # NH 읽기 전용 (약 13회 호출, 주문 없음)
```

## 4. 서비스·테스트

```bash
event_to_alpha/run.sh -m event_to_alpha.api.app                  # http://127.0.0.1:8797 , /docs
event_to_alpha/run.sh -m pytest event_to_alpha/tests -q
event_to_alpha/run.sh event_to_alpha/scripts/e2e_playwright.py    # 서버 실행 상태에서
```

## 5. 무결성 확인

```bash
# 사전등록 해시
event_to_alpha/run.sh -c "import json,hashlib;f=json.load(open('event_to_alpha/configs/PROTOCOL_FREEZE.json'));print({k:hashlib.sha256(open(k,'rb').read().replace(b'\r\n',b'\n')).hexdigest()==v for k,v in f['files'].items()})"
# 기존 연구 결과 미변경
git diff --stat origin/research/cost-aware-korean-factors -- futures_alpha_graph week01 week02 week03 week04 week05 week06
```
