# 4주차 · 복수상품·스프레드 전략

NAVER 주식선물과 미니코스피200 선물의 베타 조정 스프레드에서 거래 기회를 탐색합니다. 현재 [Opportunity Engine](<Opportunity Engine/README.md>)의 초기 구현과 웹소켓 시세 입력 코드까지 작성했습니다. 실제 API·시장 데이터 및 모의 주문 통합 테스트는 아직 진행하지 않았습니다. LLM 호출·실시간 연동, 두 레그 주문·체결 관리, 보유 포지션 감시·자동 청산은 추가 구현해야 합니다.

상세 구현 현황, LLM 입력·응답 형식, 남은 작업은 [Opportunity Engine 설명](<Opportunity Engine/README.md>)을 참고합니다. 아래의 API 오류 감사는 별도로 진행했던 작업입니다.

## 인증 설정

`week04/README.md`와 같은 폴더에 **`.env` 파일을 직접 만들고 UTF-8로 저장**합니다. 위치는 `week04/.env`이며, 파일 이름이 `.env.txt`가 되지 않도록 합니다. 이미 파일이 있다면 다시 만들거나 덮어쓰지 않습니다.

다음 형식에서 두 값을 **본인의 국내 모의계좌용 APP Key와 APP Secret**으로 바꿉니다. 아래 문자열은 실제 인증키가 아닙니다.

```dotenv
NH_ENV=DEMO
NH_APP_KEY=발급받은_국내_모의_APP_KEY
NH_APP_SECRET=발급받은_국내_모의_APP_SECRET
```

- `live` 실행은 현재 터미널 위치와 무관하게 기본 `week04/.env`를 자동으로 읽습니다.
- 파일이 있으면 해당 파일의 인증정보만 사용합니다. 빠진 값이나 오류를 다른 환경변수로 보충하지 않습니다. 기본 파일이 없을 때만 기존 환경변수 방식을 사용합니다.
- 이미 발급한 국내 모의 토큰을 쓰려면 `NH_ACCESS_TOKEN`을 추가할 수 있습니다. 이 값이 있으면 키·시크릿보다 우선하므로, 키로 새 토큰을 발급받을 때는 해당 항목을 비워 두거나 제거합니다.
- 별도 인증 파일을 쓰려면 `live`에 `--env-file "인증파일경로"`를 지정합니다.
- `.env`는 기존 Git 제외 규칙에 포함됩니다. 실제 키는 README나 공유 파일에 작성하지 않습니다. 팀원도 이 안내에 따라 자신의 `.env`를 만듭니다.
- `demo`, `replay`, `ws-replay`는 인증 파일을 읽거나 API에 접속하지 않습니다.

## 실행

아래 명령은 프로젝트 루트에서 실행합니다. 가상 시세로 후보 생성 흐름만 확인할 때는 인증정보 없이 실행할 수 있습니다.

```powershell
python "week04/Opportunity Engine/run.py" demo
```

실제 웹소켓 수신 전에는 `week04/.env`와 별도로 `Opportunity Engine/config.example.json`을 참고해 **실제 종목코드·월물 등 상품 설정을 담은 `config.local.json`**을 준비해야 합니다. 현재 예시의 종목 정보는 미확정입니다.

```powershell
python -m pip install -r "week04/Opportunity Engine/requirements.txt"
python "week04/Opportunity Engine/run.py" live --config "week04/Opportunity Engine/config.local.json" --duration 300
```

`live`는 국내 모의 API에 접속하여 시세를 수집하고 후보를 기록합니다. 현재 주문·체결·자동 청산은 실행하지 않습니다.

## 기존 API 오류 감사

4주차 과제(복수상품·스프레드 전략)에 앞서 수행한 **API·공식 문서·공개 SDK 오류 제보용 감사**입니다. 결과 전체는 [error_audit/](error_audit/README.md) 에 있고, 팀원이 바로 읽을 문서는 [error_audit/reports/NOTION_ERROR_REPORT.md](error_audit/reports/NOTION_ERROR_REPORT.md) 입니다.

### 결과 한눈에 (2026-11-06)

| 구분 | 건수 |
| --- | --- |
| 확인된 독립 오류 | 24 (SDK 버그 1, 문서 오류 9, 명세≠실응답 14) |
| 제출 추천 | 24 |
| 서버 의심 / 정책 확인 / 미재현 | 2 / 5 / 1 |
| 기존 제보 중복(제외) | 3 |

제보 가치 상위: 해외 현재가 다종목 요청 시 빈 본문(F24), 해외 주문 성공코드 `00000` vs 문서 `0`(F08), 국내 주문상태 코드 3 다의미(F32), 해외 정정·취소 이력 소멸(F36), 국내 차트 페이징 미작동(F16).

### 검증 범위

- 정적: 개발자센터 명세 49개 + 백엔드 IO 포맷, 오류코드 문서 3종, 공식 Java SDK(jar 바이트코드 포함)
- 로그 재생: week02·week03 DEMO 응답 25,000행 이상, 제3자 캡처 152건
- 모의서버 실측: 읽기 전용 87회 + WebSocket 2세션, 모의주문 10건(국내 10KTB, 해외 MCL) — 모두 잔고 0·미체결 0 확인, 실계좌 0회

제출 전 남은 일: 팀 오류-문의 채널 최신 글과 중복 대조.
