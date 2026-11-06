# PECO 모의거래 전 Gate Audit — 2026-11-03

기준 커밋 `93c46b11eee4b18c1c638e13ac9913b4013c9b0f`, 브랜치 `feat/week03-peco-llm-shadow`. 이번 작업의 실제·모의 주문과 취소는 0건이다. 원격 Push·PR은 하지 않는다.

## 독립 판정

| Gate | 결과 | 판정 범위 |
|---|---|---|
| RESEARCH_READY | PASS | ±2%p 정치 신호, 수집·차단 기록, 독립 Local Shadow, 오프라인 보고서·회귀 |
| DEMO_API_READY | PASS | 공식 필드 대조 및 현재 고정 DEMO 서버 인증·계약·세션·호가·주문가능수량·잔고 읽기 사전점검. 주문/취소/체결 완료 인증이 아님 |
| AUTO_DEMO_READY | BLOCKED | 현재 Gamma 원천 가격 신선도 미검증. 검증된 실시간 정치 데이터 경로가 없음 |

`DEMO_API_READY`는 실제 MCL 주문·취소·실체결 검증 PASS를 뜻하지 않는다. 읽기 연결과 문서의 일치까지 확인한 판정이다. 실거래 수익성은 검증하지 않았다.

## 최소 수정

1. `PoliticalSignal`이 수신한 신선도 검증 Boolean을 보존하고 후보 발생 당시 상태도 고정한다. 누락·false·문자열·숫자 값은 검증으로 인정하지 않는다. 재시작한 과거 상태에 필드가 없으면 신규 진입을 차단한다.
2. `Executor.entry_blockers` 및 `enter`에서 `POLITICAL_SOURCE_PRICE_FRESHNESS_UNVERIFIED`를 적용한다. `enter`는 차단 시 주문 intent·일일 진입 횟수 증가·신호 소비·브로커 진입 조회 전에 반환한다. 최종 주문 직전 기존 재검사에도 동일 게이트가 적용된다.
3. collect에도 후보별 `entry_assessment`를 기록한다. NH 인증 없이 후보 → 차단 → Shadow 연결이 가능하다. Gamma `received_at`이나 `updatedAt`을 원천 호가 시각으로 승격하지 않는다. 현재 fetch 함수는 검증값을 항상 false로 반환하며 이를 켜는 우회 CLI를 추가하지 않았다.
4. 기본값을 `--max-entries 2`, `--daily-loss-usd 50`으로 변경했다. 명시적 0 옵션은 기존 호환성을 위해 보존하므로 운영에서 입력하지 않는다. 위험 한도 로직 자체와 기존 청산 방식은 바꾸지 않았다.
5. 설정에 `execution_gate_policy=source_price_verified_v1`을 기록한다. Shadow 보고서는 과거 실행과 새 게이트 실행을 구분한다. 기존 미완료 실행의 설정이 달라지면 저장한 소유 포지션을 보존하고 복구 전용으로 진행한다. runtime을 삭제해 이를 우회하지 않는다.

±2%p, 기준확률·재무장·TTL·중복 신호 규칙은 그대로다. Qwen3-8B 모델·digest·프롬프트·로컬 클라이언트·캐시 정책은 바꾸지 않았다. Executor의 `_send`, `_match`, `refresh`, `_complete`, `exit`, `cancel_entry`, `manage` 메서드 AST를 기준 커밋과 대조해 동일함을 검증했다. 기본 손실 한도가 활성화되므로 기존 `daily_loss_limit` 청산 분기는 이제 기본 설정에서도 작동한다.

## NH 공식 명세와 실제 읽기

공식 출처:

