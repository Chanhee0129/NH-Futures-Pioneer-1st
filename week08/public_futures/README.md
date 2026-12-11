# Semantic Alpha 공개 관계 분석·투자 판단

기존 `nh_3day` 운영 시스템과 별도로 만든 Cloudflare Pages·Functions·D1 조회 서비스다. 실행 엔진, 주문 함수, v5.1 전략을 가져오거나 변경하지 않는다. **정적 공개 자료는 `dist/`, 서버는 `functions/`·`lib/`다. 운영 `runtime/`, 인증정보, 계좌 원본은 배포하지 않는다.**

## 구조

```text
운영 원장 / 최초 판단 / 기존 보고서 (읽기만)
  → export_public.py: 명시적으로 허용한 필드 + 검수된 LLM 요약
  → validate_public.py: 스키마·파일 목록·인증정보 검사
  → dist/: HTML + CSS + JavaScript + 공개 JSON/CSV
  → Pages 정적 CDN + 인증된 Functions / D1 읽기 모델
  → 방문자 브라우저에서 날짜·상품·근거·차트 조회
```

브라우저는 거래 엔진에 주문을 요청하지 않는다. Team 10은 로그인 없이 공개하고, 개인 기록은 계정별 인증으로 분리한다. NH 직접 조회는 모의 서버의 허용된 조회 경로만 사용한다. [개인 조회 보안](NH_PERSONAL.md) · [기록 동기화](PERSONAL_SYNC.md). 운영 PC가 꺼져도 마지막 게시 기록을 조회하며 새 기록 게시에는 운영 PC와 인터넷이 필요하다.

## 데이터와 성과

- 실제로 확인된 NH **모의계좌** 체결 4건, 진입·청산 8개 지점을 읽는다. 모의와 실계좌 성과를 구분한다.
- `FILLED / ENTRY`와 `EXIT_FILLED`만 거래로 만든다. 접수 미확정·접수 승인·전송 실패는 체결이 아니다.
- 최초 판단과 실제 거래를 분리하며, 12월 8일 운영자 시간 예외를 표시한다.
- 시각은 원장의 체결 **확인** 시각이다. 거래소 최초 체결 시각으로 표시하지 않는다.
- 수수료는 양쪽 날짜·가격·자산·총손익이 맞는 기존 대조 보고서에서만 보완한다. 미확인 마지막 청산 수수료를 추정하지 않는다.
- 순수익률은 공개 비교 기준 $100,000 대비 비용 후 실현손익으로 계산한다. 실계좌 잔고나 계좌 전체 수익률이 아니다. 공개 기준값은 화면에 표시한다.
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

설정은 [wrangler.example.jsonc](wrangler.example.jsonc)를 Git 제외 `wrangler.jsonc`로 복사하고 본인의 D1 binding을 지정한다. `TEAM_ACCOUNT_ID`는 공개할 계정 하나만 지정하며 빈 값이면 정적 공개 기록으로 복귀한다. [schema.sql](personal/schema.sql)은 구조만 포함한다. 실제 D1 ID·계정 키는 제출하지 않는다.

로컬 서버 검증(현재 위치 `public_futures`, 운영 D1에 연결하지 않음):

```powershell
npm ci
Copy-Item wrangler.example.jsonc wrangler.jsonc
node node_modules/wrangler/bin/wrangler.js d1 execute DB --local --file personal/schema.sql --persist-to .state
node node_modules/wrangler/bin/wrangler.js pages dev dist --ip 127.0.0.1 --port 8814 --local-protocol https --persist-to .state
```

배포는 별도 소유자 승인과 Cloudflare 권한이 있을 때 `python publish.py`로 수행한다. 이번 main 통합에서는 배포·예약 등록을 실행하지 않았다. 기존 URL과 QR은 보존했다.

## 자동 동기화

12/11 운영 [Observer](../operations/README.md)는 **35초**, 공개 웹 조회는 **45초**, 일반 개인 기록 업로더는 **120초** 주기다. 기록 전송은 재배포가 아닌 인증된 Functions·D1 갱신이다. 변경이 없으면 업로드하지 않고, 확정 과거 기록 변경은 거절한다. `RegisterSync.ps1`의 별도 2분 예약은 기존 방식이며 Observer와 중복 등록하지 않는다.

Team 전용 쓰기 키는 Git 제외 `private/team_connection.json`에 [빈 예시](team_connection.example.json) 형식으로 보관한다. 일반 사용자는 `python ../run.py --personal`로 본인 엔진의 저장 기록만 동기화한다. NH 키는 업로더가 읽거나 전송하지 않는다. 실제 NH 직접 조회는 별도 HTTPS 일회 요청이며 자동 재인증하지 않는다.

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

