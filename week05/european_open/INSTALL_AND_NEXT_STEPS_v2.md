# NH European Open × AlphaTrend v2 연구용 패치

이 압축파일의 `week05/european_open/`를 **기존 CPI 수집기와 분리된 Git worktree**의 동일 위치에 복사하세요. 기존 ZIP의 해당 폴더만 교체하고 `week05/live_cpi/` 등 다른 모듈은 수정하지 마세요.

가장 중요한 수정은 잘못 열리던 Test Set의 봉인 게이트입니다. `V2_CORRECTIONS.md`에 수정된 검증 로직과 남은 미구현 항목을 설명했습니다.

실제 데이터가 필요하므로 이 ZIP만으로 Man AHL 시스템/투자 전략 수익성이 완성되는 것은 아닙니다. 외부 LLM 호출·NH 주문·GitHub 푸시는 이 패키지 제작 과정에서 실행하지 않았습니다.

### 확인

```powershell
python -m pytest -q week05/tests week05/live_cpi/test_live_cpi.py week05/european_open/test_european_open.py
```

### 먼저 수행할 후속 작업

- MGC 과거 활성 월물, 런던 기준 07:30~09:00의 연속 91개 분봉, 세션 달력과 가격 가시 시각 확보
- 경제지표 중첩일/휴장일 제외 후 07:00/08:00/09:00 비교군을 통한 유럽 개장 효과 검증
- 엄격한 Train/Validation/Test에서 Quant baseline 비용 차감 성과 산출, 실패하면 Test 개봉 금지
- 실제 LLM 연구 호출/후보 버전관리/비용 예산 정규화/Train 피드백 루프 강화
- MGC 전용 주문 계약·EdgeEvidence/위험관리 어댑터, 별도 승인 하에서만 DEMO 검증
