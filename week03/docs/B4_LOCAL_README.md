# B4 로컬 모델 — 실행 검증과 다음 연구 단계

후속 실제 설명 평가셋은 [1인 검토 안내](HUMAN_REVIEW_GUIDE.md),
기간·월물·접근 제약은 [10거래일/한 달 수집 계획](DATA_COLLECTION_PLAN.md)에 정리했다.

## 현재 판단

B3와 주문 코드는 유지했다. B4의 별도 설정에서 **Qwen3 8B Q4_K_M**을 로컬 Ollama로
실행한다. 로컬 모델을 실계좌·모의계좌 주문에 연결하지 않았다.
기존 클라우드 설정은 보존했고 로컬 오류 시 클라우드로 자동 전환하지 않는다.

로컬 실행은 가능하지만 **의미 판단 품질은 아직 채택 기준을 충족했다고 볼 수 없다.**
저장된 실제 시장 설명 3개에서 JSON 출력 3개가 정상 검증됐다.
상원 다수당은 BLOCK, 이란 지도부 변화는 BLOCK, 원유 사상 최고가는 ALLOW였다.
기존 Astra 판단은 각각 BLOCK, ALLOW, BLOCK이다.
일치는 1/3이며 정확도를 의미하지 않는다. 두 모델 중 하나를 정답으로 가정하지 않는다.
특히 선물 가격으로 정산되는 원유 예측시장을 선행 정보로 허용한 로컬 응답은
역방향 관계를 놓친 사례로 검토해야 한다. 모델/프롬프트를 이 3개 정답에 맞춰 조정하지 않았다.

## 모델과 비용

- 모델: qwen3:8b-q4_K_M, 8.2B, Q4_K_M, Ollama 배포 파일 약 5.2 GB.
- 고정 manifest digest: 500a1f067a9f782620b40bee6f7b0c89e17ae61f686b92c24933e4ca4b2b8b41.
- 런타임: Ollama 0.40.13. 공식 Windows ZIP의 SHA-256:
  7afa38624fa62ee5d8293422d0ab084c1bb4603134c7f4dafce11a033b57cc19.
- 이 PC: NVIDIA RTX 5080, VRAM 16,303 MiB 확인. 전용 GPU 추가 구매 없음.
- 설정: think=false, temperature 0, seed 7, context 8192, 최대 출력 512토큰.
  성능 최적 설정이라는 주장이 아니며, 동일 seed도 다른 런타임/하드웨어의 완전 재현을 보장하지 않는다.
- 로컬 추론 API 이용료 USD 0. 전기·장비 비용은 측정하지 않았다. 이번 작업에서 클라우드 LLM 재호출 없음.
- 첫 실제 추론은 모델 로드·초기화 포함 약 40.765초, 나머지 두 건은 1.390초와 1.484초.
  3건 평균 14.546초이며 일반적인 지연 보장이나 5초 마감 충족 증거가 아니다.

C 드라이브 공간 때문에 실행 파일·가중치는 기존 Git 제외 폴더
D:\PycharmProjects\nhrestapipionner\data\llm_risk\local_runtime에 저장했다.
Windows 시스템 설치·시작프로그램 등록은 하지 않았다. 모델 파일은 Git에 포함하지 않는다.

## 안전성과 기록

b4_local.yaml을 명시해야 로컬 제공자를 선택한다. 기본 REPLAY와 기존 클라우드 정책은 유지한다.
로컬 어댑터는 문자 그대로의 http://127.0.0.1:11435만 허용한다.
프록시·HTTP 리다이렉트·원격 모델·도구 사용·자동 재시도·클라우드 대체 호출은 허용하지 않는다.
모델 digest와 양자화를 호출 전후 확인하며, 잘린 출력과 스키마 불일치는 오류로 남긴다.
입력이 context 예산보다 크면 조용히 자르지 않고 차단한다.

공통 B4 검증은 기존 B3 위험 차단을 해제할 수 없다.
모델의 ALLOW는 의미적 개연성 판단일 뿐 가격 방향·포지션 크기·주문 지시가 아니다.

영구 SQLite 캐시는 공개 시장 정의·시장/토큰 ID·상태·모델 digest·프롬프트·설정 해시를 사용한다.
재사용 시 **원래 완료 시각과 record hash를 보존**한다.
캐시의 24시간 유효기간과 실제 B4의 메타데이터 freshness 검증은 별개다.
과거에 없던 판단을 과거 신호에 소급 적용하지 않는다.

같은 캐시 DB를 사용하는 실행 전체에 KST 하루 20회 시도 한도를 적용한다.
호출 전 SQLite 트랜잭션으로 예약하므로 중복 프로세스·오류·강제 종료도 한도를 우회하지 않는다.
같은 입력의 실패한 시도는 그날 자동 재시도하지 않는다.
한 실행의 기본 평가 대상은 3개다. 다른 DB를 지정하면 별도 원장이므로 운영에서는 경로를 고정해야 한다.

## 실행

이 브랜치의 저장소 루트에서 실행한다. 설치된 휴대용 런타임을 켠다.

    .\week03\tools\local_llm.ps1 -Action Start -RuntimeRoot D:\PycharmProjects\nhrestapipionner\data\llm_risk\local_runtime
    python -m week03.src.main b4-local-evaluate --source week03/results/b4_observation_20261102 --output week03/runtime/b4_local/new_evaluation
    python -m week03.src.main b4-local-audit week03/runtime/b4_local/new_evaluation
    .\week03\tools\local_llm.ps1 -Action Stop -RuntimeRoot D:\PycharmProjects\nhrestapipionner\data\llm_risk\local_runtime

