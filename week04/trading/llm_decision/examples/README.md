# 실행 입력 예시

`mock_candidate.json`의 가격, 계약코드, 승수, 비용, 장 시간은 전부 합성입니다.
특히 INDEX 승수 10,000은 테스트 산술용이며 실제 미니코스피200 승수가 아닙니다.
`SYNTHETIC_*` 코드는 MOCK 이외에서 차단됩니다. 실제 주문 입력으로 복사하지 마세요.

`python -m week04.trading.llm_decision mock`은 이 파일을 읽어 가상 2026-11-12 시계를 사용합니다.
후보 만료에는 실제 경과 시간을 적용합니다. 매 실행의 candidate_id만 새로 부여합니다.
실제 후보는 `schema` 명령으로 출력한 `QuantCandidate` 계약에 맞춰 팀원 엔진이 생성합니다.

자료 수집 manifest는 다음 키를 갖는 객체들의 JSON 배열입니다. 실제로 확인한 문서 URL,
공개 시각과 발췌만 입력합니다. 값이 없는 3분기 실적용 가짜 manifest는 제공하지 않습니다.

```text
event_id, expected_at (timezone 포함), required,
source, document_type (EARNINGS/DISCLOSURE/NEWS/CONSENSUS/BACKGROUND),
published_at (확인된 timezone 포함 시각), source_reference (실제 HTTPS URL),
relevant_facts (문서에 그대로 존재하는 발췌 문자열 배열),
verified (검증 완료 여부), verification_reference (검증 기록 위치)
```

`verified`는 수집 어댑터/검토자가 부여합니다. LLM이 올릴 수 없습니다.
수집 시각은 런타임이 직접 기록하며 과거로 지정하는 옵션이 없습니다.
