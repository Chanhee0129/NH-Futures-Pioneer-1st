# V2_COMMANDS — Event-to-Alpha v2 실행 명령

브랜치 `research/event-to-alpha-v2` (v1 `research/event-to-alpha-daily`는 그대로 보존). 프로토콜 `configs/RESEARCH_PROTOCOL_V2.json` (e2a-protocol-2.0, 결과 전 동결, `PROTOCOL_FREEZE_V2.json`).

## 1. 데이터 수집 (읽기 전용 경로)

```bash
event_to_alpha/run.sh -m event_to_alpha.data.nh_minute probe          # 10년 국채부터 1주·1개월·3개월·1년 전 + 4종, 결과 outputs/NH_MINUTE_RANGE_PROBE.csv
event_to_alpha/run.sh -m event_to_alpha.data.quote_collector --minutes 20 --every 15   # 호가 수집기, data_local/quotes/<날짜>.jsonl
```

분봉 수집은 현재 상장 월물 기준이다(만기 월물은 빈 응답). 조회 함수 `event_to_alpha.data.nh_minute.fetch(c, sym, YYYYMMDD)`.

## 2. NH DEMO 연결 점검 왕복 (주문 경로, 분리됨)

```bash
event_to_alpha/run.sh -m pytest event_to_alpha/tests/test_demo_roundtrip.py -q          # 오프라인 재생 12개
event_to_alpha/run.sh -m event_to_alpha.nh.demo_roundtrip preflight                      # 읽기 전용 사전 점검
E2A_DEMO_ROUNDTRIP_DATE=YYYYMMDD event_to_alpha/run.sh -m event_to_alpha.nh.demo_roundtrip run --run-id <RUN_ID>
event_to_alpha/run.sh -m event_to_alpha.nh.demo_roundtrip status --run-id <RUN_ID>
```

- 같은 `--run-id`로 다시 실행하면 저장된 상태에서 재개하며 신규 진입을 다시 보내지 않는다. 종료 상태(SUCCESS 등)면 아무 것도 하지 않는다.
- 같은 날 다른 run-id의 진입은 차단된다(일일 반복 주문 방지). 스케줄은 설치하지 않았다.
- 2026-12-01 실행: `RT-20261201-01` = SUCCESS (outputs/v2/DEMO_ROUNDTRIP_RT-20261201-01.json). 다음 왕복은 사용자의 새 승인이 필요하다.

## 3. v2 실험

```bash
event_to_alpha/run.sh -m event_to_alpha.data.gdelt_gkg day <YYYY-MM-DD>   # 분봉 구간 뉴스(GKG)
event_to_alpha/run.sh -m event_to_alpha.research.v2 events                 # 분봉 구간 LLM 이벤트 레코드 (동결 프롬프트 event-intel-1.0)
event_to_alpha/run.sh -m event_to_alpha.research.v2 run                    # 일봉 지연 진입 + 분봉 실험, A/B/C x 완화/엄격 → outputs/v2/
event_to_alpha/run.sh -m pytest event_to_alpha/tests -q
```
