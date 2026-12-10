# Semantic Alpha 공개 관계 분석·투자 판단

기존 `nh_3day` 운영 시스템과 별도로 만든 Cloudflare Pages용 정적 사이트다. 실행 엔진, 주문 함수, v5.1 전략을 가져오거나 변경하지 않는다. **배포 대상은 `dist/` 정적·배포 설정 파일과 `functions/`의 Pages Functions다. 저장소 전체와 운영 `runtime/`는 업로드하지 않는다.**

## 구조

```text
운영 원장 / 최초 판단 / 기존 보고서 (읽기만)
  → export_public.py: 허용 필드 + 저장된 판단의 규칙 기반 설명
  → validate_public.py: 스키마·파일 목록·인증정보 검사
  → dist/: HTML + CSS + JavaScript + 공개 JSON/CSV
  → Cloudflare Pages 정적 보존본 + Functions / D1 자동 동기화
  → 방문자 브라우저에서 날짜·상품·근거·차트 조회
```

공개 브라우저는 로컬 FastAPI 서버에 연결하지 않는다. 개인 NH 모의계좌 직접 조회는 별도 Pages Function을 통해 인증과 읽기 전용 API만 호출한다. Pages Functions와 D1은 인증된 개인 기록과 고정 Team 10 공개본을 제공한다. KV·R2·외부 폰트·분석 SDK는 사용하지 않는다. 로그인이나 앱 설치 없이 조회한다. 운영 PC 종료 중에는 마지막 업로드된 파일이 계속 제공된다. 새로운 기록의 동기화에는 운영 PC 전원·인터넷·Windows 로그인이 필요하다.

## 데이터와 성과

- 실제로 확인된 NH **모의계좌** 체결 4건, 진입·청산 8개 지점을 읽는다. 모의와 실계좌 성과를 구분한다.
- `FILLED / ENTRY`와 `EXIT_FILLED`만 거래로 만든다. 접수 미확정·접수 승인·전송 실패는 체결이 아니다.
- 최초 판단과 실제 거래를 분리하며, 12월 8일 운영자 시간 예외를 표시한다.
- 시각은 원장의 체결 **확인** 시각이다. 거래소 최초 체결 시각으로 표시하지 않는다.
- 수수료는 양쪽 날짜·가격·자산·총손익이 맞는 기존 대조 보고서에서만 보완한다. 미확인 마지막 청산 수수료를 추정하지 않는다.
- 수익률은 기존 보고서와 같은 공개 비교 기준 $100,000 대비 비용 전 실현손익이다. 실계좌 잔고나 계좌 전체 수익률이 아니다. 공개 기준값은 화면에 표시한다.
- 과거 날짜를 선택하면 그 날짜 이후의 청산·손익이 화면에 나타나지 않는다.
- 원시 호가·분봉·Kalshi 확률·계약 문구는 공개하지 않는다. 가격 차트는 프로젝트 체결 지점만 연결한다. 점선은 시장 가격을 보간한 것이 아니다.
- LLM 요약 12개는 기존 응답에 대한 검수된 한국어 요약이다. 원응답 해시가 달라지거나 미검수 관계이면 경제 근거를 미확인으로 표시하며 과거 스냅샷은 보존한다. 새 LLM 호출이나 비용은 발생하지 않는다.

## 빌드와 검사

저장소 루트 PowerShell에서:

```powershell
python -X utf8 -B public_futures/export_public.py
python -X utf8 -B -m unittest discover -s public_futures/tests -v
python -X utf8 -B public_futures/audit_source.py
python -X utf8 -B public_futures/browser_verify.py
```

브라우저 검사는 Edge/Chromium과 WebKit의 320·360·375·390·430·768·1440px 화면에서 날짜·상품·관계·펼침·차트·오프라인 유지·가로 넘침을 검사한다. `artifacts/`에 스크린샷과 검사 JSON을 저장한다. WebKit은 Safari 계열 엔진의 자동화 검사이며 실제 iPhone/Safari 하드웨어 테스트를 의미하지 않는다. 동시성 검사는 20개 병렬 연결로 40개 정적 요청을 확인하는 제한된 확인이며 최대 수용 인원 보증은 아니다.