- [NH SDK 요청 필드](https://github.com/NHFutures/Rest-Api-SDK/blob/main/docs/API.md)
- [NH 개발자센터 원문 안내](https://apidev.futures.co.kr/#/api/info/response-overview)
- [안내 화면에서 사용하는 전체 명세 JSON](https://apidev.futures.co.kr/dev-center-api/api/guide/excel-all/getExcel)
- [NH CME 상품 마스터](https://apidev.futures.co.kr/guide/master/cme_fut.mst.gz)
- [CME MCL 계약·거래시간 FAQ](https://www.cmegroup.com/education/articles-and-reports/micro-wti-crude-oil-futures-faq)

공개 화면의 명세 다운로드 경로를 확인한 뒤 원본 요청·응답 필드를 확보했다. 8개 endpoint에서 현재 사용하는 필드명이 모두 일치했다. 전체 원문의 SHA256은 `668664bb095a553cfdee1d6ed34c60a6bdb56b1a5d87c5a72a8acbedda7f2c50`이다.

| API | 확인한 내용 | 확인 수준 |
|---|---|---|
| `/overseas/order` | `qt_div_cd=1` 신규/`3` 취소, `trd_div_cd=1/2`, `glb_ord_tp_cd=1` 시장가, `ord_qty=1`, `ord_pric=0`, `stop_pric` 공백, 취소 원주문번호; `ord_no/err_cd` 응답 | 공식 명세 대조만, 전송 없음 |
| `/overseas/order-history` | `inq_div=0` 전체/`3` 미체결; 주문번호·수량·체결수량·잔량·접수/체결시각 | 현재 빈 목록 읽기 및 공식 필드 대조 |
| `/overseas/open-interest` | 종목·매수매도·보유수량·청산가능수량 | 현재 빈 목록 읽기 및 공식 필드 대조 |
| `/overseas/deposit` | USD·수수료·기타비용·실현손익·예탁자산 필드 | 실제 읽기, 계좌번호·금액 원문 저장 안 함 |
| `/overseas/bid-price` | `exch_cd=FCME`, `sym=MCLZ26`, bid/ask·잔량·접수시각·영업일 | 실제 읽기 |
| `/overseas/orderable-quantity` | 시장가 1계약의 매수/매도 신규 가능수량 | 양쪽 가능 응답 확인, 주문 아님 |
| `/overseas/market-operations` | CME/FG6/USD, MCL `08:00 ~ 07:00` | 실제 읽기 |
| `/overseas/product-expiry` | MCLZ26, 현금결제, 2026-11-19 만기/최종결제일 | 실제 읽기 |

**2026-11-03 17:19:26~17:19:30 KST** 읽기 확인:

- MCLZ26 / 2026-12 / 승수 100 / 틱 0.01 / 틱 가치 1 USD.
- 호가 시각 17:19:27 KST, 수신 17:19:28.044 KST, bid 98.00 / ask 98.01. 이 한 번의 관측은 지속적인 유동성을 보장하지 않는다.
- 조회 당시 주문내역 0, 미체결 0, 보유 0. 계좌 정보·인증 토큰은 저장하지 않았다.
- CME 공식 FAQ의 ET 18:00~익일17:00은 11월 DST 종료 후 KST 08:00~익일07:00과 일치한다. 보수적인 만기 진입 중단은 11월19일 00:00 KST다.
- 기존 프로그램의 평일 08:00~24:00 제한을 유지했다. NH 모의서비스 24:00 종료 정책의 최신 공지와 휴일 예외는 이번 공식 필드 조회만으로 확정하지 않았다. 실제 연결 시험 직전에 운영 공지를 다시 확인한다.

제한: `qt_rcv_tm`, `occurs1_exec_tm`의 공식 설명은 형식만 제시하고 시간대를 명시하지 않는다. 현재 호가는 KST 해석과 수신시각이 맞았지만 모든 시간대·야간 영업일에 일반화하지 않는다. `occurs1_ord_avg_pric`의 공식 명칭은 '주문평균가격'이며 체결 VWAP라고 단정할 수 없다. 단일 계약의 `occurs1_exec_pric` 대체 해석과 실제 MCL 체결 행은 여전히 실주문 검증 전이다. MES 과거 체결을 MCL 증빙으로 사용하지 않았다.

## 검증 결과

실행 명령:

```powershell
D:\python310\python.exe -m pytest week03/tests/test_peco_gate.py week03/test week03/tests/test_peco_llm_shadow.py -q --basetemp=week03/runtime/gate_audit/pytest_gate
D:\python310\python.exe -m pytest week02/tests week03/tests week03/test -q --basetemp=week03/runtime/gate_audit/pytest_release --junitxml=week03/results/peco_gate_20261103/release_tests.xml --tb=short
```

- 집중 검사: **169 PASS**, 추가 subtests 49 PASS.
- 전체: **763 PASS / 3 FAIL / 1 SKIP**, 추가 subtests 154 PASS, 42.84초.
- 3주차: **564 PASS / 0 FAIL / 0 SKIP**. 신규 Gate 테스트 29개 포함.
- 2주차: **199 PASS / 3 FAIL / 1 SKIP**. 파일 변경 없음.
- 응답 유실 후 재전송 금지·재시작 복구·중복 intent·보유 불일치·청산 실패 위험 유지·단일 파일 복사 실행·LLM 실패와 주문 독립성 통과.
- MCL 1계약은 정수이므로 정상적인 0.5계약 부분체결을 가정하지 않는다. 0체결/잔량1은 미완료, 분수수량은 오류로 처리함을 검증했다. 다계약 부분체결 지원이라고 주장하지 않는다.
- 실제 collect 루프에 합성 LONG/SHORT를 각각 주입: 후보 각1, 신선도 차단 각1, LLM 연결실패 ABSTAIN 각1, 주문·체결·NH 인증 각0. S2 손익은 `NOT_ESTIMABLE_NO_COMPLETED_S1_MATCH`다.
- 17:25 KST 실제 Gamma 조회는 정상/GAMMA_DISPLAY_ONLY였으나 원천 신선도 false다. 실제 로컬 11435 서버는 연결 불가였다. 테스트는 기존 LocalClient에 연결실패를 주입해 재현했고 모델을 기동하거나 추론하지 않았다.
- 최초 제한된 샌드박스 실행의 로컬 HTTP Mock 연결 실패는 허용된 로컬 테스트 실행에서 해소됐다. 전체 결과에 숨기거나 기존 PASS 수를 재사용하지 않았다.

## 기존 2주차 실패의 분리

세 실패는 `TokenLifetimeTests`의 짧은 토큰 갱신·만료 응답·청산까지의 유효기간 테스트다. 단독 실행에서도 동일하게 실패하며 week03 모듈을 import하지 않는다.

테스트 시계 14:08:53에 초기 토큰은 14:22:07까지, 남은 794초다. 그런데 `execute_demo`의 신호 준비 callback은 15:30 청산+180초, 즉 5,047초의 유효기간을 즉시 요구한다. 아직 유효한 토큰을 다시 요청해도 같은 초기 토큰이 반환되는 fixture이므로 `ensure_token`이 첫 `history_check` 전에 실패한다. 따라서 예상한 history 조회 1회가 실제 0회다.

해당 줄은 `e0cea584`(2026-10-27)부터 존재했다. 기준 `93c46b1`과 현재 week02 코드·테스트 내용은 개행을 제외하면 동일하다. 원인 분리용 **메모리 내 실험만** 해당 callback의 요구시간을 30초로 바꾸자 3개가 모두 통과했다. 주문 직전 긴 유효기간 검사는 그대로 두었다. 이것은 원인 진단이며 운영 수정이 아니다. 토큰 안전성을 완화하는 코드를 저장하거나 커밋하지 않았다. 별도 2주차 정책 검토가 필요하다.

## 안전한 연결 시험 절차

현재 허용되는 경로는 공개 데이터 수집, 읽기 전용 NH 사전점검, 오프라인 합성 검증, Shadow다. 아래 명령은 저장소 루트 `{REPOSITORY}`에서 실행한다. 결과 output은 새 경로를 사용한다.

```powershell
# 네트워크·NH 인증·주문 없이 collect 루프부터 보고서까지
D:\python310\python.exe week03/scripts/validate_peco_gate.py --output week03/runtime/gate_audit/new_long --side LONG

# 명세 + 고정 DEMO 서버 읽기만. 주문/취소는 전송 계층에서 금지.
D:\python310\python.exe week03/scripts/audit_nh_readonly.py --output week03/runtime/gate_audit/new_readonly --nh-readonly

# 공개 확률과 MCL 호가 수집; collect는 주문 없음
D:\python310\python.exe week03/run.py --mode collect --with-nh --end 23:30

# 주문 없이 11월4일 설정 확인
D:\python310\python.exe week03/run.py --mode demo --date 2026-11-04 --start 08:15 --end 23:30 --preview
```

Shadow는 [Local 운영 문서](PECO_LLM_SHADOW.md)의 별도 Worker로 실행한다. 현재 모델 서버나 미래 날짜 수집을 새로 예약하지 않았다.

추후 실제 모의주문 연결 시험은 이번 승인에 포함되지 않는다. 별도 승인 후 진행할 순서는 다음과 같다.

1. 공식 허용 경로의 원천 정치 호가 시각·시장/YES 토큰·신선도·스프레드를 검증한다. 현재 Gamma의 플래그를 수동으로 true로 바꾸거나 게이트를 우회하지 않는다.
2. 당일 NH 모의계좌·MCLZ26 만기·세션·호가·가능수량, 포지션과 미체결 0, writer 잠금, 2회/50 USD 설정을 다시 확인한다. 미완료 상태가 있으면 신규 시험보다 기존 위험 해소가 우선이다.
3. 수익 전략 실행과 API 왕복 검증을 별개로 기록한다. 연결 시험을 위해 임계값을 낮추거나 합성 확률로 NH 주문을 발생시키지 않는다.
4. 승인된 1계약 주문에서 intent→주문번호→실체결수량/가격/시각→잔고를 대조한다. 응답 유실은 재전송하지 않고 조회로만 복구한다. 취소 시험도 별도 승인·계획이 필요하다.
5. 청산 후 체결·잔고·미체결과 실제 수수료를 재대조한다. 청산 실패는 미해결 위험 상태로 유지하며 FLAT으로 보고하지 않는다.

현재는 1번이 충족되지 않아 **AUTO_DEMO_READY=BLOCKED**를 유지한다.

증빙은 [이번 결과 보고서](../results/peco_gate_20261103/report.md), 공식 필드 대조 JSON, 실제 읽기 기록, 테스트 XML/TXT, 합성 통합 결과에 보존했다. 과거 Local LLM 결과 파일은 변경하지 않았다.
