# 과거 조사·검증 자료

오류 조사 과정의 문서, 조사용 코드, 오프라인 재현 결과를 모아 둡니다. 각 문서의 정책·검증 상태·소스 해시는 작성 당시 기준입니다.

현재 거래 규칙과 실제 거래 결과는 [2주차 README](../README.md), 현재 실행 방식과 최신 검증 결과는 [10월 29일 수정 기록](EXECUTION_FLOW_UPDATE_20261029.md)을 참고하세요.

## 조사·검토 문서

| 문서 | 내용 |
| --- | --- |
| [평균체결가격 검토](AVERAGE_PRICE_REVIEW.md) | 체결가격 처리와 회귀 검증 |
| [10월 28일 조기 청산 조사](EARLY_EXIT_20261028_REVIEW.md) | 당시 자료를 바탕으로 한 사건 조사와 개선안 |
| [일시적 조회 장애 검토](READ_RECOVERY_REVIEW.md) | 재시도와 조기 청산 재현 |
| [지속 장애 안전성 검토](PERSISTENT_OUTAGE_SAFETY_REVIEW.md) | 조회 장애가 계속되는 경우의 주문·청산 검증 |
| [복구 정책 설계](OUTAGE_RECOVERY_POLICY_DESIGN.md) | 복구 정책 선택지와 초기 설계 |
| [1차 청산 안전성 검증](EXIT_SAFETY_PHASE1_REVIEW.md) | 주문 직전 상태·시각 확인 개선 |
| [2차 복구 검증](PHASE2_RECOVERY_REVIEW.md) | 복구 기능 구현과 오프라인 검증 |
| [이전 복구 운영 안내](PHASE2_RECOVERY_OPERATIONS.md) | 당시 정책의 실행·운영 절차 |
| [통합 검토 기록](FINAL_RECOVERY_RELEASE_REVIEW.md) | 팀원 브랜치의 통합 검토와 공유 점검 |
| [실행 흐름 수정 기록](EXECUTION_FLOW_UPDATE_20261029.md) | 10월 29일 실행 흐름 개선과 10월 30일 토큰 검사 수정·검증 |

## 조사 코드와 산출물

- [investigate_early_exit.py](investigate_early_exit.py): 기본적으로 `week02/results/`의 저장 로그를 읽어 지정 날짜 14:55~15:35의 시간표를 별도 폴더에 만듭니다. 네트워크 연결이나 거래 주문은 하지 않습니다.
- [investigations/](investigations/): 사건 시간표와 일시적·지속적 장애, 청산 안전성, 복구 정책의 가상 재현 결과입니다.
- `investigations/20261028/`의 대상 로그 없음 표시는 조사 당시의 자료 상태입니다. 현재 실제 거래 기록의 유무를 뜻하지 않습니다.

실제 모의계좌 거래 원본은 [results/](../results/)에 있습니다. 이 보관 폴더는 `run.py`의 실행 의존성이 아니며, 기존 진단 테스트는 이동된 조사 코드의 경로를 사용합니다.