## 무료 배포

먼저 Cloudflare 무료 계정 생성·이메일 인증·Wrangler OAuth 연결이 필요하다. 카드·유료 도메인·유료 플랜·자동충전은 설정하지 않는다. `site.json`의 공식 프로젝트는 `semantic-alpha`, 주소는 https://semantic-alpha.pages.dev/ 이다. 기존 프로젝트는 삭제하지 않고 경로·쿼리를 보존하는 리디렉션으로 유지한다.

```powershell
# 사용자 브라우저에서 직접 계정 연결. 비밀번호·API 토큰을 파일/채팅에 붙이지 않는다.
node public_futures/node_modules/wrangler/bin/wrangler.js login --scopes account:read user:read pages:write --use-keyring
# 최초 한 번 프로젝트 생성 및 배포
python -X utf8 -B public_futures/publish.py --create
# 다음부터 변경이 있을 때만 배포
python -X utf8 -B public_futures/publish.py
# 확인된 영구 HTTPS 주소로만 QR 생성
node public_futures/generate_qr.mjs
```

`publish.py`는 공개 파일만 배포하고 HTTPS로 다시 내려받아 6개 파일의 바이트 일치와 CSP를 검사한다. 성공 상태와 주소는 `private/deployment.json`에 저장한다. 실패하면 이전 Cloudflare 배포를 건드리지 않는다. QR코드는 이 검증 기록이 있을 때만 생성한다. PNG는 약 3,200px 이상, SVG는 벡터이고 H 오류정정·4모듈 여백을 사용한다.

## 자동 동기화

최초 외부 배포 검증을 마친 뒤:

```powershell
powershell.exe -NoProfile -File public_futures/RegisterSync.ps1
```

`FuturesAlphaGraph-PublicPages-Sync`라는 새 작업만 등록한다. 2분마다 및 로그인 때 실행한다. 기존 E2A/NH 예약은 읽거나 수정하지 않는다. 변경이 없으면 배포를 건너뛰고, 정적 코드 배포는 하루 14회·최근 31일 450회 상한에서 중단한다. D1을 연결한 데이터 동기화는 Pages 재배포 없이 갱신한다. 무료 계정의 다른 프로젝트 사용량까지 통제하는 것은 아니다. 유료 자동 전환·결제 기능은 구현하지 않았다.

작업 로그는 `private/sync.log`, 오류 요약은 `private/last_sync_status.json`이다. OAuth가 만료·취소되면 로컬에서 다시 로그인한다. 연결 복구 전에도 기존 공개 기록은 계속 남는다.

## 배포 전에 확인할 증거

- `artifacts/source_audit.json`: 거래·신호·CSV 대조 및 운영 소스 불변
- `artifacts/browser_local.json`: 로컬 공개 파일의 브라우저 검증
- `artifacts/browser_external.json`: 실제 Pages 주소의 브라우저 검증 (배포 후 생성)
- `private/deployment.json`: 실제 영구 URL 및 내려받은 파일 일치
- `artifacts/QR_METADATA.json`: 확정 URL, PNG 크기, 오류정정
- `private/scheduler_verification.json`: 별도 동기화 작업 등록 증거
- [시장 데이터 공개 범위 검토](MARKET_DATA_REVIEW.md)

외부 배포 증거 파일이 없으면 사이트 구현 완료와 실제 배포 완료를 구분해야 한다.

## 과거 판단 복원 및 입력 설정

