# 공식 자료 확인 기록

확인일: 2026-11-06. 웹 검색 도구로 현재 공식 SDK 원문을 읽었다. 로컬 프로그램에서는 개발자센터 및 모의서버 도메인 연결이 DNS 단계에서 실패했다. 최신 개발자센터 JSON을 다시 내려받았다고 주장하지 않는다. 로컬 `../../error_audit/evidence/spec_detail_*`는 친구가 저장한 시점의 명세다.

| 공식 자료 | 이번에 확인한 내용 | 판정에 미치는 영향 |
|---|---|---|
| [SDK API 문서](https://github.com/NHFutures/Rest-Api-SDK/blob/main/docs/API.md) | 국내 주문/체결 구독 표는 O1_K. 해외 현재가 Builder는 단일 Iccurs1 객체이며 참고 API 문서의 배열 설명과 다르다고 안내 | F14 문서 정정 근거 유지. F01은 공개 다종목 지원 보장까지 의미하지 않음 |
| [SDK 오류코드 문서](https://github.com/NHFutures/Rest-Api-SDK/blob/main/docs/ERROR_CODES.md) | EGW023은 유효하지 않은 토큰으로 설명. 0 정상처리는 주문오류내역 표에 있고 전체 코드표가 아니라 주요 코드 요약이라고 명시 | F07 의미 불일치 유지. F08의 신규주문 응답 코드 비교와 코드 개수 차이 주장은 제외 |
| [SDK 안내](https://github.com/NHFutures/Rest-Api-SDK) | expires_in과 expires_at으로 만료정보를 확인하도록 안내 | 신규 만료정보 불일치가 사용자의 갱신 판단에 영향을 주는 근거 |
| [RFC 6749 §5.1](https://www.rfc-editor.org/rfc/rfc6749.html#section-5.1) | expires_in은 응답 생성 시점부터의 토큰 유효기간 | 최초 총수명을 고정 반환하는 것과 남은 시간 반환은 구분해야 함 |

과거 SDK jar 원본과 SDK 문서 전체의 로컬 사본은 확보하지 않았다. 친구의 요약·해시는 원문을 다시 실행한 검증과 구분했다. 제보 시 고정 커밋 원본 또는 제출 시점 화면을 첨부하면 더 좋다.

특수상황 계획에서 사용한 NH·CME 공식 자료는 [edge_case_plan.md](edge_case_plan.md)의 근거 목록에 있다. 이번 작업으로 NH 모의 서버의 강제청산 정책이나 계약별 실제 만기 날짜까지 확인된 것은 아니다.
