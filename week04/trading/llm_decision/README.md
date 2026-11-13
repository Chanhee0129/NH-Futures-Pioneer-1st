# 기업 증거·LLM 검토 지원 모듈

삼성전자–미니코스피200 Opportunity Engine의 후보 승인과 주문 실행 경로에 연결한다. 사건 분석(Stage A)·후보 검토(Stage B)는 후보가 생긴 뒤 실행하고, 주문·보유 감시·청산은 엔진과 실행기가 담당한다.

- [현재 통합 실행 안내](<../Opportunity Engine/PIPELINE_RUN.md>)
- [검토 모듈 안내](<../Opportunity Engine/llm_bridge/README.md>)
- [삼성전자 자료 수집·입출력 안내](OPPORTUNITY_INTEGRATION.md)
- [선별 통합 원본과 변경 범위](<../Opportunity Engine/llm_bridge/IMPORT_NOTES.md>)

핵심 검토 구현은 `Opportunity Engine/llm_bridge`의 사건 분석, 후보 검토, 결정 정책이다. 통합 실행의 비동기 판단·주문 연결은 `Opportunity Engine/opportunity/decision_runtime.py`와 실행기가 담당한다.
이 디렉터리는 증거 스키마·수집기·로그·모델 제공자를 지원한다. 구형 NAVER 합성 예제와 호환 모듈도 남아 있다.
기존 검증 보고서와 예제의 NAVER·모델 실행 수치는 원본 브랜치의 당시 기록이며 삼성전자 실시간 검증 결과가 아니다.

기본 모델 설정은 `week04/.env`다. 현재 기본값은 Anthropic의 `claude-sonnet-5-5`, `low`, 출력 상한 4096토큰이다. 기존 NH 인증과 시장 설정이 준비된 작업환경에서는 `ANTHROPIC_API_KEY`를 입력하면 다음 명령으로 실행할 수 있다. `week02/.env`는 자동으로 사용하지 않는다.

```powershell
python -X utf8 week04/run.py --check-config
python -X utf8 week04/run.py
```

첫 명령은 외부 접속 없이 키·시장 설정 파일의 유무만 확인한다. 기본 실행은 실제 시세·실제 Claude 판단·가상 주문이며, `--demo-orders`를 붙이면 승인 및 재검사를 통과한 후보를 NH 국내 모의계좌에 주문한다. 기존 `live --llm-shadow`는 검토 기록만 남기는 별도 경로다.

증거·위험 JSON 파일은 선택 사항이다. 기본 `live_evidence.py`는 삼성전자 공식 한국어 뉴스룸의 최근 72시간 기사를 60초마다 수집하고 후보 시점 이전 120초 이내의 스냅샷을 사용한다. **DART·전체 언론·전체 공시를 자동으로 확인하는 범위는 아니다.** 다른 수집기의 파일은 `--llm-evidence`로 공급할 수 있다. 자료 수집은 미리 수행하지만 사건에 대한 사전 LLM 분석은 아직 연결하지 않았다.

기본 위험 정책은 기존 퀀트 설정과 현재 후보로 생성한다. 선택적 원화 손실 한도·최소 손익비는 `WEEK04_MAX_POSITION_LOSS_KRW`·`WEEK04_MIN_REWARD_RISK`로 지정하며, 승인 직전과 각 진입 주문 직전에 재검사한다. 수수료는 추정치이고 계좌 실제 부과액 검증은 별도다.

`ENTER` 이후에도 후보 유효시간·최신 시세·위험·계좌 검사를 통과해야 주문한다. 두 단계 검토와 응답 처리는 후보 생성부터 30초의 유효시간을 공유하며 각 모델 호출에 남은 시간을 전달한다. `summary.json`의 `llm_usage`에 토큰·추정 비용, `llm_context`에 자료 수집과 위험 정책 정보를 남긴다.

오프라인 통합 진입·청산은 확인했다. 이번 연결 작업의 실제 유료 모델 호출·NH 주문은 0회이며, 실제 모델 지연·판단과 모의계좌 체결의 전체 흐름은 아직 검증하지 않았다.
