# Historical recovery — frozen 48 events

이 디렉터리는 `feat/week05-macro-event-trading`의 과거 CPI 24건·소매판매 24건을 복원하는 별도 worktree의 산출물이다. 실시간 수집·인증·주문 모듈을 호출하지 않는다. 현재 검증 결과는 [recovery_report.md](recovery_report.md), 다른 세션에서 읽을 요약은 [read_only_handoff.json](read_only_handoff.json)에 있다.

결측을 채우기 위한 가격·거래량 생성, 사후 다운로드 시각의 과거 이동, 최신 수정 시계열의 최초 발표값 대체를 하지 않는다. 제외된 이벤트의 손익은 빈 칸(NULL)이며 0달러 수익이 아니다.

## 실행

모든 명령의 작업 디렉터리는 이 worktree의 저장소 루트다. 기존 Week05 의존성을 사용한다. 공용 Python 환경·실시간 세션의 설정을 변경하거나 패키지를 업그레이드하지 않는다.

다음은 로컬 원본을 이용한 **오프라인** 재현 순서다. `bootstrap`은 최초 입력을 고정한 1회 작업이므로 정상 재현 시 다시 실행할 필요가 없다.

```powershell
python -X utf8 -m week05.historical_recovery.recover_ons_vintages --limit 24
python -X utf8 -m week05.historical_recovery.recover_cpi_vintages --limit 24
python -X utf8 -m week05.historical_recovery.recover_ons
python -X utf8 -m week05.historical_recovery.recover_consensus
python -X utf8 -m week05.historical_recovery.recover_market_data --offline
python -X utf8 -m week05.historical_recovery.integrate
python -X utf8 -m week05.historical_recovery.run_backtest
python -X utf8 -m week05.historical_recovery.audit_workspace
python -X utf8 -m week05.historical_recovery.build_report
python -X utf8 -m week05.historical_recovery.verify_outputs
```

Git에 비공개 원시 자료를 넣지 않으므로 새 clone에서는 모든 수집 단계의 원본 재현이 가능하다고 보장하지 않는다. 공개 CSV의 통합·등급·백테스트 제외 판정은 비공개 원본 없이 재현할 수 있다. `recover_market_data`는 원본 저장소의 고정된 private 데이터셋을 읽으므로 해당 파일이 필요하다. 통합 단계는 48개 ID가 모두 조사되었는지 확인하고, 범위 밖 이벤트가 끼면 실패한다.

공개 자료를 다시 수집하는 명령은 옵션으로 분리했다. 아래 명령도 NH API를 사용하지 않는다. 네트워크 호출·빈티지 보관 방법은 각 스크립트의 `--help`를 먼저 확인한다. 이미 확보한 원문은 재다운로드하지 않는 것이 기본이다.

```powershell
python -X utf8 -m week05.historical_recovery.recover_ons --fetch-vintages
python -X utf8 -m week05.historical_recovery.recover_ons_vintages --fetch --limit 2
python -X utf8 -m week05.historical_recovery.recover_cpi_vintages --fetch --limit 2
python -X utf8 -m week05.historical_recovery.recover_consensus --collect
python -X utf8 -m week05.historical_recovery.recover_market_data --help
```

ONS 원본 엑셀 빈티지는 발표 시각, 버전 유효기간, 내부 표지/메타데이터, 해당 월 지표를 함께 확인한다. `date superseded`를 발표일로 오인하지 않는다. 대형 엑셀·기사·외부 시세 전문은 `_private/`에 보존한다. 기존 수집은 연결 수·응답 크기·속도·재시도를 제한했으며 HTTP 429 발생 시 중단하도록 했다.

실제 전체 수집은 두 파일 표본 검증 후 `--limit 24`로 확장했다. 소매판매는 단일 연결·최대 512 KiB/s·총 300 MiB 이내, CPI는 단일 연결·최대 256 KiB/s·총 100 MiB 이내로 제한했다. 서로 독립적인 두 연결의 합산 상한은 768 KiB/s이다. 실패 요청을 무한 재시도하거나 인증·토큰을 갱신하지 않는다.

## 산출물과 의미

| 파일 | 내용 |
|---|---|
| `events_48.csv` | 원래 ID 48개, 참조 월, UTC/KST 발표 시각 |
| `ons_first_release.csv` | 이벤트당 2지표, 실제값/최초값/이전 값/원본 해시와 빈티지 검증 상태 |
| `consensus_pit.csv` | 공급원·지표별 기대치, 게시/수집 시각, 합의치 정의·사전 게시 검증 상태 |
| `futures_contract_map.csv` | 분기 월물 규칙 후보와 실제 관측된 월물의 구별 |
| `market_data_coverage.csv` | 48×2상품의 90분/95분 창 검사 |
| `market_gap_audit.json` | 결측 분 목록, 무거래인지 누락인지 알 수 없는 구간 |
| `recovery_status.csv` | 이벤트별 A/B/C/D 등급과 누락 이유 |
| `verified_events.json` | 전체 검증 상태, 적격 이벤트 ID, 입력 해시 |
| `backtest_results.csv` | 이벤트·기준선·슬리피지별 결과 또는 명시적 제외 이유 |
| `baseline_comparison.csv` | 같은 적격 이벤트에서만 비교하는 B0/B1/B2 기준선 |
| `market_procurement_plan.json` | 추가 데이터의 정확한 조회 구간·스키마·비용 미확인 상태 |
| `verification_run.json` | 실제 테스트와 산출물 감사 실행 결과 |
| `workspace_audit.json` | worktree 격리와 기존 수정 파일 보존 감사 |

빈 필드는 NULL이다. `pre_release_verified=True`만으로 최종 Consensus나 A등급을 뜻하지 않는다. 조사기관/합의치 정의, 정확한 지표, 발표 이전 시각을 함께 통과해야 한다. 서로 다른 검증된 poll 값이 충돌하면 별도 공급원 정책 없이 평균 내거나 하나를 선택하지 않는다. 발표 직전 최종 스냅샷은 `final_snapshot_verified`로 따로 확인한다.

Actual의 `actual_value`는 해당 월의 공식 문서 값이다. `first_release_actual_value`는 추가 빈티지 근거가 있는 경우에만 채운다. `previous_value_at_release`와 직전 월 원문 값은 서로 다를 수 있다.

`run_backtest`는 기존 Continuation/Reversal·모멘텀 코드와 비용 모델을 재사용한다. C/D는 전략 호출 전에 제외한다. 수수료 편도 USD1, 스프레드 2틱, 편도 슬리피지 1/2/3틱은 가정이다. A등급 정식 체결 성과에는 과거 진입·청산 Bid/Ask를 재생하는 별도 검증이 필요하며, 기존 분봉 엔진만으로 이를 대체하지 않는다. 모의 주문도 실행하지 않는다.

## 공개 범위

공개 ONS HTML과 사실값·URL·해시·검증 메타데이터를 Git에 저장한다. NH 원시 응답, 계좌 정보, 비공개 인증자료, 외부 시장 표본, 기사 전문, 대형 빈티지 원본은 업로드하지 않는다. `_private/`는 `.gitignore`로 제외되어 있다. 원본의 연구·재배포 권한은 공급원별로 다르며, 공급원 문서를 보았다는 사실을 유료 데이터 접근 성공으로 표시하지 않는다.

실시간 작업 세션은 이 디렉터리의 파일을 읽기만 하면 된다. 본 복원 작업은 다른 worktree의 코드·설정·브랜치·실행 프로세스를 변경하지 않는다.
