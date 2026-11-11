## 사례 묶음

| 사례 | 방향 | 구간(KST) | 봉 수 | 최대 |Z| | 차단 사유 | 종료 이유 |
| --- | --- | --- | ---: | ---: | --- | --- |
| C1 | LONG_SPREAD | 13:04:19–13:05:25 | 2 | 2.80 | cost_exceeds_opportunity, executable_signal_not_valid | rearm_z_reached |
| C2 | LONG_SPREAD | 13:11:11–13:20:05 | 7 | 3.01 | cost_exceeds_opportunity, executable_signal_not_valid | rearm_z_reached |

## 사건별 Quant-only 대 Quant + Claude(그림자)

| 사례 | 시각(KST) | 합성 | Z(모델) | Z(실행 호가) | 퀀트 게이트 | 목표 도달 시 총이익(원) | 왕복 비용(원) | Claude 반대 근거 | 정책 | 네이티브 | Stage A(s) | Stage B(s) | 토큰(입력/출력) | 비용(USD) | TTL 내 | 최종 |
| --- | --- | --- | ---: | ---: | --- | ---: | ---: | --- | --- | --- | ---: | ---: | --- | ---: | --- | --- |
| C2 | 13:13:06 | 예 (S1_structural_new) | -3.01 | -2.18 | cost_exceeds_opportunity | 84,404 | 267,119 | WEAK | FOLLOW_QUANT | ENTER | 13.3 | 9.5 | 46028/2151 | 0.1136 | 예 | 주문 0건 |
| C2 | 13:13:06 | 예 (S2_structural_already_known) | -3.01 | -2.18 | cost_exceeds_opportunity | 84,404 | 267,119 | WEAK | FOLLOW_QUANT | ENTER | 8.7 | 7.6 | 45887/1886 | 0.1106 | 예 | 주문 0건 |
| C2 | 13:13:06 | 예 (S3_required_event_missing) | -3.01 | -2.18 | cost_exceeds_opportunity | 84,404 | 267,119 | NONE | PENDING | WAIT | - | - | 0/0 | 0.0000 | 예 | 주문 0건 |
| C2 | 13:13:06 | 예 (S4_evidence_monitor_stale) | -3.01 | -2.18 | cost_exceeds_opportunity | 84,404 | 267,119 | NOT_REVIEWED | SYSTEM_UNAVAILABLE | - | - | - | 0/0 | 0.0000 | 예 | 주문 0건 |

모든 행의 최종 주문 수는 0이다. 실제 사건은 퀀트 게이트에서 차단되어 라이브 경로에서는 Claude가 호출되지 않았고, 그림자 판단은 주문 경로에 전달되지 않는다.
