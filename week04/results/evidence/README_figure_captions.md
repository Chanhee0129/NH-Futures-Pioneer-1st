# README 그림 캡션 초안

모든 패널은 실제 기록(실행 원장·웹소켓 기록·읽기 전용 계좌 응답·실제 대시보드 캡처)만으로 만들었다. 차트는 기록된 1분봉으로 그렸으며 증권사 화면이 아니다.

- `week04/screenshots/curated/figure_01_instrument_overview.png` — 그림 1. 삼성전자 주식선물 12월물과 미니코스피200 선물 12월물의 당일 1분봉(기록 자료)과 상품 사양. 왕복 거래비용은 레그 A 명목 대비 50.25 bp다.
- `week04/screenshots/curated/figure_02_pre_entry_signal.png` — 그림 2. 운영자 승인 DEMO 검증 거래 직전의 스프레드 Z와 호가. 진입 직전 Z는 +0.02로 전략 진입 조건을 충족하지 않았으며, 이 거래는 주문 경로 확인용이다.
- `week04/screenshots/curated/figure_03_order_and_fill.png` — 그림 3. 검증 거래의 두 레그 시장가 진입 주문과 체결. 체결가와 거래소 체결시각은 계좌 주문내역 응답이고 주문 요청·접수 시각은 실행 원장 기록이다.
- `week04/screenshots/curated/figure_04_position_and_exit.png` — 그림 4. 검증 거래의 보유 구간과 두 레그 청산. 순손익 -82,258원은 주문 경로를 확인한 비용이며 전략 성과에 넣지 않는다.
- `week04/screenshots/curated/figure_05_account_reconciliation.png` — 그림 5. 당일 계좌 시작·종료 상태와 거래별 손익 대사. 종료 시점 보유 0·미체결 0이며 계좌 현금 변화와 원장 계산 손익의 차이는 +1.11원이다.
- `week04/screenshots/curated/figure_06_shadow_signal_no_trade.png` — 그림 6. SHADOW 운영 중 스프레드 Z와 진입 구간에 든 24개 봉. 왕복 비용 50.25 bp를 빼면 남는 봉이 0개여서 전략 주문은 0건이다.
