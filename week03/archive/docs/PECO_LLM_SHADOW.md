# PECO 후보별 Local LLM Shadow

작성: 2026-11-03 KST. 제출: 2026-11-06 23:59 KST.

**후속 안전성 수정:** 아래의 `run.py` 무변경·CF-01/SF-02 미해결 설명은 Local Shadow 커밋 `93c46b1` 당시 기록이다. 이후 별도 Gate Audit에서 자동 신규 진입 신선도 차단과 2회/50 USD 기본 한도를 적용했다. 정치 신호·주문 복구·청산·LLM 정책은 보존한다. 최신 상태는 [PECO Gate Audit](PECO_GATE_AUDIT.md)을 따른다. 기존 검증 결과 파일은 덮어쓰지 않았다.

## 범위와 논문과의 차이

연구 질문: **정치적 기대 기반 원유 선물 매매에서 소형 로컬 LLM의 경제적 메커니즘 검증이 투자 의사결정 품질을 개선할 수 있는가?**

[Kim et al., ACL 2026](https://aclanthology.org/2026.acl-industry.68.pdf)은 Kalshi 시장 간 Granger 예측관계를 탐색한 다음 LLM으로 사건 설명의 전달 경로를 검토해 순위를 조정한다. 고정 매매 규칙으로 경제적 가치를 평가한다. Granger는 실제 인과관계의 증명이 아니다. PECO는 여러 통계적 관계를 발견한 실험이 아니라, 사전 선언된 H+ 하나와 Polymarket→MCL이라는 별도 시장 조합을 검토한다. 3일 행사·소수 사례로 논문 성과를 재현하거나 알파를 입증했다고 주장하지 않는다.

H+: 민주당 상원 기대 상승→정치적 압박→대이란 강경 대응 기대→원유 공급 위험→MCL 상승이라는 미검증 가설이다. H−는 의회 견제·군사행동 제약, H0는 추가 예측 정보 없음이다. 경제적 개연성과 60분 내 전달 및 거래 수익성은 별개다.

## 구조와 기존 코드 보존

```mermaid
flowchart LR
 P[Gamma 표시확률] --> S[기존 PoliticalSignal]
 S --> O[기존 NH 실행·청산·복구]
 S --> J[기존 Journal]
 O --> J
 J --> W[별도 Local Shadow Worker]
 E[시점 검증 근거] --> W
 W --> L[기존 LocalClient + LocalAnnotationStore]
 L --> R[판단·지연·캐시 기록]
 J --> C[S1 / S2 보고서]
 R --> C
```

`run.py`는 한 바이트도 변경하지 않았다. 표준 라이브러리 단독 실행, ±2%p·기준확률 재설정·재무장·TTL·수량 1·손절·익절·복구를 보존한다. `political_signal_state`, `probability_observation`, `order_intent`, `fill_confirmed`, `trade_completed` 기존 이벤트를 재사용하며 추가 로그를 거래 루프에 쓰지 않는다. collect 모드도 후보를 기록하므로 NH 인증 없이 평가할 수 있다.

기존 `local_client.py`의 loopback·digest·양자화 확인·구조화 출력·시간 제한·다운로드/클라우드/리다이렉트 금지를 재사용한다. `local_cache.py`에 선택적인 입력·검증·주석 함수 세 개를 전달할 수 있게 했다. 전달하지 않으면 기존 B4 경로가 그대로 실행된다. B4 설정·프롬프트·스키마·결과는 변경하지 않는다. 네트워크 클라이언트를 중복 작성하지 않았다.

Worker는 NH 모듈·클라이언트·인증 파일을 사용하지 않고 로컬 모델에만 접속한다. 시작 시 상속된 NH/LLM API 자격증명 환경변수를 제거한다. 거래 프로세스는 Worker 출력이나 완료 여부를 읽지 않는다. 같은 OS 사용자로 실행되므로 별도 OS 계정/파일 ACL 샌드박스까지 제공하는 것은 아니다. 코드의 단방향 경계·자격증명 비사용과 OS 보안 격리를 혼동하지 않는다.

## 설정과 정책

`config/peco_llm_shadow.yaml`은 기본 `enabled: false`, `mode: SHADOW_ONLY`다. `--enable-local` 또는 명시적으로 바꾼 enabled 설정만 실제 모델을 켠다. `run.py --llm-shadow`는 기존 사전 관계 평가 옵션이며 이 로컬 Worker를 켜는 옵션이 아니다.

- 모델: `qwen3:8b-q4_K_M`, digest `500a1f067a9f782620b40bee6f7b0c89e17ae61f686b92c24933e4ca4b2b8b41`
- 로컬 주소: `http://127.0.0.1:11435`; 검증 런타임 Ollama `0.40.13`
- temperature 0, seed 7, think false, num_ctx 8192, num_predict 768, timeout 120초
- PECO 캐시 원장 하루 최대 20회 시도. 실패·타임아웃·강제 종료도 예약을 소모한다. E1/E2 각각 한 번의 평가이므로 양쪽 실행은 후보당 최대 2회다.
- 실제 평가 horizon은 `manifest.json.config.hold_min`에서 읽는다. 설정의 기본 60분을 실제 S1 값 대신 덮어쓰지 않는다.
- 프롬프트 `PECO-local-semantic-v1`, 스키마는 B4 BLOCK 대신 VETO를 사용한다. 기존 B4 스키마는 변경하지 않는다.
- 검증된 근거 ID·방향·horizon·반대 가설 없이 ALLOW할 수 없다. 응답 추가 필드로 수량·주문을 넣으면 무효다. ABSTAIN은 기술 오류와 의미적 근거 부족을 구분해 저장한다.

## 근거 등록

`config/peco_llm_evidence.json`에는 확인한 공식 배경자료 3건을 등록했다. 최신 이란 정책 뉴스로 취급하지 않는다.

1. [Dallas Fed 공급 차질 확률 연구](https://www.dallasfed.org/~/media/documents/research/papers/2024/wp2403r2.pdf): 공급 차질이 실제 발생하지 않아도 기대 변화가 원유 가격과 연결될 수 있다는 일반 모형이다. 상원·이란 정책·60분 전달을 검증하지 않는다.
2. [Federal Reserve 원유 선물 위험 프리미엄 분석](https://www.federalreserve.gov/econres/notes/feds-notes/convenience-yields-risk-premiums-and-the-interpretation-of-oil-futures-prices-during-geo-conflict-20261009.html): 선물가격에는 위험·유동성 프리미엄이 포함되므로 단순 기대 현물가격과 동일하지 않다.
3. [미 의회 공식 헌법 해설 2024 보충판](https://constitution.congress.gov/static/files/GPO-CONAN-2024-SUPP.pdf): 의회의 전쟁·제한적 무력사용 승인 역할에 관한 제도적 배경이다. 특정 대이란 정책 결정을 입증하지 않는다.

원본 발표일의 시각이 없으면 해당 날짜·월·년의 보수적 상한을 사용하고 근거를 함께 적었다. 수신시각은 이번 실제 확인 이후 등록시각이다. 과거 후보에 이 문서들이 자동 소급 포함되지 않는다. 기존 `peco_evidence.json`의 AP 기록은 보존했다. 이번에는 원문 접근을 재확인하지 못해 새 PECO Local 기본 근거에 넣지 않았다.

수동 등록 구조:

```json
{
  "evidence_id": "유일한 문서 ID",
  "source_url": "https://공식-또는-검증된-원문",
  "published_at": "시차를 포함한 ISO 발표시각",
  "received_at": "실제 수신시각",
  "source_type": "news",
  "text": "검증한 내용만 요약"
}
```

최대 10건. `published_at <= received_at <= signal_decision_at`을 만족해야 한다. `news`는 7일 초과 시 제외하며, 오래된 제도·연구는 `official`/`analysis`로 명시한다. 미래 문서·중복 ID·민감정보·명령 삽입이 감지된 문서는 제외 사유를 기록한다. 텍스트는 항상 비신뢰 인용 자료로 전달한다. 입력이 context 예산을 초과하면 조용히 자르지 않고 오류/ABSTAIN으로 남긴다. 발표·수신시각을 수동 등록자가 허위 기재했는지 자동 입증하는 기능은 아니다.

## 후보와 시간 무결성

signal ID는 세션 ID, 기존 candidate ID, 기준확률 generation, created_at, 방향의 해시다. 같은 후보가 다시 관측돼도 한 번만 평가한다. E1/E2는 분리된 실험이며 각 실험 내 한 번이다.

평가 전 claim과 당시 입력을 위한 후보 스냅샷을 fsync/원자적 교체로 남긴다. 실행 중단 후 claim만 남으면 ABSTAIN으로 복구하고 자동 재추론하지 않는다. 출력 디렉터리의 OS writer lock과 캐시의 SQLite 예약 트랜잭션을 함께 사용한다. 원래 판단의 완료시각·해시를 보존하며 캐시를 꺼내 쓴 시각도 따로 기록한다. 다른 출력 디렉터리를 임의로 사용해 재실행하는 것은 새 연구 실행이며, 기존 경로로 재개하는 것이 원칙이다.

`signal_created_at`, `signal_decision_at`, `llm_started_at`, `llm_completed_at`, `llm_used_at`, `s1_order_submitted_at`을 구분한다. 모델의 실제 완료시각을 과거로 지정하는 CLI 옵션은 없다. 합성 테스트에만 주입 시계를 쓴다.

## S1 / S2 비교 범위

- E0는 원본 S1이다. E1/E2의 VETO·ABSTAIN에 대응한 S1 손실/이익을 각각 막았을 손실·놓쳤을 수익으로 기록한다.
- `matched_*`는 늦은 판단도 포함하는 **사후 기술통계**다. 실제 주문 전에 사용 가능했던 경우만 `timely_*`에 포함한다. 두 수치를 섞지 않는다.
- S2는 LLM 완료와 실제 사용 시각 중 늦은 시각 이후의 다음 유효 bid/ask를 사용한다. LONG은 ask 진입/bid 청산, SHORT는 반대다. 1계약, 같은 고정 편도 수수료, 스프레드 포함, 추가 슬리피지 0은 명시적 연구 가정이다. 실제 NH 체결이 아니다.
- 최대 보유·손절·익절·정치확률 기준 복귀·세션 청산·일일 손실·진입 한도·cooldown·최대 1포지션을 재평가한다. 청산 조건을 만든 호가와 그 뒤 체결 가정 호가를 구분한다. 이 구현은 보수적인 호가 기반 추정이며 실제 시장가 주문 지연을 정확히 재현하는 모형은 아니다.
- 호가가 없거나 보유 중 관측 간격이 과도하면 NOT_ESTIMABLE, 신호 TTL을 넘으면 NOT_EXECUTABLE이다. S1 미체결 후보를 실제 거래로 표시하지 않는다.
- **S1 후보·기준확률 경로에 조건부인 비교**다. LLM으로 걸러낸 뒤 기준확률이 달라지는 완전히 독립된 S2 전략을 재구성했다고 주장하지 않는다. S1 완료 거래와 대응되는 경로만 비교하며, collect-only 후보에는 NH 실현손익이 없다.
- 동일 입력의 캐시 일치와 새로운 독립 추론의 일관성은 다르다. 이번 독립 반복 추론 일관성은 NOT_MEASURED다. 소수 사례의 정확도·유의성은 보고하지 않는다.

## 안전성 감사

**Critical Finding CF-01 — 미해결:** `run.py`는 Gamma에서 `source_price_freshness_verified=False`를 저장하지만 이 값 자체로 demo 신규 진입을 차단하지 않는다. 최근 수신과 원천 가격 갱신은 다르다. 질문/YES outcome은 검사하지만 runtime의 asset ID 변경을 고정 토큰과 비교해 차단하는 게이트도 없다. 새 Worker는 고정 asset ID를 확인하지만 S1 주문을 차단하는 권한이 없으므로 S1 안전성 수정으로 간주할 수 없다.

**Safety Finding SF-02 — 미해결:** `--max-entries 0`, `--daily-loss-usd 0`은 기본 제한 해제다. 운영 설정에서는 2회/50 USD를 명시하되, 그것만으로 CF-01이 해결되지는 않는다.

이번 범위에서 S1 주문 경로를 수정하지 않았으므로 별도 안전성 코드 커밋은 만들지 않았다. 실제 모의주문은 이 통합 검증에서 보내지 않았으며 데이터 사전검증·별도 승인 후 다룬다. 실계좌 경로는 추가하지 않았다. 기존 CLOB 451, 원천 가격 시각 미확인, 야간 수집 공백은 그대로다.

## 실행 명령

아래는 `{REPOSITORY}`에서 실행한다. 기본 Python은 `D:\python310\python.exe`다.

```powershell
Set-Location '{REPOSITORY}'

# 독립 S1: 공개 확률 수집 및 기존 정치 후보 기록. NH 인증·주문 없음.
D:\python310\python.exe week03/run.py --mode collect --end 23:30 --max-entries 2 --daily-loss-usd 50

# 기존 로컬 서버 시작: 자동 설치·다운로드 없음
.\week03\tools\local_llm.ps1 -Action Start -RuntimeRoot ..\..\local_runtime
.\week03\tools\local_llm.ps1 -Action Status -RuntimeRoot ..\..\local_runtime

# 저장된 실제 collect 기록 평가: 이 기록에는 후보 0건이므로 추론하지 않음
D:\python310\python.exe -m week03.src.research.peco_shadow_runner --source week03/results/single_run_20261103_101717_b3e41d --output week03/runtime/peco_local/saved_collect --config week03/config/peco_llm_shadow.yaml --enable-local --experiment E2 --once

# 별도 터미널: 방금 S1이 출력한 결과 폴더를 선택해서 추적
$s1Run = (Get-ChildItem .\week03\results -Directory -Filter single_run_20261103_* | Sort-Object LastWriteTime -Descending | Select-Object -First 1).FullName
D:\python310\python.exe -m week03.src.research.peco_shadow_runner --source $s1Run --output week03/runtime/peco_local/live_20261103 --config week03/config/peco_llm_shadow.yaml --enable-local --experiment E2 --follow --max-seconds 28800

# Worker 중단은 해당 터미널 Ctrl+C. 같은 source/output/config로 재개.
# 보고서 재생성은 Worker 종료 후 실행. 모델·브로커 호출 없음.
D:\python310\python.exe -m week03.src.research.peco_shadow_report --source $s1Run --output week03/runtime/peco_local/live_20261103

# 이번 작업이 관리하는 서버만 식별해서 종료
.\week03\tools\local_llm.ps1 -Action Stop -RuntimeRoot ..\..\local_runtime
```

날짜·결과 폴더는 실행일에 맞춘다. `Get-ChildItem` 결과가 의도한 S1 폴더인지 manifest를 확인한다. 출력 폴더의 고정 설정이 달라지면 덮어쓰지 않고 오류로 중단한다. 현재 후보별 로컬 Worker나 미래 날짜 예약 작업을 상시 실행해 둔 것은 아니다. 기존 장기 시장 수집기는 변경하지 않았다.

오프라인/실제 로컬 검증:

```powershell
# 모델 없이 Mock + 합성 경로. output은 새 경로여야 함.
D:\python310\python.exe week03/scripts/validate_peco_local_shadow.py --output week03/runtime/peco_local/new_mock

# 서버가 켜져 있을 때만 실제 로컬 모델 4회; 시장 후보/체결은 합성임
D:\python310\python.exe week03/scripts/validate_peco_local_shadow.py --output week03/runtime/peco_local/new_real_model --real-local

D:\python310\python.exe -m unittest discover -s week03/test -p test_single_run.py -v
New-Item -ItemType Directory -Path week03/runtime/peco_local -Force | Out-Null
D:\python310\python.exe -m pytest week03/tests week03/test -q --basetemp=week03/runtime/peco_local/new_pytest
```

## 이번 실행 결과

- 새 PECO 테스트 56개, 기존 B4 Local 31개 포함, **3주차 총 535 PASS**.
- week02까지 전체 **734 PASS / 3 FAIL / 1 SKIP**, subtests 154 PASS. 실패는 기존 week02 토큰 수명 검사 세 건이며 파일은 변경하지 않았다.
- 실제 Qwen 합성 후보 평가 4건: 전부 OK/ABSTAIN. 지연 5.781, 1.672, 1.500, 1.734초. 3건의 배경 근거로 H+의 단기 전달을 입증하지 못했다. 같은 응답 캐시 4건 재사용, 새 호출 0건, 원래 완료시각 보존.
- Mock 합성 비교: VETO의 손실 귀속 22 USD, 이익 거래를 VETO한 놓친 수익 18 USD. 실제 투자 성과가 아니다. ALLOW는 완료 이후 호가로 진입하고 갭을 반영한 합성 순손익 -29 USD를 계산했다.
- 실제 저장 collect 로그: 후보 0, 판단 0, 주문/체결 0. 실제 투자 의사결정 개선은 아직 측정하지 못했다.
- 실제 모델 검증용 서버는 작업 후 종료했다. 기본 설정은 disabled로 유지했다.

전체 근거: [이번 결과 폴더](../results/peco_llm_20261103/report.md). 하위 실행마다 manifest, 후보 JSONL, 판단 JSONL, evidence_audit, shadow_comparison, 블라인드 human_review, validation_summary를 생성했다.
