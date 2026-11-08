# 4주차 · NAVER 스프레드 Opportunity / LLM Engine

[LLM Spread Reversion Validator 별도 패키지](Opportunity%20Engine/llm_bridge/README.md):
원본 계산·시세·후보 생성 로직을 보존한 `llm_bridge/` 통합, 변경 라인과 실제 모델 검증 기록.

**2026-11-10 09:00 테스트는 Opportunity Engine 시세 수신·후보 생성부터 진행합니다.**
[최신 엔진 연결 및 실행 순서](llm_decision/OPPORTUNITY_INTEGRATION.md)를 먼저 확인하세요.
찬희의 Opportunity Engine `0f8b83c6`을 가져와 일시적 괴리·당일 기준 수준 회귀를 검토하는
선택형 LLM SHADOW를 연결했습니다. 기본 live는 LLM 없이 동작하며 주문하지 않습니다.

NAVER–미니코스피200 스프레드용 **[LLM Decision Engine 실행 안내](llm_decision/README.md)** 및
**[구현 검증 결과](llm_decision/VALIDATION.md)**가 추가되었습니다. 기본 MOCK, SHADOW 조회 가능,
실전 주문 경로 없음, 두 레그 모의 실행기는 아직 연결하지 않았습니다.

## 인증 설정

Opportunity Engine `live`는 `week04/.env`의 `NH_ENV=DEMO`, `NH_APP_KEY`, `NH_APP_SECRET`
또는 `NH_ACCESS_TOKEN`을 읽습니다. 파일이 없을 때만 프로세스 환경을 사용합니다.
별도 파일은 `--env-file`로 지정할 수 있습니다. `week04/.env.example`을 참고하되 인증값은 커밋하지 마세요.
LLM 제공자와 기존 REST `shadow-probe`는 기존 week02 설정과 프로세스 환경을 재사용합니다.

## API 오류 감사

4주차 과제(복수상품·스프레드 전략)에 앞서 수행한 **API·공식 문서·공개 SDK 오류 제보용 감사**입니다. 결과 전체는 [error_audit/](error_audit/README.md) 에 있고, 팀원이 바로 읽을 문서는 [error_audit/reports/NOTION_ERROR_REPORT.md](error_audit/reports/NOTION_ERROR_REPORT.md) 입니다.

## 결과 한눈에 (2026-11-06)

| 구분 | 건수 |
| --- | --- |
| 확인된 독립 오류 | 24 (SDK 버그 1, 문서 오류 9, 명세≠실응답 14) |
| 제출 추천 | 24 |
| 서버 의심 / 정책 확인 / 미재현 | 2 / 5 / 1 |
| 기존 제보 중복(제외) | 3 |

제보 가치 상위: 해외 현재가 다종목 요청 시 빈 본문(F24), 해외 주문 성공코드 `00000` vs 문서 `0`(F08), 국내 주문상태 코드 3 다의미(F32), 해외 정정·취소 이력 소멸(F36), 국내 차트 페이징 미작동(F16).

## 검증 범위

- 정적: 개발자센터 명세 49개 + 백엔드 IO 포맷, 오류코드 문서 3종, 공식 Java SDK(jar 바이트코드 포함)
- 로그 재생: week02·week03 DEMO 응답 25,000행 이상, 제3자 캡처 152건
- 모의서버 실측: 읽기 전용 87회 + WebSocket 2세션, 모의주문 10건(국내 10KTB, 해외 MCL) — 모두 잔고 0·미체결 0 확인, 실계좌 0회

제출 전 남은 일: 팀 오류-문의 채널 최신 글과 중복 대조.
