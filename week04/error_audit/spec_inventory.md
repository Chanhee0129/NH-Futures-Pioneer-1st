# 명세 인벤토리 (week04 오류 감사)

작성 기준: 2026-11-05 (KST). 모든 수집은 공개 URL 을 비인증으로 읽었고, 접근 제한을 우회하지 않았습니다. SHA256 전체 목록은 [evidence/doc_inventory.json](evidence/doc_inventory.json) (128개 아티팩트).

## 출처 구분

| 구분 | 자료 | 비고 |
| --- | --- | --- |
| 공식 문서 (NH선물) | 개발자센터 API 명세 49개, 호출제한, 오류코드 페이지, FAQ 13건, 공지 5건, 자료실 1건, 종목 마스터 8개, 홈페이지 거래가이드·모의거래안내·위험고지서 PDF | 개발자센터 SPA 는 `dev-center-api/*` JSON 백엔드로 렌더링됨. 'Excel 다운로드'와 '오류 코드 정의서 다운로드'는 서버 파일이 아니라 **브라우저가 동일 JSON 으로 생성**하는 Excel 이므로, 원본 JSON 을 보관했습니다. |
| 공식 SDK (NH선물 GitHub) | `NHFutures/Rest-Api-SDK` main @ `f667142` (2026-09-15): README, docs/API.md, docs/ERROR_CODES.md, lib/nh-futures-sdk.jar, 샘플 5종 | API.md 는 `전체_API_문서 (6).xlsx`, ERROR_CODES.md 는 `오류코드_정의서.xlsx` 를 인용 — 두 Excel 원본은 공개 다운로드 경로가 없어 미확보 |
| 사용자(팀) 작성 코드·로그 | week02 결과(2026-10-27~30, 국내 DEMO), week03 zip(2026-11-02, 해외 DEMO), 비공개 저널(`data/llm_risk/journal`, git 제외) | 실제 DEMO 응답 |
| 제3자 참고 | `nh-futures-open-api-main` (PetterChanHyuk) 의 2026-09-08~30 REAL/DEMO 캡처 152건, 오류코드 정의서 전사(error_codes.py) | 비공식. 정의서 xlsx 내용 추정의 유일한 근거 |

## 공식 자료 상세

| # | 자료 | URL | 버전/시점 | 로컬 사본 | SHA256(앞 16) |
| --- | --- | --- | --- | --- | --- |
| A | 개발자센터 API 목록 | `https://apidev.futures.co.kr/dev-center-api/api/guide/menu` | 2026-11-05 22:2x KST | evidence/devcenter_api_menu.json | see inventory |
| A | API 명세 상세 49개 (H 41 + W 8) | `…/api/guide/detail?apiId={id}&ver=1&apiType={H|W}` | 동일 | evidence/spec_detail_*.json (인용 26개), 전체 → evidence/spec_contracts.json | |
| A | 백엔드 IO 포맷 49개 | `POST …/api/guide/ioformat/get` | 동일 | evidence/ioformat_*.json | 비공개 필드(policyPrivateF=Y) 포함 |
| A | 전체 API Excel 원본 JSON | `…/api/guide/excel-all/getExcel` | 동일, 1,723,882 B | (스크래치) | 668664bb095a553c |
| A | 호출 제한 | `…/api/guide/policy-limits` | 주문 5/초, 계좌 10/초, 시세 10/초, 실시간 20건 | evidence/devcenter_policy_limits.json | |
| A | 오류 코드 페이지 (141행) | `https://apidev.futures.co.kr/#/api/info/error-code` (데이터: js/2019.622535ed.js) | 동일 | evidence/error_codes_web_devcenter.json | |
| A | FAQ/공지/자료실 상세 | `POST …/archive/detail` | 2026-09-14 ~ 2026-11-02 게시 | evidence/devcenter_faq_notice_details.json | |
| A | 종목 마스터 8종 | `https://apidev.futures.co.kr/guide/master/{cme_fut,cme_opt,etc_fut,etc_opt,fut_opt,idx_fut_opt,opra_opt,stk_fut_opt}.mst.gz` | Last-Modified 2026-11-05 01:51~08:48 GMT | (스크래치) | cme_fut 8bcfd360b5853e9c |
| B | 공식 SDK | `https://github.com/NHFutures/Rest-Api-SDK` | f667142 (2026-09-15) | (스크래치 clone) | jar sha256 in inventory |
| C/D | SDK API.md / ERROR_CODES.md | 위 저장소 docs/ | 동일 | 동일 | |
| E | 해외선물 거래가이드 | `https://futures.co.kr/content/Getcontent.do?content=1020200` | 수정일 미표시 | (스크래치 HTML) | |
| F | 모의거래 안내 | `…content=1050400` | 동일 | 동일 | 국내 1억원·해외 $100,000, 비밀번호 1230, '증거금률은 실제 시장과 상이할 수 있음' |
| + | 국내선물 거래가이드 | `…content=1010200` | 동일 | 동일 | 일일정산·추가증거금 문구 |
| + | 해외파생상품 위험고지서(PD07) | `https://futures.co.kr/cmm/fms/FileDownBefore.do?bbsId=BBSMSTR_000000000282&bbsType=PD07` | PDF 4p | (스크래치) | 임의처분 조항 4·5항 |
| + | 해외 증거금안내 | `…content=3000017` | 표가 스크립트 로딩 → 수치 미확보 | 동일 | 접근 실패 명시 |

