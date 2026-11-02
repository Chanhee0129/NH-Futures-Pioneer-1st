# 주식리딩방03

NH선물 REST API Pioneer 1기 프로젝트

**3주차 현재 전략: [PECO — 정치적 기대 기반 원유 거래](week03/README.md).**
상원 단계별 기준확률 대비 ±5%p의 S1 전략이며, LLM은 주문 권한 없는 S2 Shadow다.
Polymarket CLOB은 BLOCKED이며 실제 MCL 전략 체결·수익성은 미검증이다.
기존 EIST-OIL은 [Legacy 보고서](week03/LEGACY_EIST_README.md)와 코드로 보존했다.

- 팀원: 조찬희, 지현준
- 팀 노션: [프로젝트 기록](https://burly-jellyfish-fbd.notion.site/NH-REST-API-Pioneer-1-3eb5c117ceba8067bab2f01f1159c057)

## 프로젝트 파이프라인

**AI 기반 상대가치 자동매매 시스템**의 설계 구조입니다.

```mermaid
flowchart LR
    A["시장 데이터 수집<br/>NH선물 API · 시세·호가·상품 정보"]
    B["Opportunity Engine<br/>상대가치 정량 분석 · 거래 후보·매매 신호 생성"]
    C["LLM Decision Agent<br/>후보의 시장 환경·거래 타당성 검토 및 의사결정"]
    D["Rule-based Risk Engine<br/>증거금·포지션·손실 한도 검증"]
    E["Execution Engine<br/>모의 주문 · 체결 확인 · 포지션 추적"]
    F["거래 기록·성과 평가<br/>의사결정·거래 기록 · 손익·위험·거래비용 평가"]

    A --> B --> C --> D
    D -->|위험 기준 통과| E
    E --> F
```

위험 검증은 LLM과 독립적으로 작동하며, 기준을 위반한 주문은 차단합니다.

## 8주 일정

| 주차 | 마감일 (23:59 KST) | 주제 |
| --- | --- | --- |
| [1주차](week01/README.md) | 2026-10-23 | 팀 GitHub 준비 |
| 2주차 | 2026-10-30 | 국내상품 전략 구현 |
| 3주차 | 2026-11-06 | 해외상품·거래소 전략 구현 |
| 4주차 | 2026-11-13 | 복수상품·스프레드 전략 |
| 5주차 | 2026-11-20 | 데이터 기반 전략 |
| 6주차 | 2026-11-27 | 주문·위험관리 응용 |
| 7주차 | 2026-12-04 | 최종 프로젝트 1 |
| 8주차 | 2026-12-11 | 최종 프로젝트 2 |
