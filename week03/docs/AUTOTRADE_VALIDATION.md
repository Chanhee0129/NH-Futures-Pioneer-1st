# EIST B3 자동매매 사전 검증 — 2026-11-02

**전체 판정: PARTIAL. 실제 데이터 신호·차단 검증은 PASS, B3의 인증된 모의주문 연속 실행은 NOT VERIFIED/BLOCKED.**

Polymarket CLOB의 공개 호가 요청이 HTTP 451을 반환하므로 유효한 확률 충격을 산출할 수 없다.
현재는 고정된 선거 거래 구간인 **11/4 09:00~14:00 KST** 전이다.
이 구간이나 충격 기준을 변경하여 거래를 강제하지 않았다. 모의계좌 주문 권한을 끈 별도
`shadow-validate` 명령으로 실제 시세에 대한 B3 판단을 실행했다. 이 검증의 추가 주문은 0건이다.

## 실제 수행한 검증

|구분|범위|결과|
|---|---|---|
|분봉 시각 관측|11/2 09:58:44~10:01:10 KST, MES/MNQ 각 30회|각각 분 경계 전환 3회, 진행봉 변동·완료봉 안정화 관측|
|실제 B3 무주문 실행|11/2 10:10:31~10:12:36 KST|24회 판단, 유효 진입 0회|
|수신 데이터|MES 봉 132·호가 24, MNQ 봉 132·호가 24|312개 관측 수용, 진행/확정 대기 봉 행 51개 제외|
|실제 NH 계정|주기적 잔고·미체결·예수금·주문가능수량·세션 조회|종료 시 보유 0·미체결 0|
|브로커 주문|주문 권한 비활성화|모의 0건·실계좌 0건|
|합성 양방향 시나리오|정상 B3 신호→다음 호가→로컬 진입·청산|신호 2개, 완료 로컬 거래 2건, 최종 FLAT|
|전체 오프라인 테스트|기존 115개 + 신규 17개|132 PASS / 0 FAIL / 0 SKIP|

실제 시세 구간의 ATR14는 약 1.8571~1.8929pt였다. MNQ 3분 수익률도 계산됐으나 MES 돌파는 없었다.
확률 충격은 누락 상태(N/A)로 기록했으며 0 또는 합성값으로 대체하지 않았다.

실제 24회 판단에서 각각 기록된 주요 차단 사유:

- `outside_event_window`: 고정된 선거 거래 구간 밖.
- `probability_missing`: 유효한 Polymarket 확률 데이터 없음.
- `public_http_451:clob.polymarket.com/book`: CLOB 읽기 차단.
- `no_breakout`: MES 10개 완료봉 범위 돌파 없음.

검증 완료 후 남아 있는 자동 실행 프로세스는 없다. 선거일 자동 시작 작업도 등록하지 않았다.

## 시점 무결성과 실제 API 응답의 제약

분봉 시각은 **이번 NH DEMO 피드 관측에서 KST 봉 시작 시각으로 확인**했다.
공식 요청 문서에는 봉 시작/종료 의미가 명시되지 않아, 관측 범위 밖의 모든 거래소/상품에 일반화하지 않는다.
진행봉이 같은 라벨에서 변하고, 세 분 경계를 지난 봉들이 더 이상 변하지 않는 증빙을 저장했다.

MES에서 라벨이 로컬 수신 시각보다 약 0.503초 앞선 응답 1건이 있었다.
기존 설정의 2초 clock skew 허용값을 적용했으며, **봉 끝+2초 이후 수신한 봉만** 완료봉으로 전달한다.
보정 임계값을 사후 최적화하지 않았다. calibration evidence를 생성한 시각 이전의 관측에는
그 증빙을 적용할 수 없다. 실제 shadow 관측은 증빙 생성 이후에 시작했다.

분봉 응답의 `sym`은 공백이었다. 종목 정체성은 검증된 단일 종목 요청에 귀속시키며,
응답 종목 코드가 확인됐다고 표시하지 않는다. 명시적으로 다른 코드가 오면 차단한다.
`req_qty=25` 요청에도 서버가 더 많은 봉을 반환했으므로 실제 `nrec`와 배열 길이를 대조한다.

