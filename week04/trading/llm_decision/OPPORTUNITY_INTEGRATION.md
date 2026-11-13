# 삼성전자 기업 자료와 Opportunity Engine 연결

기본 시세·정량 후보는 `Opportunity Engine/run.py`, LLM 선택형 연결은 `live --llm-shadow`를 사용한다.
현재 연결 안내는 [LLM 연결 README](<../Opportunity Engine/llm_bridge/README.md>)에 있다.
이 파일은 친구가 준비할 기업 증거의 형식과 수집 명령을 설명한다.

## 기업과 시점

삼성전자 증거 스냅샷은 `asset_id: "SAMSUNG_ELECTRONICS"`여야 하며, 기업 문서와 사건에도 같은 식별자를 둔다.
`EvidenceSnapshot`의 주요 항목:

- `asset_id`: 대상 기업.
- `asof`: 자료 수집 상태를 실제로 확인한 시각.
- `knowledge_cutoff`: 기존 가격 관계의 기준이 되는, 명시적으로 선택한 사건 전 시각.
- `evidence`: 문서 원문·출처·공개 시각·실제 최초 수집 시각·내용 해시·검증 상태.
- `events`: 예정/공개됐으나 미확보/검증 완료 등의 사건 상태.
- `coverage`, `missing_sources`: 설정한 필수 자료의 수집 상태.

후보 발생 이후의 자료를 과거 후보에 소급하지 않는다. 자료가 없다는 이유로 `coverage=COMPLETE`를 임의로 쓰지 않는다.
수집 실패와 성공적으로 확인한 빈 결과는 다르다. 검증된 문서가 없으면 신규 기업 사실을 만들어내지 않는다.

## 자료 목록 작성

수집 대상은 검증한 HTTPS 문서 목록(JSON 배열)로 준비한다. 각 항목에는 다음 키가 필요하다.

| 키 | 의미 |
| --- | --- |
| `asset_id` | `SAMSUNG_ELECTRONICS` |
| `event_id` | 사건 식별자 |
| `source` | 공시·공식 IR·언론 등 출처 이름 |
| `document_type` | `EARNINGS`, `DISCLOSURE`, `NEWS`, `BACKGROUND` 등 |
| `source_reference` | 실제 확인한 문서 HTTPS 주소 |
| `published_at` | 확인한 공개 시각, 시간대 포함 |
| `expected_at` | 해당 사건의 예정/기준 시각, 시간대 포함 |
| `required` | 이번 검토에 필수 자료인지 |
| `verified` | 실제 원문 검증 여부 |
| `verification_reference` | 검증 근거. `verified=true`이면 필수 |
| `relevant_facts` | 원문에 정확히 존재하는 발췌 문장 목록; 없으면 빈 배열 |

자료 주소와 시각, 검증 여부를 추측해 넣지 않는다. RSS 제목만 수집한 자료는 `verified=false`로 남긴다.

## 수집 명령

아래 경로·기준시각은 실제 준비한 값으로 대체한다. 이 명령은 공개 자료를 조회하며 주문은 하지 않는다.

```powershell
python -X utf8 -m week04.trading.llm_decision collect `
  --asset SAMSUNG_ELECTRONICS `
  --manifest "<검증한 삼성전자 자료 목록.json>" `
  --knowledge-cutoff "<사건 전 기준시각, 예: YYYY-MM-DDTHH:MM:SS+09:00>" `
  --snapshot-output "week04/trading/Opportunity Engine/results/samsung_evidence.json" `
  --root "week04/trading/Opportunity Engine/results/samsung_evidence_store"
```

스냅샷 파일은 원자적으로 교체한다. 기존 문서의 최초 수집 시각을 현재 시각으로 바꾸지 않는다.
한 번 만든 파일은 계속 최신 자료가 아니다. 실제 수집기를 주기적으로 실행해 수집 상태를 갱신해야 한다.
현재 실시간 연결은 이 파일을 읽으며, 뉴스 수집 스케줄러를 자동 실행하지 않는다.

RSS 수집 함수는 `poll_rss(builder, ..., candidate=candidate)` 또는
`poll_rss(builder, ..., asset_id="SAMSUNG_ELECTRONICS")`로 사용한다.
삼성전자·Samsung Electronics만 대상으로 하고 삼성생명 등 다른 계열사는 이름만으로 포함하지 않는다.
`snapshot_after_polls()`는 수집 결과의 기업 식별자를 스냅샷으로 이어준다.

## LLM과 엔진의 경계

- 사건 분석은 회사 자료와 보유시간만 받고 매매 방향을 받지 않는다.
- 두 번째 검토는 후보·시장 맥락·사건 메모를 함께 받는다.
- `FOLLOW_QUANT / VETO / PENDING`을 기존 엔진의 `ENTER / REJECT / WAIT`로 변환한다.
- 후보 번호·유효시간·자료 시점·인용 원문·최신 호가·비용을 다시 확인한다.
- 실제 회사는 `legs[0]`과 `asset_context`다. `naver`라는 이전 필드 이름으로 기업을 추정하지 않는다.
- 검토 결과는 주문·체결·청산 명령이 아니며 실제 모델을 사용한 삼성전자 장중 검토는 별도 검증 대상이다.

기본 환경 파일은 `week04/.env`다. 과거 문서의 `week02/.env` 예시는 현재 기본 설정에 적용하지 않는다.
과거 `discover`·`shadow-probe` 명령은 별도 NH 백엔드 경로이므로 현재 선별 통합에서는 비활성화했다.
시세 확인은 `Opportunity Engine/run.py`의 명령을 사용한다.
