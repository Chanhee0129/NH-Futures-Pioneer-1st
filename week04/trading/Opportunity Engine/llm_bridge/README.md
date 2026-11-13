# 삼성전자 스프레드 LLM 연결

현재 경로는 삼성전자–미니코스피200 후보를 검토한다. 추후 SK하이닉스도 같은 기업 식별 구조를 사용할 수 있다.
기본 `live` 실행에서는 LLM을 호출하지 않는다. `--llm-shadow`를 명시했을 때만 선택형 검토를 연결한다.

## 기존 구조와 변경 범위

친구의 `feat/week04-final-design-v1@afe9169e5397341585e6361e93537052840006bc`에서 필요한 파일만 가져왔다.
사건 분석 → 시장 맥락과 후보 검토 → 결정론적 정책이라는 판단 구조를 유지했다.
수정한 부분은 기업 식별, 증거의 회사 구분, 환경 파일, 현재 엔진의 시세·틱 규칙과의 호환이다.
[변경 기록](IMPORT_NOTES.md)에 정확한 범위를 적었다. [원본 보고서](FINAL_V1.md)는 당시 NAVER 구현 이력이다.

1. 정량 엔진이 비용·호가·위험 조건을 통과한 후보를 만든다.
2. 사건 분석은 거래 방향을 숨긴 채 일시적 압력·기업 재평가·베타 관계 불안정을 검토한다.
3. 두 번째 검토가 실제 후보와 시장 맥락을 함께 보고 반대 근거를 평가한다.
4. 코드가 `FOLLOW_QUANT / VETO / PENDING`을 `ENTER / REJECT / WAIT`로 변환한다.
5. 현재 호가·비용·신호를 다시 검사해 검토된 후보를 기록한다.

`ENTER`도 주문 명령이 아니다. `execution_allowed=False`, `orders_sent=0`을 유지한다.
두 레그 주문·체결·청산 및 계좌 관리는 별도 구현이다. 현재 삼성전자 실시간 후보를 실제 모델이 검토하는 전체 경로는 미검증이다.

## 삼성전자 기업 식별

실제 회사명과 종목코드는 `candidate.legs[0].name`, `symbol`에서 가져온다.
`naver`, `reference_naver`, `naver_quantity`는 기존 자료와의 호환 슬롯이다.
LLM 입력의 `asset_context`에는 삼성전자 이름과 실제 선물 종목코드가 따로 들어간다.
사건 메모 캐시도 기업별로 분리한다.

외부 자료 파일 `EvidenceSnapshot`과 기업 문서·기업 사건에는 다음 기업 식별자가 필요하다.

| 기업 | `asset_id` |
| --- | --- |
| 삼성전자 | `SAMSUNG_ELECTRONICS` |
| SK하이닉스 | `SK_HYNIX` |
| NAVER | `NAVER` |

삼성전자 후보에 NAVER 또는 기업 미지정 자료를 넣으면 차단한다.
기존 NAVER 자료의 미지정 식별자만 NAVER 후보에 한해 호환한다.
발표 예정·자료 미확보·수집 장애를 실제 공개·검증 완료로 바꾸지 않는다.

## 실행 설정

저장소 루트에서 의존성을 설치한다.

```powershell
python -X utf8 -m pip install -r "week04/trading/Opportunity Engine/requirements.txt"
```

모델 설정은 `week04/.env`에서 읽는다. 다른 파일은 `--env-file`로 명시한다.
파일이 있으면 누락된 키를 다른 터미널 설정으로 채우지 않고, `week02/.env`를 자동으로 읽지 않는다.

- API 경로: `WEEK04_LLM_PROVIDER=openai`, `OPENAI_MODEL`, `OPENAI_API_KEY`.
- Codex 경로: `WEEK04_LLM_PROVIDER=codex_cli`, `CODEX_MODEL`, `CODEX_REASONING_EFFORT`; 필요하면 `CODEX_EXECUTABLE`.
- NH 인증 값은 LLM 제공자 설정에서 제외하고, Codex 자식 프로세스에 모든 `NH_*` 변수를 넘기지 않는다.

검증한 위험 설정·증거 파일·모델 설정을 준비한 뒤 아래처럼 실행한다.

```powershell
python -X utf8 "week04/trading/Opportunity Engine/run.py" live `
  --config "week04/trading/Opportunity Engine/config.local.json" `
  --env-file "week04/.env" --warmup --duration 300 `
  --llm-shadow `
  --llm-risk-config "week04/trading/Opportunity Engine/config.local.risk.json" `
  --llm-evidence "week04/trading/Opportunity Engine/results/samsung_evidence.json"
```

위험 파일은 `CashSpreadRiskPolicy` 형식이다. 검증된 당일 계약·세션·비용 출처와 최대 손실·최소 손익비가 필요하다.
수수료·위험 한도를 임의로 채워 통과시키지 않는다. 증거 수집 상태가 없거나 120초보다 오래되면 신규 검토 승인이 차단된다.
증거 파일 갱신은 자료 수집기가 해야 하며, 파일을 읽을 때 수집 시각을 새로 꾸미지 않는다.

## 자료 수집과 친구에게 전달할 입력

[자료 수집 안내](../../llm_decision/OPPORTUNITY_INTEGRATION.md)에 명시적 자료 목록과 스냅샷 생성 형식을 적었다.
후보와 함께 전달되는 내용은 모델 베타·추정 자료의 빈도/표본 수, 완료봉 Z, 실제 계약 비율의 Z,
5분·15분 변화, 남은 보유시간, 비용 추정, 두 레그, 검증된 기업 자료다.
일봉 베타와 장중 스프레드 통계를 구분하며, 검증하지 않은 반감기·수렴 확률은 추정하지 않는다.

30초 후보 유효시간과 현재 호가 검사, 한 작업자·한 대기열을 유지한다. 모델 대기 중에도 시세를 받는다.
원본의 실제 모델 합성 시험은 두 단계에 약 27.6초가 걸렸으므로, 삼성전자 실시간 지연은 별도 확인해야 한다.

## 오프라인 확인

```powershell
python -X utf8 -m pytest week04/tests/test_final_design.py week04/tests/test_llm_bridge.py week04/tests/test_opportunity_integration.py week04/tests/test_samsung_llm_bridge.py -q
```

합성 제공자를 사용하며 모델·뉴스·계좌에 요청하지 않는다. 실제 모의계좌 체결 결과로 표현하지 않는다.