관계 분석·투자 판단과 전략 연구는 서로 다른 핵심 지표와 콘텐츠 순서를 사용한다. 관리자 실행·재판단 등 검증 정보는 접힌 상세에 보존한다. 전체 후보와 중요도 표현의 실제 수치·한계는 [NETWORK_DESIGN.md](NETWORK_DESIGN.md)에 명시했다.

```powershell
python -X utf8 -B public_futures/audit_network.py
python -X utf8 -B public_futures/browser_network.py
```
# 거래 성과·운영과 운영 장애

거래 성과·운영은 실제 모의체결의 KST 청산일별 순손익·월별 캘린더·기준자본 수익률·청산 시점 MDD를 제공합니다. 미확인 비용은 0으로 채우지 않습니다. 운영 장애와 별도 API 검증 제보는 분리하며 원본 로그를 공개하지 않습니다. [계산·분류·화면 검증 기준](PERFORMANCE_DESIGN.md)을 참고하세요.

모바일 관계망은 좌우 3열을 유지합니다. 기본 보기에서 MES·ZT 각 6개 실제 후보를 노드로 펼치며 `candidates=1`로 공유합니다. `incidents_public.py`, `incident_reports.json`은 공개 데이터 생성에 필요합니다. 공유 미리보기 PNG를 포함해 배포 대상은 `dist/`의 정적 파일 9개입니다.

추가 검증: `node tests/test_performance.mjs`, `python -m unittest discover -s tests`, `python browser_performance.py`. 원본 로컬 증빙이 있는 환경에서는 `python audit_performance.py`로 대조합니다.



## 메뉴와 전체 후보 탐색

Semantic Alpha / EVENT-DRIVEN FUTURES RESEARCH. **관계 분석·투자 판단(Trading Intelligence)**, **전략 연구(Strategy)**, **거래 성과·운영(Performance & Operations)**의 세 메뉴를 PC·모바일에 공통 적용한다. 기본 그래프는 실제 사전 검사 188개 이벤트를 펼칠 수 있는 묶음, 관계 후보 12개와 선물 MES·ZT를 보여준다. 저장되지 않은 관계·상품·점수는 만들지 않는다. 비용 후 성과와 운영 장애의 계산·분류 기준은 [PERFORMANCE_DESIGN.md](PERFORMANCE_DESIGN.md)를 참고한다.


## 주소 이전·공유 미리보기·QR

공식 주소: https://semantic-alpha.pages.dev/ . site.json이 새 게시 대상이며 기존 동기화 작업은 같은 publish.py를 통해 새 프로젝트를 갱신한다. 이전 futures-alpha-graph-team10.pages.dev 프로젝트는 삭제하지 않고 redirect/_redirects로 모든 경로를 새 주소에 301 연결한다. 날짜·상품·판단 스냅샷·성과 필터 쿼리를 유지한다.

공유 미리보기는 정적 Open Graph/Twitter 태그와 social-preview.png(1200×630)를 사용한다. 원본은 brand/social-preview.html이며 generate_preview.py는 선택적 이미지 제작 도구다. 일반 조회·동기화에 브라우저 설치가 필요하지 않다. 새 QR은 qr/Semantic_Alpha_QR.png 및 SVG다. 기존 발표 QR도 리디렉션을 통해 연결된다. verify_migration.py에서 경로·쿼리·공유 메타데이터를 검사한다.

## Team 10 통합 운영 기록

공개 화면은 `GET /api/personal/team`에서 기존 v3 기록과 같은 리비전의 최신 합산 평가를 읽는다. 체결의 `strategy_id`는 `TRADE` 또는 `MIDPOINT`다. 과거 판단의 ID와 각 시점의 네트워크 링크는 변경하지 않는다. 실현손익은 KST 청산일에만 반영하고 현재 평가는 분리한다. 모의운영 기록과 가상 성과를 합산하지 않는다.

## Windows 공통 수집기

운영 PC의 동일한 Windows 사용자 계정에서 여러 채팅과 작업 폴더가 하나의 읽기 전용 작업을 공유한다. 현재 등록 작업 이름은 `SemanticAlpha-Midpoint-ReadOnlySync`다. 이름은 이전 설치에서 유지했다. 프로그램과 비공개 설정은 `%LOCALAPPDATA%\SemanticAlpha\collector`에 있고 원장은 등록된 경로에 남는다.

```powershell
$c = Join-Path $env:LOCALAPPDATA 'SemanticAlpha\collector\app\collector.py'
python -B $c status
python -B $c check
```