완료봉의 반복 조회는 원본 수집 기록으로 보존하면서 정규화 스트림에서는 중복 제거한다.
이미 받은 완료봉이 바뀌면 `closed_bar_revision`으로 차단한다. 수집 중 일부 요청이 실패해도
반환되지 않은 봉을 수신 완료로 처리하지 않는다.
MNQ와 MES를 모두 관측한 뒤 판단하며 수신 시각 차이·최신성 검사는 기존 전략 함수를 사용한다.

## 진단 문구 보정

초기 live 로그에서는 MES 돌파 방향이 0일 때에도 `mnq_direction_mismatch`가 함께 기록됐다.
이는 MES에 진입 방향이 없는 경우라 실제 방향 불일치의 증거로 해석하면 안 된다.
이를 보정해 `mnq_direction_evaluated=false`로 표시하고, 당시 수신된 데이터만 as-of 순서로
재검사한 결과를 `validated_signals.csv`에 별도로 저장했다. 최초 live 로그는 그대로 보존했다.
보정 전후 유효 신호는 모두 0개이며 주문 판단은 바뀌지 않았다.

## 실제와 합성 결과의 구분

`live/`는 실제 NH DEMO 피드·계정 조회로 수행한 무주문 실행이다.
현재 계정의 일일 손실 검사에는 앞선 연결 검증의 순손실 -10.25 USD도 보수적으로 반영했다.
이를 선거 전략 성과에 포함하지 않는다.

`synthetic_*`는 별도 합성 fixture로 실행한 B3 자동 판단과 로컬 주문·체결 원장이다.
매수 1회·매도 방향 진입 1회가 각각 청산됐고, 추가 슬리피지·수수료 0 가정에서 -62.50 USD다.
NH 주문 어댑터를 호출하지 않았으며 실제 모의계좌 체결이나 실증 성과가 아니다.
실제 MES 1계약 모의 왕복 검증은 이전의 [DEMO_VALIDATION.md](DEMO_VALIDATION.md)에 분리돼 있다.

## 재현 명령

```powershell
python -m pytest week03/tests -q
python -m week03.src.main shadow-validate --semantics week03/results/election_shadow_20261102/bar_semantics.json --seconds 120 --interval 5 --output week03/runtime/shadow_next
```

두 번째 명령은 실제 모의 시세·계정 조회 및 공개 Polymarket 읽기 요청을 수행한다.
출력 폴더는 새 경로여야 한다. `--enable-demo-orders`와의 조합은 거부한다.
시계·세션·API 의미가 달라지면 최신 증빙으로 다시 관측해야 한다.

## 산출물 및 남은 조건

- [통합 판정](../results/election_shadow_20261102/validation_summary.json)
- [분봉 관측 증빙](../results/election_shadow_20261102/bar_semantics.json)
- [실제 실행 manifest](../results/election_shadow_20261102/live/run_manifest.json)
- [실제 B3 판단](../results/election_shadow_20261102/live/signals.csv)
- [진단 보정 후 재검사](../results/election_shadow_20261102/validated_signals.csv)
- [합성 자동 판단 결과](../results/election_shadow_20261102/synthetic_automation_manifest.json)
- [테스트 결과](../results/election_shadow_20261102/tests_report.json)

전체 자동매매에는 정상 CLOB 호가 수신, 시장·토큰 고정, 5분 이상 이용 가능한 확률 이력,
완전한 실험 사전 고정, B3 신호와 지속적인 모의 주문·위험 청산 루프의 통합 검증이 남아 있다.
이번 shadow 경로는 계정 주문 함수와 연결하지 않았다. 현재 `--mode BROKER_DEMO`는 계속 차단된다.
데이터가 없는 상태에서 B0~B2로 자동 강등하지 않으며, 검증되지 않은 알파를 주장하지 않는다.