접근 실패: `…content=1020300` (HTTP 500), 개발자센터 `#/guide/mock-investment/mock-account-guide` (404). Excel 원본 파일(`전체_API_문서 (6).xlsx`, `오류코드_정의서.xlsx`) 은 공개 경로 없음.

## 자동 추출 항목 (evidence/spec_contracts.json)

각 API 에 대해 이름, URL, 메서드, 호출제한 등급, 요청 헤더/바디 파라미터(필수 Y/N, 자료형 코드, 길이, 설명, 샘플, 부모 객체, 배열 여부), 응답 필드(동일), 설명문(TR 코드)을 추출했습니다. 명세 JSON 에는 예제 JSON 입력/출력(`jsonInput/jsonOutput`)이 모두 null 이며 웹 화면의 요청/응답 샘플은 파라미터 메타데이터로 생성됩니다(F02 의 객체/배열 샘플 오류 원인).

- API 수: HTTP 41 (인증 3, 국내 시세 11, 국내 계좌 11, 해외 시세 7, 해외 계좌 9), WebSocket 8
- 파라미터 수: 1,821 (헤더 79, 요청 바디 207, 응답 1,535)
- 자료형 코드 분포: N 1,690 / S 90 / O 16 / 빈값 25 — 웹 화면은 N·S 모두 'String' 으로 표시
- 페이징: `nxt_key`(계좌류 기본 공백, 차트류 기본 99999999, 해외 보유포지션만기 '000'), `nxt_stkr_pric`(옵션전체시세)

## 정적 감사 요약 (evidence/static_checks.json)

| 검사 | 건수 | 관련 발견 |
| --- | --- | --- |
| 필수 N + 설명 '필수' (조건부 필수 표기 없음) | 8 | F13 |
| 부모 객체 필수 N + 자식 필수 Y | 13 (Iccurs1 2, 소켓 header/body 11) | F02, F15 |
| 스칼라 필드 arraySize=1 | 60 | F15 |
| SDK API.md ↔ 웹 필수/기본값 불일치 | 5 | F09 |
| SDK jar non-null ↔ 웹 필수 불일치 | 3 (+ Iccurs1 구조) | F01, F09 |
| 오류코드 3문서 코드 집합/메시지 차이 | 코드 141 vs 164, 의미 상반 1(EGW023), 자릿수 체계 상이 | F07, F08 |
| 실제 응답 ↔ 명세 (코퍼스 233건) | 비어있는 필드, 형식 이상, 빈 sym 등 | F03~F06, F11, F12 |