`history_public.py`는 최초·재판단·관리자 실행 전 판단 17개를 원본 해시에 연결한다. 공개 `archive/history.json`은 기존 판단을 보존하고 새 날짜를 추가한다. 기본 화면은 해당 상품의 실제 진입 직전 마지막 저장 판단을 표시한다. 체결이 없으면 마지막 저장 판단을 표시하고, 최초 판단은 시각 선택으로 구분한다. 12/8은 기본 매도, 08:30 최초 기록만 판단 불가이다. 최초 관망 유지 정책은 원래 근거 시각과 이후 재수집 시각을 구분한다.

새 PC에서는 환경변수 `FAG_SOURCE_DIR`와 선택적 `FAG_REPORT_FILE`, 또는 Git 제외 `private/source_config.json`의 `source`, `report`에 자신의 로컬 원장 경로를 지정한다. 다른 주차나 기존 PC 경로로 자동 대체하지 않는다. 공개 파일만 조회할 때는 이 설정이 필요 없다. 표준 라이브러리 외에 브라우저 검사에는 Playwright, 배포·QR 생성에는 `npm ci`로 설치한 도구가 필요하다.

## 전체 후보 네트워크와 화면 구성

schema 3의 `networks`는 실제 후보 탐색 범위, 익명 계약 노드, 시차 검정 상태와 저장된 순위·LLM 점수만 제공한다. `network_public.py`에서 운영 동결 후보와 일치하는 기존 연구 파일을 읽으며, 선택적 `FAG_RESEARCH_GRAPH_DIR` 또는 비공개 설정의 `research_graph`로 경로를 지정한다. 후보 해시가 맞지 않으면 해당 상위 연구를 사용하지 않고 운영 동결 범위만 표시한다.

관계 분석·투자 판단와 전략 비교는 서로 다른 핵심 지표와 콘텐츠 순서를 사용한다. 관리자 실행·재판단 등 검증 정보는 접힌 상세에 보존한다. 전체 후보와 중요도 표현의 실제 수치·한계는 [NETWORK_DESIGN.md](NETWORK_DESIGN.md)에 명시했다.

```powershell
python -X utf8 -B public_futures/audit_network.py
python -X utf8 -B public_futures/browser_network.py
```
# 거래 성과·운영과 운영 장애

거래 성과·운영은 실제 모의체결의 KST 청산일별 순손익·월별 캘린더·기준자본 수익률·청산 시점 MDD를 제공합니다. 미확인 비용은 0으로 채우지 않습니다. 운영 장애와 별도 API 검증 제보는 분리하며 원본 로그를 공개하지 않습니다. [계산·분류·화면 검증 기준](PERFORMANCE_DESIGN.md)을 참고하세요.

모바일 관계망은 좌우 3열을 유지합니다. 기본 보기에서 MES·ZT 각 6개 실제 후보를 노드로 펼치며 `candidates=1`로 공유합니다. `incidents_public.py`, `incident_reports.json`은 공개 데이터 생성에 필요합니다. 공유 미리보기 PNG를 포함해 배포 대상은 `dist/`의 정적 파일 15개입니다.

추가 검증: `node tests/test_performance.mjs`, `python -m unittest discover -s tests`, `python browser_performance.py`. 원본 로컬 증빙이 있는 환경에서는 `python audit_performance.py`로 대조합니다.



## 메뉴와 전체 후보 탐색

Semantic Alpha / EVENT-DRIVEN FUTURES RESEARCH. **관계 분석·투자 판단(Trading Intelligence)**, **전략 비교·검증(Strategy Analysis)**, **거래 성과·운영(Performance & Operations)**의 세 메뉴를 PC·모바일에 공통 적용한다. 기본 그래프는 실제 사전 검사 188개 이벤트를 펼칠 수 있는 묶음, 관계 후보 12개와 선물 MES·ZT를 보여준다. 저장되지 않은 관계·상품·점수는 만들지 않는다. 비용 후 성과와 운영 장애의 계산·분류 기준은 [PERFORMANCE_DESIGN.md](PERFORMANCE_DESIGN.md)를 참고한다.


## 주소 이전·공유 미리보기·QR

