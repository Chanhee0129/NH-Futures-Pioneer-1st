# 삼성전자 연결 변경 기록

원본: `origin/feat/week04-final-design-v1`

커밋: `afe9169e5397341585e6361e93537052840006bc` (2026-11-09)

전체 브랜치를 병합하지 않고 `llm_bridge`, `week04/trading/llm_decision`과 실행에 필요한
`riskcollector`의 `__init__.py`, `store.py`, `llm.py`, `codex_provider.py`만 가져왔다.
기존 Opportunity Engine의 통계·시세 수신·주문 권한을 대체하지 않는다.
친구의 원본 검증 보고서 `FINAL_V1.md`는 당시 NAVER 구현 이력이며, 현재 삼성전자 검증 결과와 구분한다.

## 변경 내용

- 실제 기업은 후보 `legs[0].name`과 `symbol`에서 판별한다. 삼성전자·SK하이닉스·NAVER를 지원한다.
- 기존 `naver`, `reference_naver`, `naver_quantity`는 자료 형식의 호환 슬롯이다. LLM에는 별도 `asset_context`로 실제 기업을 명시한다.
- 사건 분석 캐시에도 회사 정보를 넣어 서로 다른 기업의 메모가 섞이지 않게 했다.
- 삼성전자 뉴스 스냅샷 및 그 안의 기업 문서는 모두 `asset_id: "SAMSUNG_ELECTRONICS"`가 필요하다.
  다른 기업 또는 기업이 미지정된 자료는 삼성전자 후보 판단에 사용하지 않는다.
  기존 기업 식별자가 없는 NAVER 자료는 NAVER 후보에 한해서 호환한다.
- RSS 수집기는 `candidate=` 또는 `asset_id=`로 기업을 선택한다. 삼성전자 필터에 `삼성` 단독 표현을 사용하지 않는다.
- 환경 변수 파일은 기본 `week04/.env`, 또는 명시한 `--env-file`이다. `week02/.env`를 자동으로 읽지 않는다.
  파일이 있으면 다른 터미널의 누락 키를 섞지 않는다. NH 키·계좌 정보는 LLM 제공자 설정에서 제외한다.
- Codex 자식 프로세스는 모든 `NH_*` 환경 변수를 제외한다.

## 실행 경계

실시간 연결은 `run.py live --llm-shadow`를 명시했을 때만 켜진다. 기본 실행에는 모델 호출이 없다.
선택형 연결에는 검증된 위험 설정(`--llm-risk-config`), 실제 시점의 기업 증거
(`--llm-evidence`), 명시적 모델 설정이 필요하다. 누락 설정이나 오래된 자료를 임의의 값으로 채우지 않는다.

`FOLLOW_QUANT / VETO / PENDING`을 `ENTER / REJECT / WAIT`로 변환한 뒤 현재 호가·비용·신호를 다시 검사한다.
`ENTER`도 검토된 후보이며 주문 실행이 아니다. 실제 모델 호출, 모의계좌 주문·체결·청산은 이번 선별 통합에서 실행하지 않았다.

원본의 구형 `nh_adapter` 조회 명령은 별도 NH 백엔드에 의존하는 과거 경로다. 현재 삼성전자 시세는
Opportunity Engine의 `check-api`, `check-history`, `live` 경로를 사용한다.

## 확인 방법

```powershell
python -X utf8 -m pytest week04/tests/test_final_design.py week04/tests/test_llm_bridge.py week04/tests/test_opportunity_integration.py week04/tests/test_samsung_llm_bridge.py -q
```

모델은 합성 응답 제공자를 쓰며, 외부 모델·뉴스·계좌에 요청하지 않는다.
원본의 후보 응답·유효시간·인용 검증과 삼성 기업 식별·다른 기업 증거 차단·캐시 분리·환경 파일 분리를 확인한다.

2026-11-09 통합 검사: 오프라인 95개 통과. 실제 비동기 수신과 추론의 동시 진행을 검사하는
`test_actual_stream_receives_while_async_queue_model_is_delayed` 1개는 이 실행 환경에서
Windows 이벤트 루프가 내부 `socketpair`를 생성하다 멈춰 완료하지 못했다.
브리지나 모델 실행 이전의 제약이며 통과로 계산하지 않았다. 일반 PowerShell에서 아래 검사를 별도로 실행한다.

```powershell
python -X utf8 -m pytest week04/tests/test_final_design.py::test_actual_stream_receives_while_async_queue_model_is_delayed -q
```

검사 중 기본 임시 폴더의 파일 교체가 차단되어, 프로젝트 `results/` 아래 새 전용 임시 폴더로
다시 실행했다. 스냅샷 원자적 교체 검사는 이 경로에서 통과했다.
