# TRACK1_FAILURE_ANALYSIS — 기존 연구의 실패와 이번 설계의 대응

원 보고서(동결, 수정하지 않음): `futures_alpha_graph/reports/FINAL_REPORT.md`, `reports/track1_lowcost/FINAL_RECOMMENDATION.md`,
`reports/china_replication/CHINA_REPLICATION_VERDICT.md`, `reports/cost_aware_factors/`, `reports/CROSS_TRACK_COMPARISON.md`.

## 1. 기존 결과 (원문 수치)

| 연구 | 결론 | 실패 원인 (원 보고서 기준) |
|---|---|---|
| Futures Alpha Graph Track A/B/C (11-29) | NO_TRACK_VALIDATED | 수백 개 상품·팩터, KR B0 +568%는 국내 급락기 주식매도·채권매수 베팅이지 팩터 능력이 아님 |
| Track 1 Paper-40 (KRX, 11-29~30) | E2(NH 다음 시가) gross Sharpe 3.4, 손익분기 8.7bp/편도 < 1틱 비용 약 11bp → net −1.1 | 신호가 비용이 큰 개별주식선물에 집중, 프리미엄은 하루 내 평균회귀 |
| Track 1 저비용 Universe lowcost-1.0 | NO-GO: U0 gross 3.15 → C3 −1.36. 저비용 상품군(지수·금리·통화, 1.5–2.1bp/편도)은 비용 전 신호 없음(U1 −0.09, U6 0.18) | **비용과 신호가 같은 상품군에 몰려 있음** |
| 중국 논문 재현 cn-replication-1.0 | REPLICATION NOT SUPPORTED (T1 0.27 vs 논문 3.02) | 논문이 사실상 동일일 T0 타이밍으로 보임 |
| Cost-aware 팩터 caf-1.0 | RESEARCH ONLY, 회전율 −72%이나 유효 신호 없음 | 수백 개 공식 탐색, 다중검정 |

## 2. 문제 → 이번 해결방안 → 실제 확인 결과

| 기존 문제 | 이번 해결방안 | 이번 연구에서 확인한 것 |
|---|---|---|
| 수백 개 상품 분석 | 국내 금융선물 4종 고정 | 4종(미니코스피200·KTB3·KTB10·USD), 코스피200은 대체 후보만 |
| 높은 개별주식선물 비용 | 개별주식선물 제외 | C3 편도 비용 1.5–1.9bp (Track 1 비용표 재사용) |
| 경제적 근거가 약한 팩터 | 선행연구 기반 H1–H3 | gap 반응은 가설 부호와 일치·유의 (`EVENT_STUDY_RESULTS.csv`) |
| 수백 개 수식 생성 | LLM은 이벤트 구조화만, 수식 생성 없음 | 허용 스키마·enum, 근거 ID 검증 |
| 잘못된 수식·변수 | 고정 스키마·허용 연산자 | Query Spec도 enum 제한, 생성 코드 실행 없음 |
| 과도한 전략 탐색 | 3개 가설 + 공통 매매정책 + B0–B4 | 사전등록 5개 arm, 결과 후 추가 전략 없음 |
| 미래 정보 유출 | Point-in-time, 08:30 KST 컷오프 | US 종가 PIT 위반 0건. **자체 발견: gap_ret 룩어헤드 → 결과 전 수정 A1** |
| 일일 회전율 과다 | 예측 > 왕복비용일 때만 거래 | 비용 허들, 관망 비율 보고 |
| 실제 주문 불가능 | 정수 계약·증거금 | 자본 1억/10억/100억 정수 계약 비교, NH 주문가능수량 읽기 확인 |
| 수익성에만 의존 | 데이터 상품·플랫폼 자체 검증 | API·Query Lab·웹·테스트 |

## 3. 이번에도 남는 공통 원인

Track 1의 핵심 실패는 "비용 전 신호 < 비용"이었다. 이번 연구의 전체 기간 정량 결과도 같은 구조를 보인다(B0 C0 Sharpe 양수, 손익분기 약 1.1bp/편도 < C3 비용). 상품을 줄이고 경제적 근거를 강화해도 **정규장 시가→종가 구간에서 남는 예측력이 1틱 비용보다 작다**는 점이 반복되었다. 숫자는 FINAL_REPORT §4에 있다.

## 4. 재사용과 미변경 확인

- KRX 패널(`kr_panel.parquet`), 연속 해외선물, Track 1 비용 모델(C0–C4), NH 읽기 전용 클라이언트, 그래프 UI(Cytoscape)와 스타일을 재사용했다.
- 기존 동결 결과(`runs/forward_protocol_20261130`, `configs/frozen_design.json`, track1/lowcost/china/caf 결과)는 읽기만 했다. `git diff origin/research/cost-aware-korean-factors -- futures_alpha_graph` 결과가 비어 있음을 최종 커밋 전에 확인한다(REPRODUCTION_COMMANDS.md).