`status`는 마지막 처리 시각과 오류, 원장 수, 리비전, 미귀속 이벤트 수를 보여 준다. `check`는 임시 상태에서 실제 공개 데이터를 조회해 병합을 검증한다. 두 명령은 NH에 로그인하거나 주문하거나 D1에 기록하지 않는다. 최신 run.py의 demo worker 시작 시 기본 캡슐의 Team 모의계좌 검증이 완료돼 있으면 설치된 수집기에 등록을 시도한다. 일반 분석·재생·개인 계좌 모드는 공개하지 않는다.

새 실행기, 별도 작업 폴더, 이전 버전은 아래 명령으로 원장을 한 번 등록한다. PowerShell 변수에는 실제 운영 경로와 최초 공개일(KST)을 지정한다. 기존에 등록한 같은 경로로 실행할 때는 반복하지 않는다.

```powershell
python -B $c register --source "$source" --freeze "$freeze" --since "$firstDate"
python -B $c check
```

- `--source`는 검증된 NH 모의 캡슐이다. `--since`는 YYYY-MM-DD다. 생략하면 runtime/operation_public.json의 첫 거래일을 사용한다. 기존 체결가 방식은 --freeze를 생략해도 된다. 중간값 방식은 선택 시점의 동결 폴더를 지정한다.
- 공개 입력은 runtime/ledger.sqlite3의 events, intents, positions, broker_account와 runtime/signals, signal_attempts, admin_signals, 동결 manifest 및 ranks다. 신규 계약과 관계의 동결 해시와 관측 시각이 일치해야 하며 같은 날짜에 한 원장의 전략이 모호하면 합산을 중지한다. 별도 등록 원장은 동일한 모의계좌 식별값과 검증된 S 범위가 필요하다.
- NH 수동 거래는 **등록된 프로세스가 실제 주문 내역을 조회해 private/transport_audit.sqlite3에 남긴 범위**만 감지한다. 종목·주문일·주문번호가 등록된 전략과 일치하지 않는 MES·ZT 접수와 누적 체결은 전체 전략 운영 이력에 NH 전략 미귀속으로 보인다. 수동 주문과 다른 프로그램의 주문은 구별할 수 없다. 자동 포지션 편입, 청산, 전략 성과, 가설 및 매매 신호를 생성하지 않는다. 미귀속 이벤트 수와 주문 수는 다르다. 계좌 불일치나 평가 갱신 지연이 있으면 자동매매를 추가 시작하지 말고 원장을 대조한다.
- NH 조회 프로세스가 멈추면 계좌의 새 활동을 독립 조회하지 않는다. 다른 PC, 다른 사용자, 이전되지 않은 경로, 신규 스키마나 모르는 이벤트 코드는 자동 감지 대상이 아니다. 최신 main을 내려받아도 이미 동결한 실행 파일이 바뀌지 않는다.
- 최초 설치 또는 수집기 버전 교체는 week08/public_futures에서 `python -B collector.py install --source "$source" --private "$teamState" --freeze "$freeze" --since "$firstDate"`로 한다. 기존 Team 발행 설정과 검증된 원장이 있는 지정 운영 PC에서만 사용한다. 설치는 예약 작업을 만들지 않는다. 운영자가 로그인한 동안 한 작업만 `python -B $c watch`를 실행한다. 이 PC에는 이미 등록돼 있다. 코드를 수정하지 않고 등록 경로를 추가할 수 있다.

- 실행 중인 서비스는 35초마다 원장, 판단, 사전 점검과 NH 감사 이벤트를 확인한다. 공개 브라우저는 화면이 보이는 동안 45초마다 갱신한다. 정적 파일은 연결 장애 시 사용하는 마지막 배포본이다.
- 운영 캡슐의 `runtime/operation_public.json`에 있는 첫 진입일 이전의 복사 거래는 제외한다. 새 중간값 판단은 `freeze`가 가리키는 SHA-256과 일치하는 manifest 및 ranks 파일을 읽는다. 동결본이 여러 개면 동결 폴더 아래 해시 이름의 디렉터리에 각각 보존한다. 기존 체결가 신호는 운영 캡슐의 frozen을 사용한다. 새 계약을 같은 원장에 기록하면 월물별 코드 수정은 필요 없다. 다른 운영 캡슐로 옮기면 관찰 경로도 바꾼다.
- 주문 미확정, 오류 및 재시도와 체결을 분리한다. 정상 관망과 정기 거래 중단은 장애로 집계하지 않는다. 감사 원본은 전송하지 않으며, 공개 허용 목록의 유형·시각·대상·상태만 전송한다. 원인이나 복구 근거가 없으면 미확인으로 유지한다.
- 시세와 종목별 평가는 운영 PC의 비공개 NH-view.json에만 쓴다. 해당 파일은 공개 저장소 및 배포 대상에서 제외한다. 한 종목만 보유한 경우 역산을 막기 위해 공개 합산 평가를 비운다.
- 동기화 상태는 비공개 폴더의 portfolio-health.json에서 확인한다. PC 또는 네트워크가 중단되면 마지막 기록만 남는다. 새 이벤트 형식은 허용 목록 검토가 필요하며, 전체 공개 기록은 기존 API 요청 한도(1,900,000바이트) 내에서 관리한다.

