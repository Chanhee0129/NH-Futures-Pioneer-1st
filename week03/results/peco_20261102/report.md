# PECO 2026-11-02 실행 기록

판정: Research PASS / Data PARTIAL / 실제 Execution BLOCKED.

- 공식 Gamma 상원·하원 질문/토큰 확인.
- 18:42 KST 공식 CLOB /book은 양쪽 HTTP 451.
- NH MCLZ26 bid 99.59 / ask 99.61, provider 18:42:41 KST, receive 18:42:42.103417 KST.
- 현재 마스터·모의 읽기·만기 확인. 분봉 시각 게이트 미검증.
- 실제 정치 확률 0개, S1 후보·주문·MCL 체결 0건. 실제 거래손익 0, 거래비용 미검증.
- Pre 기준시각 11/2 18:00은 유효 확률 없이 경과. 소급하지 않으므로 11/3 NO_VALID_SIGNAL.
- 11/3~5 실제 선거 결과는 아직 없다. 장기 PECO 수집·예약은 시작하지 않았다.

각 CSV는 REAL_VERIFIED 개별 관측 또는 실제 주문 0건을 기록한다.
합성 결과는 submission_validation/synthetic_replay에만 별도로 저장하며 실제 성과와 합산하지 않는다.
최초 sandbox 통신 실패는 initial_sandbox_attempt, 허용된 공식 읽기 검사는 api_readonly에 보존했다.
이전 validation/final_validation은 당시 실행 이력이며 최신 전체 검증은 submission_validation이다.

합성 S0/S1/S2: 순손익 0 / -42 / -41 USD, S1/S2 각 6가상거래, Mock ALLOW 9후보.
이 수치는 시스템 연결 검증이며 정치적 예측력·LLM 효용의 실증 결과가 아니다.
수수료 편도 1 USD, 슬리피지 편도 1틱 가정. 슬리피지는 체결가격에 이미 포함된다.

전체 설명과 날짜별 명령은 ../../README.md 및 ../../PECO_RUNBOOK.md를 따른다.