출력 폴더가 이미 있으면 덮어쓰지 않는다. 감사 명령은 서버 없이 동작하고 모델을 재호출하지 않는다.
b4-local-evaluate는 원본 manifest/파일/판단 해시를 검증한 뒤 동일한 공개 설명만 입력한다.
저장된 실제 설명의 **사후 의미 평가**이며 새로운 실시간 데이터 수집이나 역사적 OOS 성과가 아니다.
human_review.csv에는 모델 답을 넣지 않고 사람이 검토할 설명과 빈 평가 칸을 남긴다.
주문 활성화 플래그나 BROKER_DEMO 모드는 이 명령에서 거부된다.

새 실제 데이터 관측에 연결하는 명령도 지원한다. NH 시세 권한과 Polymarket 접근이 별도로 필요하다.
아래 명령은 지원 경로이며, 이번 로컬 검증에서 새 NH/Polymarket 수집을 실행했다는 뜻이 아니다.

    python -m week03.src.main b4-observe --b4-config week03/config/b4_local.yaml --cycles 12 --interval 5 --output week03/runtime/b4_local/new_observation
    python -m week03.src.main b4-audit-replay --b4-config week03/config/b4_local.yaml week03/runtime/b4_local/new_observation
    python -m pytest week03/tests -q

기존 CLOB HTTP 451·MCL 완료봉 시간 미검증 문제는 그대로 남아 있다.
로컬 모델 설치가 이 문제를 해결하지 않는다. 아직 B4의 선후행·순손익 백테스트 결과는 없다.

## 실행한 검증

[검증 요약](../results/b4_local_20261102/validation_summary.json),
[실제 입력·응답](../results/b4_local_20261102/inference/llm_judgments.jsonl),
[모델 비교](../results/b4_local_20261102/inference/model_comparison.csv),
[사람 검토 양식](../results/b4_local_20261102/inference/human_review.csv)을 보존했다.

최초 실제 추론은 개발 중 미커밋 코드에서 실행했으며 원래 manifest의 dirty 표시와
코드 해시를 보존했다. 최종 커밋 0f88550658da35eb21d9ac13f1da708421b08d82의 검증은
서버를 종료한 상태에서 기존 판단을 재사용했다. 이 재사용을 새 모델 추론이라고 표시하지 않는다.

    python -m week03.src.main b4-local-audit week03/results/b4_local_20261102/inference
    python -m week03.src.main b4-local-audit week03/results/b4_local_20261102/cache_replay

전체 week03 테스트 **259 PASS / 0 FAIL / 0 ERROR / 0 SKIP**다. 신규 로컬 테스트는 31개다.
최초 기본 Windows sandbox 임시 폴더에서는 기존 주문 상태 파일의 os.replace가
PermissionError를 일으켜 257개 중 49개가 실패했다. 49개 모두 해당 권한 오류였다.
작업 공간 안의 별도 임시 폴더를 지정한 재실행에서 통과했으며 주문 코드는 수정하지 않았다.

    python -m pytest week03/tests -q --basetemp=week03/runtime/b4_local/pytest_workspace_new

기존 B3→B4 감사 재생 12건도 그대로 일치했다.
로컬 판단 3건은 별도 프로세스에서 **캐시 3회 / 새 추론 0회**로 재사용됐다.
설정·모델 변경, 중복 요청, 일일 한도, 부분 출력, 미래 시각, 파일 변조 시 차단을 테스트했다.
시작·종료 스크립트도 실제 휴대용 서버를 재시작하여 확인했다.

## 다음 연구 단계

1. 사람이 미래 가격을 보지 않고 검토할 **실제 사건 설명 50~100개**를 우선 확보한다.
   이는 초기 품질 점검 규모이며 통계적 충분성 기준이 아니다. 현재 실제 비교 사례는 3개다.
2. 공급 차질, 수요, 정책, 무관한 사건, 원유 가격 자체를 정산 기준으로 삼는 시장을 포함한다.
   ALLOW만 남기지 말고 BLOCK/ABSTAIN 후보도 보존한다.
3. 검토 기준을 먼저 정하고 근거 없는 허용·방향 혼동·판단 보류·JSON 실패·지연을 비교한다.
   클라우드 응답 일치율을 정확도라고 부르지 않는다.
4. 개발용 사례와 별도 평가용 사례를 사건 단위로 분리한 후 모델/양자화/프롬프트를 고정한다.
   8B의 오류가 반복되면 더 큰 로컬 모델 또는 저비용 API 모델을 별도 실험으로 비교한다.
5. 유효한 동시간대 확률·MCL 데이터가 확보되면 B3, B4-local, B4-cloud를 날짜별 OOS로 비교한다.
   사후 생성한 판단을 당시 사용 가능했던 신호로 표시하지 않는다.

## 출처

- [논문 §5.1 / 부록 A.4: GPT-5-nano 주 실험, GPT-5-mini 추가 실험](https://aclanthology.org/2026.acl-industry.68.pdf)
- [Qwen 공식 GGUF 모델](https://huggingface.co/Qwen/Qwen3-8B-GGUF)
- [실제로 받은 Ollama 모델 태그](https://ollama.com/library/qwen3:8b-q4_K_M)
- [Ollama Windows 배포](https://docs.ollama.com/windows)
- [Ollama 구조화 출력](https://docs.ollama.com/capabilities/structured-outputs)
- [Ollama API 응답·실행 옵션](https://docs.ollama.com/api/chat)

논문은 로컬 Qwen 모델이나 Polymarket→MCL의 분 단위 전략을 검증한 연구가 아니다.