## Strategy 연구 공간

공식 사이트의 전략 연구 → 관리자 편집에서 별도 연구 키 파일을 선택하거나 키를 입력한다. NH 인증정보나 Team 쓰기 키가 아니다. 키는 브라우저 메모리에만 유지되며 편집 종료·메뉴 전환·새로고침 후 재인증한다. 서버는 lib/research-verifier.js의 SHA-256 검증값과 대조한다. 분실·유출 시 새 256비트 난수의 검증값으로 교체해 배포한다. 원문은 Git과 정적 번들 밖에 보관한다.

페이지를 생성하면 초안으로 시작한다. 이름, 설명, 태그와 상태를 입력하고 하위 페이지, 표, 수식 텍스트, 코드, 이미지, 링크, 결과 및 그래프 블록을 추가한다. 그래프는 첫 열의 이름과 둘째 열의 숫자를 사용한다. Markdown은 제목·글머리·코드·본문 중심으로 가져오며 CSV와 탭 구분 표도 지원한다. 페이지당 JSON 850,000바이트, 표 500행 50열, 블록 250개 이내다. 이미지에는 인증정보와 공개 제한 시세를 넣지 않는다.

편집을 멈춘 뒤 약 0.85초 후 버전이 추가된다. 공개 상태에서 자동 저장한 변경은 즉시 공개된다. 하위 페이지의 공개 상태는 독립적이다. 보관·삭제는 공개 목록에서 제외하며 D1 이력은 남긴다. 최근 100개 수정본에서 복원하면 초안이 된다. 다른 기기에서 먼저 저장한 경우 현재 편집 내용을 복사한 후 새로고침한다. migrate_research.py는 검증된 과거 비교 자료를 한 번만 가져오고 편집본은 덮어쓰지 않는다.

### 운영 데이터 연결

운영 기록은 기존 등록된 모의계좌 수집기가 읽는다. 연구 페이지의 전략 ID와 버전은 판단·성과 조회용이다. 버전을 비워 두면 같은 ID의 전체 버전을 조회한다. 기존 기록의 버전이 불명확하면 특정 버전의 성과에 귀속하지 않는다.

새 방법론의 실행기는 기존 runtime/signals, signal_attempts 또는 admin_signals에 strategy_id, strategy_version, date, cutoff, completed_at이 있는 신호를 남긴다. 신호를 쓰기 전 runtime/public_v3/<digest(signal)>.json에 공개용 history 객체, network 객체 또는 null, explanations 배열 세 필드를 원자적으로 저장한다. digest는 export_public.digest이다. 각 객체의 필드 목록은 lib/shapes.json 및 validate_public.py에 있다. history에는 strategy_id와 strategy_version을 추가하고 source_hash, 동결 시각, 판단 시각, 관계 및 선정 ID를 원본과 일치시킨다. 신호마다 영구적으로 고유한 ID를 사용한다. 공개 대상만 투영하고 원시 응답, 비밀, 사용자 정보, 호가를 포함하지 않는다.

기존 등록·계좌 검증과 체결 원장을 유지한다. 자산 코드는 영문 대문자와 숫자 1~12자, 월물은 자산 코드와 선물 월 코드 및 연도 두 자리다. 같은 원장에서 같은 날 같은 상품을 여러 전략으로 거래하는 등 체결 귀속이 모호하면 게시를 중단한다. 새 형식은 테스트 후 등록한다. 기존 v3 관계 모델과 NH 모의체결 형식 안에서는 프론트엔드 변경과 재배포가 필요 없다. 임의의 독립 프로그램이나 지원되지 않는 새 기록 형식을 자동 해석하지 않는다.

### 거래비용

fee_reconciliation.py는 정산된 원장과 보고서를 우선하고, 동일 영업일의 단독 체결과 전후 USD 예탁 누적 수수료 차액을 대조한다. 불명확할 때는 NH 상품 마스터와 [공식 온라인 수수료표](https://www.futures.co.kr/content/Getcontent.do?content=3000167)를 대조한다. 요율 조회에 requests 및 beautifulsoup4가 필요하다. 조회일 기준 추정액은 estimated_fees_usd에만 보관하고 확인 후 교체한다. 매칭이 안 되면 비용 전 합계와 확인분을 구분한다. 기존 performance.return_pct는 호환용 비용 전 수익률이다. 화면 순수익률은 청산 비용 반영액으로 계산한다.