공식 주소: https://semantic-alpha.pages.dev/ . site.json이 새 게시 대상이며 기존 동기화 작업은 sync.py → team_sync.py를 통해 고정 Team 계정의 D1 자료를 갱신한다. 웹 코드 배포는 publish.py로 분리한다. 이전 futures-alpha-graph-team10.pages.dev 프로젝트는 삭제하지 않고 redirect/_redirects로 모든 경로를 새 주소에 301 연결한다. 날짜·상품·판단 스냅샷·성과 필터 쿼리를 유지한다.

공유 미리보기는 정적 Open Graph/Twitter 태그와 social-preview.png(1200×630)를 사용한다. 원본은 brand/social-preview.html이며 generate_preview.py는 선택적 이미지 제작 도구다. 일반 조회·동기화에 브라우저 설치가 필요하지 않다. 새 QR은 qr/Semantic_Alpha_QR.png 및 SVG다. 기존 발표 QR도 리디렉션을 통해 연결된다. verify_migration.py에서 경로·쿼리·공유 메타데이터를 검사한다.

## 개인 계좌와 지속 동기화

[인증·계정 격리·실행 범위·검증 안내](PERSONAL_SYNC.md). NH 키만 등록하면 새 거래가 시작되는 프로그램이 아니다. 기존 엔진이 저장하는 원장을 독립 프로세스가 동기화하며, 원래 거래 일정과 전략은 유지한다. 개인 연결 키·원본 LLM 요청/응답은 private/에만 저장하고 Git·정적 파일에서 제외한다.


## 화면 접근성·날짜 조회

상단 일체형 스위치 트랙 안에 해(왼쪽)·달(오른쪽)을 배치하며, 노브는 현재 테마의 아이콘 아래로 이동한다. 활성 아이콘은 선명하게 표시하고 브라우저에 테마 선호를 보존한다. 44px 터치 영역, 키보드 조작과 모션 감소 설정을 지원한다. 라이트 모드의 텍스트는 #14243A / #475569, 활성 메뉴 #174A7E, 수익·매수 #C62828, 손실·매도 #2458B3이다. `personal/contrast_audit.py`가 실제 렌더링한 텍스트와 SVG 노드의 대비를 계산한다. 날짜는 YYYY-MM-DD 또는 8자리 직접 입력, 부분 검색, 기록 날짜가 강조된 캘린더로 선택한다. 기록이 없는 날짜를 임의로 만들지 않는다.


## 개인 포트폴리오 연결

웹 화면은 개인 포트폴리오에서 **NH 모의계좌**와 **계좌 연동 키**를 선택한다. NH App Key·Secret 직접 조회는 설치 없이 동작하며 [인증·조회 범위와 검증](NH_PERSONAL.md)을 참고한다. NH 키는 전용 NH 입력란에서만 받으며 계좌 연동 키 입력란과 구분한다.

아래는 기존 저장 기록 동기화 방식의 기술 절차다. 개인 화면은 거래 성과만 제공한다.

1. week08의 `.env.example`을 `.env`로 복사한다.
2. `SEMANTIC_ALPHA_MODE=personal`, `FAG_SOURCE_DIR=본인 엔진의 nh_3day 경로`를 지정한다. NH 인증정보는 본인의 기존 엔진 설정에만 둔다.
3. `python run.py`를 실행한다. 이 명령은 저장된 운영 기록을 동기화하며 새 주문을 시작하지 않는다.
4. `public_futures/private/personal/view-link.txt`의 본인 전용 연결 주소를 열거나, 같은 개인 연결 설정의 조회 키를 웹의 ‘계좌 연동 키’에 입력한다. 키와 연결 주소를 공유하거나 Git에 커밋하지 않는다.

키가 아닌 엔진·스크립트·파일 경로 안내는 연결 화면에 표시하지 않는다. 입력 형식 검증·인증 요청·쿠키·권한 분리 로직은 그대로 유지한다.
