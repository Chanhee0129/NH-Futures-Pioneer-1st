# PECO Risk Explorer — Week 06

6주차 MGCZ26 XGBoost·ATR 위험관리 전략의 판단·위험관리·주문·청산을 **읽기 전용**으로 보여 주는 로컬 웹사이트와 자동 캡처 도구다. 전략과 주문 로직은 바꾸지 않는다.

| 구성 | 파일 | 역할 |
|---|---|---|
| Event Collector | `collector.py` | `results/trading/MGCZ26/`의 JSONL을 오프셋부터 증분 수집, 원장 읽기, 중복 제거, 세션·거래 연결 |
| 이벤트 모델 | `event_schema.py` | 정규화 필드, 12단계 판단 매핑, 캡처 분류 매핑, 계좌·토큰 마스킹 |
| Replay | `replay.py` | 날짜별 모델, `as_of` 이후 정보 숨김, Risk Monitor, 세션 대사 |
| Metrics | `metrics.py` | 원장 KPI·최대낙폭·추정 비용, 손익절가 계산, 백테스트·배수 산정 읽기 |
| Backend | `server.py` | 127.0.0.1 전용 GET 서버(주문·취소·청산 기능 없음) |
| Frontend | `static/` | Live Trading · Decision Explorer · Risk Analysis · Execution Audit · Evidence Gallery |
| Screenshot Worker | `capture.py` | Playwright Chromium 1920×1080, 이벤트 고정 URL 촬영, manifest·SHA-256 |
| 증빙 패키지 | `report.py` | 날짜별 summary·trace·감사 CSV·대사·검증 보고서 |
| TEST FIXTURE | `fixtures.py` | 실제 `TradingEngine`·`Events` 코드를 가짜 브로커로 구동한 테스트 로그 |

## 설치

```powershell
python -m pip install -r week06/explorer/requirements.txt
```

`playwright`는 캡처에만 필요하다. 설치된 Chromium이 없으면 `python -m playwright install chromium`을 실행한다.

## 실행 (저장소 루트, PowerShell)

```powershell
# 11월 25일 Historical Replay
python -X utf8 -m week06.explorer.server --host 127.0.0.1 --port 8060 --mode replay --date 2026-11-25

# 실시간 연결(실행 중인 엔진에 읽기 전용으로 연결)
python -X utf8 -m week06.explorer.server --host 127.0.0.1 --port 8060 --mode live

# 자동 캡처 Worker(별도 프로세스)
python -X utf8 -m week06.explorer.capture --url http://127.0.0.1:8060 --mode live

# 과거 날짜를 한 번만 캡처
python -X utf8 -m week06.explorer.capture --url http://127.0.0.1:8060 --mode replay --date 2026-11-25 --once

# 위 캡처 실행 후 manifest 검증
python -X utf8 -m week06.explorer.capture --url http://127.0.0.1:8060 --verify week06/screenshots/20261125/screenshot_manifest.json

# 날짜별 증빙 패키지
python -X utf8 -m week06.explorer.report --date 2026-11-25

# TEST FIXTURE 생성과 별도 서버(실제 거래 아님)
python -X utf8 -m week06.explorer.fixtures
python -X utf8 -m week06.explorer.server --port 8061 --mode fixture --date 2026-11-20
python -X utf8 -m week06.explorer.capture --url http://127.0.0.1:8061 --mode fixture --date 2026-11-20 --once
```

서버를 실행한 뒤 브라우저에서 [http://127.0.0.1:8060](http://127.0.0.1:8060)을 연다. 거래 엔진과 별도 터미널에서 실행하며, `--mode live`는 기존 실행 로그와 체결 원장의 변경을 읽는다. 현재 거래 엔진은 `observation.jsonl`을 생성하는 `--observe` 옵션을 제공하지 않으므로 실시간 호가 스냅샷이 없는 경우 해당 화면은 비어 있다. 캡처를 실행해 생성한 이미지와 manifest는 Evidence Gallery에서 조회할 수 있다.

## 운영 모드 표시

| 표시 | 조건 |
|---|---|
| LIVE DEMO | `--mode live`, `week06/run.py --trade --demo-orders` 프로세스 확인, 오늘 `SCHEDULED mode=NH_DEMO`, 데이터가 신선함 |
| OBSERVATION ONLY | 엔진이 `--demo-orders` 없이 실행 중 |
| PRECHECK | `--probe` 실행 중 |
| STALE | 엔진은 실행 중이지만 마지막 기록이 한계(관측 계측 10초, 없으면 330초)보다 오래됨 |
| DISCONNECTED | `--mode live`인데 엔진 프로세스가 없음 |
| HISTORICAL REPLAY / TEST FIXTURE | 재생 서버 / 픽스처 서버 |

과거 로그가 있다는 이유만으로 LIVE DEMO를 표시하지 않는다.

## 안전 규칙

* 웹 서버는 GET/HEAD만 허용하고 나머지는 405다. 거래 모듈과 NH 클라이언트를 import하지 않는다(테스트로 확인).
* 엔진이 실행 중이면 append-only 파일(`*.jsonl`, `trades.csv`)만 연다. `state.json`과 `cache/MGCZ26.csv`는 엔진이 `os.replace`로 교체하므로 Windows에서 읽기 핸들만으로도 교체가 실패할 수 있어 열지 않는다. 잠금 파일은 열지 않는다.
* 주문번호는 끝 4자리만, 계좌·토큰·키 필드는 `***`로 표시한다.
* 원본 로그(`runtime.jsonl`, `events.jsonl`, `observation.jsonl`)는 주문 식별자 등을 포함할 수 있다. 로컬에 보존하고 커밋할 파일은 경로를 지정해 추가한다.

## 증거 수준

| 표시 | 의미 |
|---|---|
| 원본 로그 | `runtime.jsonl`/`events.jsonl` |
| 관측 계측 | `observation.jsonl`(엔진 메모리 시세·상태 복사) |
| 체결 원장 | `trades.csv` |
| REPORT_DERIVED | `docs/*.md` 보고서 값(원본 로그 아님). `report_derived/YYYYMMDD.json`에 줄 번호와 함께 기록 |
| 계산값 | 원본 값으로 결정론적 계산 |
| TEST FIXTURE | 테스트 데이터 |

원본 로그가 없는 환경에서는 저장소의 `trades.csv`와 보고서에 근거한 정보를 표시한다. 예를 들어 11월 25일 22:35 거래의 손절가 3478.8과 발동 호가 3477.7은 원본 로그가 없을 때 REPORT_DERIVED로 표시한다.
