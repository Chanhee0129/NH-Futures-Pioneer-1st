# B3 신호 → NH 모의주문 → 청산 연동 검증

2026-11-02. **현재 판정: PARTIAL. 실행 루프 구현, 실제 B3 모의체결은 NOT VERIFIED.**

## HTTP 451 원인

동일한 로컬 네트워크에서 공식 URL을 인증 없이 GET 요청했다.
Gamma `/markets?id=562793`는 200, CLOB `/book`와 `polymarket.com/api/geoblock`는
HTTP 451, `Server: cloudflare`, 본문 `error code: 1026`을 반환했다.

[Cloudflare 공식 오류 분류](https://developers.cloudflare.com/fundamentals/reference/error-responses/)는
1026을 `legal` 제한으로 구분하며 자동 재시도 대상으로 분류하지 않는다.
따라서 **Cloudflare 계층의 법적 접근 제한**까지 확인했다. 단순 인증 실패나 rate limit으로
해석하지 않는다. 특정 국가, 구체적 법률, Polymarket 자체 설정인지 여부는 **미확인**이다.
CF-Ray의 ICN 접미사는 처리 지점 정보이며 사용자 국가나 법적 사유를 확정하는 근거가 아니다.

[Polymarket 공식 geoblock 문서](https://docs.polymarket.com/api-reference/geoblock)의
확인 API도 451이므로 `blocked/country/region` 응답 자체를 확보하지 못했다.
접속 경로·프록시·국가·자격증명을 바꾸지 않았다. Gamma 가격이나 합성 확률로 CLOB를 대체하지 않는다.
공식 지원에 확인할 때 필요한 시각·URL·CF-Ray·오류 코드를 결과 파일에 남긴다. 지원 요청은 전송하지 않았다.

## 실행 연결

`b3-demo` 명령이 실제 NH DEMO 어댑터를 사용하는 지속 실행 경로다.
기본 REPLAY 및 기존 1회 왕복 연결 검증은 유지한다.

```text
NHReadFeed + Polymarket.book
  → 수신 시각 순 MarketStore
  → 공통 B3 decision / entry_guard / ATR
  → 후보 저장 → 다음 유효 MES 호가
  → 잔고·미체결·일일손익·주문가능수량 조회 → 전송 직전 재계산
  → intent 원자적 저장 → NHBrokerDemo.order(±1)
  → 주문번호/단일 계약 체결가격 + 실제 잔고 대조
  → 손절·익절·10분/구간 종료·데이터 장애·shutdown 청산
  → 청산 체결 + 보유 0 + 미체결 0 확인
```

`DemoExecutor`는 JSON 임시 파일을 fsync한 후 원자적으로 교체한다. intent를 전송 전에 기록한다.
같은 신호/봉의 재주문과 불명 주문 자동 재전송은 차단된다. 재시작 시 저장된 계정 지문을 대조하고
기존 주문·보유를 먼저 복구한다. 응답을 잃으면 신규 주문번호·종목·방향·수량·REST 매체·접수 시각이
유일하게 일치할 때만 기존 주문에 연결한다. 외부 포지션이나 모호한 주문은 임의로 청산하지 않는다.

서버 응답 성공은 체결이 아니다. 1계약의 누적 체결수량과 원장·포지션이 일치해야 OPEN이다.
체결 평균가가 0이면 확인된 단일 계약 체결가격을 사용한다. 가격/시각이 미검증이어도 확인된
자체 보유수량의 위험 청산은 시도하며, 손익을 임의로 계산하지 않는다.
분할체결은 MES 1계약 범위에서 0 또는 1만 가능하다. 분수/다계약 수량은 차단한다.

미체결 진입은 시간 초과·종료 시 취소 intent를 한 번만 보낸다. 취소 응답만으로 완료하지 않고
원주문의 체결 0·잔량 0·취소수량 1 및 계정 미체결/보유 0을 대조한다.
이 취소 응답 필드 경로는 해외 reference와 합성 응답으로 검증했으며 실제 취소는 미검증이다.
청산 거부/불명 상태는 EXIT_PENDING 및 safe_to_stop=false로 남고 자동 재전송하지 않는다.
서버 측 STOP/OCO는 미검증이며, 프로세스 강제 종료·네트워크 장애 중 보호를 보장하지 않는다.

## 활성화 조건과 증빙

실계좌 경로는 없다. 고정 `https://apidemo.futures.co.kr`와 `paper.overseas`만 사용한다.
`--enable-demo-orders`가 없으면 인증도 시작하지 않는다. REAL/SYNTHETIC 혼합 및 실제 NH 어댑터로의
합성 신호 전달을 차단한다. 양성 테스트는 네트워크 없는 Mock 어댑터만 사용한다.

실행 진입에는 MES 마스터·모의 잔고/미체결·주문가능수량·세션, 선행 분봉 시각 증빙,
고정된 CLOB 시장/토큰, FULL_EXPERIMENT 사전등록과 일치하는 code/config/selection hash,
5분의 수신 확률 이력 및 정상 B3 신호가 필요하다. B0~B2로 자동 강등하지 않는다.
선거 거래 구간(11/4 09:00~14:00 KST)과 파라미터는 변경하지 않았다.

## 재현

저장소 루트에서 실행한다. 출력 경로는 존재하지 않는 새 경로여야 한다.

```powershell
python -m pytest week03/tests -q
python -m week03.tests.replay_b3_integration --output week03/runtime/synthetic_b3_next
python -m week03.src.main polymarket-diagnose --output week03/runtime/polymarket_diagnostic_next.json
python -m week03.src.main b3-demo --enable-demo-orders --semantics week03/results/election_shadow_20261102/bar_semantics.json --seconds 120 --output week03/runtime/b3_validation_next
```

마지막 명령은 명시적 모의 주문 권한을 주지만 현재 CLOB/시장 잠금/사전등록 조건에서 신규 진입을 차단한다.
실제 시장이 적법하게 접근 가능해진 뒤 선택 고정, config 반영, 깨끗한 코드 커밋,
`freeze PATH` 정식 사전등록을 완료하고 `--freeze-file PATH`를 추가해야 한다.
`--seconds`는 확률 이력 warm-up 포함 운영 시간이며 처음부터 이력이 없다면 300초 이상이 필요하다.
새 출력 폴더를 사용해도 동일 `runtime/b3_demo/execution_state.json`을 재사용해 주문 중복을 막는다.
잠금 파일은 충돌 시 임의 삭제하지 않는다. 상태 파일을 삭제해 기존 보유를 잊게 하지 않는다.
운영 중 `runtime/b3_demo/STOP` 파일을 생성하거나 Ctrl+C로 종료 요청하면 신규 진입을 중단하고
확인된 자체 보유를 청산한다. 통신/청산 실패 시 종료 보고서는 미해결 위험을 표시한다.

## 검증 결과

실행 결과와 테스트 집계는 검증 실행 후 아래 증빙에 기록한다.
실제 NH 주문·체결과 합성 Mock 주문·체결의 구분은 각 manifest의 mode/data_kind/broker로 확인한다.
합성 손익을 실증 성과로 보고하지 않는다. 451이 지속되는 한 실제 B3 모의체결 완료를 주장하지 않는다.
