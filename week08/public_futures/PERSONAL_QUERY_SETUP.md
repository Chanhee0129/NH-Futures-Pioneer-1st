# 개인 모의계좌 조회 · 제출 코드와 검증 범위

2026-12-11 KST 기준, 기존 [Semantic Alpha](https://semantic-alpha.pages.dev/)의 개인 조회 기능을 `main`에 선별 반영했다. 공개 QR 기본 화면과 기존 거래 원장·전략·README는 유지했다. 운영 웹사이트를 다시 배포하거나 운영 D1을 변경하지 않았다.

## 포함한 기능

| 경로 | 기능과 보안 경계 |
|---|---|
| [NH 조회 Function](functions/api/nh/query.js) · [조회 로직](lib/nh-query.mjs) | App Key·Secret을 HTTPS 요청 처리 중에만 사용한다. NH 모의 scope `S`만 허용하고 잔고·보유·체결·누적 손익을 조회한다. 반환 필드를 제한하고 키·토큰·계좌번호·주문번호를 제외한다 |
| [NH TLS 전송](lib/nh-transport.mjs) | `apidemo.futures.co.kr:443`과 인증·네 가지 조회 경로만 허용한다. 주문·정정·취소, 임의 호스트·포트·리다이렉트를 허용하지 않는다 |
| [계좌 연동 키 Function](functions/api/personal/[[route]].js) · [계정 API](lib/api.js) | 별도의 읽기·쓰기 키를 SHA-256으로 저장한다. 계정은 요청자가 지정하는 ID가 아닌 검증된 키에서 결정한다. 브라우저 쿠키는 Secure·HttpOnly·SameSite=Strict다. 조회 키에는 업로드 권한이 없다 |
| [D1 스키마](personal/schema.sql) | 연동 키 계정의 정제된 기록과 요청 제한 카운터를 저장한다. 직접 NH 조회의 인증정보·토큰·계좌 응답은 저장하지 않는다 |
| [브라우저 NH 조회](web/nh.js) · [개인 화면 전환](web/personal.js) | 개인 화면은 거래 성과만 표시한다. NH 입력은 제출 즉시 비우고 브라우저 저장소에 보관하지 않는다. 새로고침에는 재입력이 필요하며 Team 전환·페이지 종료 시 개인 조회 상태를 폐기한다 |

직접 NH 계좌 조회에는 전략 판단·Thesis를 생성하지 않는다. 계좌 전체 수익률·승률·MDD도 확인 가능한 자본·전체 체결 이력이 없으면 만들지 않는다. 계좌 연동 키 방식은 이미 동기화된 개인 기록을 읽는 별도 경로다.

## 제출본에서 로컬 검증

Node.js 24 이상과 Python·Playwright가 필요하다. 아래 명령의 시작 위치는 `week08/public_futures`다. 설정 파일에는 실제 DB 식별자나 계정 ID가 없는 [템플릿](wrangler.example.jsonc)을 사용한다. 운영 계정에서 실행하거나 실제 키를 테스트 입력으로 사용하지 않는다.

```powershell
npm ci
if (-not (Test-Path -LiteralPath wrangler.jsonc)) {
    Copy-Item -LiteralPath wrangler.example.jsonc -Destination wrangler.jsonc
}
node tests/test_nh.mjs
node tests/test_nh_boundaries.mjs
npx wrangler d1 execute DB --local --file personal/schema.sql --persist-to private/local-d1
npx wrangler pages dev dist --ip 127.0.0.1 --port 8814 --local-protocol https --persist-to private/local-d1
```

빈 포트를 사용한다. 마지막 명령은 실행 상태로 두고 별도 터미널에서 다음을 실행한다. Edge와 Playwright WebKit이 설치된 환경에서 검증했다. 로컬 자체 인증서만 테스트에서 허용하며 실제 NH와 운영 사이트의 TLS 검증은 유지한다.

```powershell
python personal/test_isolation.py https://127.0.0.1:8814
python personal/browser_isolation.py
python personal/browser_nh_readonly.py https://127.0.0.1:8814 private/nh-browser-check
```

격리 테스트는 테스트 계정 세 개를 생성한다. 반복 시 새 로컬 D1 저장 경로를 사용한다. 생성된 연동 키·DB·화면은 `private/`, `artifacts/`, `.wrangler/`에만 두며 Git에 포함하지 않는다. 과거 공개 데이터에 `explanations`가 없으면 테스트 메모리에 빈 배열만 추가하고 원본 JSON은 수정하지 않는다.

일반 `python run.py --serve`는 정적 조회 서버이므로 Functions·D1을 실행하지 않는다. 기존 `run.py`·개인 업로더 자동 연결·매매 엔진은 이번 반영에서 변경하지 않았다. 별도 Cloudflare 환경에서는 자신의 D1 바인딩을 설정해야 하며, 빈 `TEAM_ACCOUNT_ID`는 기존 정적 공개 기록으로 대체 조회한다. 본인의 인증된 공개용 계정이 준비되지 않은 상태에서 다른 계정 ID를 넣지 않는다. 운영 설정·NH 키·실제 계좌 데이터는 템플릿에 넣지 않는다.

## 확인 결과

[소스 해시·검사 범위 JSON](tests/personal_query_parity.json)에 대조 결과를 기록했다. 실제 인증정보·개인 계좌 응답·테스트 연동 키는 포함하지 않았다.

| 항목 | 결과 | 범위 |
|---|---|---|
| 배포 프런트엔드 일치 | PASS | 실제 HTTPS 자산 10개와 제출 `web/`·`dist/`의 SHA-256 대조. 줄바꿈 차이는 정규화했다 |
| 서버 소스 출처 | PASS / 제한 있음 | Functions 2개·라이브러리 5개는 현재 로컬 배포 소스와 일치한다. 운영의 공개 조회 200·익명 개인 조회 401·NH GET 거부 405도 확인했다. Cloudflare 내부 빌드 번들을 내려받은 바이트 비교는 미검증이다 |
| NH 조회·TLS 경계 | PASS · 50개 | 기존 28개와 추가 22개. 모의 scope, 허용 경로, 자격 분리, 크기·요청 제한, 정제 응답, 비저장, 주문·호스트 주입 차단. NH 응답은 명시적 테스트 대역 사용 |
| 계정별 D1 권한 | PASS · 29개 | 실제 로컬 Pages Functions와 독립 D1에서 타 계정 접근·조회 키 업로드·과거 삭제·변조·동시 갱신 충돌·교차 Origin·인증 필드 주입 차단 |
| 연동 키 브라우저 | PASS · 84개 | Chromium·WebKit, 320·375·390·430·1440px 로그인·로그아웃·쿠키·계정 격리·새로고침 |
| NH 조회 브라우저 | PASS · 144개 | Chromium·WebKit, 320·390·1440px, 라이트·다크. 합성 응답으로 개인 메뉴 제한·정보 비저장·초기화·계정 전환을 확인했다 |
| 기존 공개 기록 | PASS | 기존 4거래·17판단 검산, 13개 보존 이슈 및 공개 JSON·CSV 불변. 최신 UI에서 기존 데이터를 PC·모바일로 표시했다 |
| 실제 NH 인증 재실행 | 미검증 | 이번 변경에서는 실제 키로 인증하거나 NH 서버에 요청하지 않았다. 기존 운영 토큰·프로세스를 변경하지 않았다 |
| 서로 다른 두 실제 NH 계좌·비영 보유·실물 모바일 | 미검증 | 합성 응답의 동시 계정 분리와 모바일 에뮬레이션까지 검증했다 |

공개 기록은 원본을 보존했으므로 운영 D1의 최신 기록 전체와 동일하다고 주장하지 않는다. 이번 검증에서 보안 검사를 통과하지 못한 기능을 추가하지 않았고, 결제·유료 전환·새 클라우드 리소스 생성은 하지 않았다.
