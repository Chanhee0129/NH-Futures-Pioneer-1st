# 개인 NH 모의계좌 조회

웹사이트의 **내 모의계좌 → NH 모의계좌**에서 NH App Key와 App Secret을 입력하고 **계좌 연결**을 누른다. 프로그램 설치가 필요 없다. 기존 **계좌 연동 키** 방식도 같은 화면에서 선택할 수 있다. QR의 기본 화면은 로그인 없는 Team 10 공개 포트폴리오다.

개인 화면에는 거래 성과만 제공한다. 관계 분석·투자 판단과 전략 비교·검증 메뉴를 숨기며, 개인 계좌에 전략 판단이나 Thesis를 만들어 넣지 않는다. 기존 연동 키의 서버 인증·쿠키·읽기/쓰기 권한은 변경하지 않았다.

## 실제 데이터와 표시 범위

| 표시 항목 | NH 모의 API 응답 |
|---|---|
| 누적 실현 손익 / 순손익 / 거래비용 | `/trade/v1/overseas/cumulative-pl`의 합계 행 `cls_pl_amt`, `net_pl_amt`, `fee` |
| 계좌 평가액 / 현재 미실현 손익 | `/trade/v1/overseas/deposit`의 `tot_acc_aset_wth_amt`, `pl_amt` — USD 환산 |
| 보유 포지션 | `/trade/v1/overseas/open-interest`의 실제 종목·방향·수량·평균가·평가손익 |
| 체결 내역 | `/trade/v1/overseas/order-history`, `inq_div=2`, 실제 `exec_qty > 0`인 행 |

누적 조회는 1970-01-01부터 조회일 KST까지 요청하며 NH가 반환한 합계 행을 그대로 사용한다. 상품 행과 합계 행을 중복 합산하지 않는다. 체결 조회는 NH가 해당 요청에 제공하는 범위다. 전체 과거 체결이 복원되었다고 주장하지 않는다. 연속 조회는 최대 10페이지·5,000행으로 제한하며 중단되면 완전한 합계로 표시하지 않는다.

자본 입출금, 전체 거래 경로가 확인되지 않아 개인 계좌 수익률·승률·MDD는 생성하지 않는다. 빈 값은 미확인이고 숫자 0과 구분한다. Team 10의 선별된 공개 거래 원장과 개인 계좌 전체 API 합계는 범위가 다르므로 서로 대체하지 않는다.

## 인증정보 및 계정 분리

- HTTPS POST `/api/nh/query`만 허용하며 동일 Origin·JSON 크기·허용 필드를 검증한다. URL 쿼리에 인증정보를 받지 않는다.
- 인증정보는 브라우저 입력 직후 비우고 서버 요청 처리 중에만 사용한다. D1·KV·파일·쿠키·localStorage·sessionStorage에 NH 키, 비밀, 토큰, 계좌 응답을 저장하지 않는다. 반환값은 허용한 금융 필드뿐이며 계좌번호·주문번호·토큰을 제거한다.
- 응답에는 `private, no-store`와 CDN 캐시 금지를 적용한다. 클라이언트는 `credentials: omit`으로 조회한다. 개인 계좌 응답은 현재 페이지 메모리에만 있으며 Team 전환·페이지 이동 시 폐기한다. 새로고침에는 재입력이 필요하다.
- NH 서버를 `apidemo.futures.co.kr:443`으로 고정한다. DEMO scope `S`만 허용한다. 인증과 네 가지 조회 경로 외에는 차단하며 주문·정정·취소 기능이 없다.
- Cloudflare 일반 fetch 인증 요청은 실제 검증에서 HTTP 520을 반환했다. 인증서 검증을 유지한 Cloudflare `connect` TLS / HTTP 1.1 방식으로 동일 NH 서버에 연결해 실제 인증 및 네 조회를 통과했다. 프록시 업체나 TLS 검증 우회는 사용하지 않는다. 520의 원인을 NH 결함으로 단정하지 않는다.
- 토큰을 저장하거나 응답에 돌려주지 않는다. 기존 엔진과 토큰을 공유할 가능성 때문에 임의 revoke도 호출하지 않는다. 엔진 설정·토큰 파일은 수정하지 않는다.
- 서버에는 입력·NH 원문·오류 본문을 기록하는 로그 코드가 없다. 오류 응답은 고정 코드뿐이다. D1에는 일별 IP 해시 기반 요청 횟수만 기록하며 이전 날짜의 해당 제한 기록을 제거한다. IP별 일 60회 제한이다.
- 유료 서비스를 추가하거나 결제 설정을 변경하지 않았다. Pages Functions는 Workers Free, D1은 기존 무료 데이터베이스를 사용한다. 무료 한도 초과 시 기능 이용이 제한될 수 있다.

## 검증

```powershell
node public_futures/tests/test_nh.mjs
python public_futures/personal/verify_nh_live.py https://semantic-alpha-personal-check.pages.dev
```

실계좌용 키가 아닌 본인의 모의계좌 키를 숨김 프롬프트에 입력한다. 키를 명령줄·파일·Git에 남기지 않는다. 라이브 검증은 서버 응답을 독립 PC → NH 응답과 대조하고 고정된 상태·개수·PASS 정보만 저장한다. 실제 계좌 값이나 인증정보는 검증 보고서에 넣지 않는다.

2026-12-10 검증 범위: 실제 모의계좌 한 개, Chromium 및 WebKit의 실제 서버 조회, 320·390·1440px 및 양쪽 테마 화면, 누적 값·보유 수·체결 가격/수량 대조, 인증 거부·교차 Origin·임의 호스트·주문 경로 차단. 비영(非零) 보유 포지션 및 서로 다른 두 실제 모의계좌 동시 조회는 실제 계좌 자료가 없어 미검증이며 관련 변환·격리 경계는 자동 테스트로 확인한다. 물리 iPhone 기기 검증은 수행하지 않았다.

기준 문서: [NH 공식 API 목록](https://github.com/NHFutures/Rest-Api-SDK/blob/main/docs/API.md), [Cloudflare TLS 연결](https://developers.cloudflare.com/workers/runtime-apis/tcp-sockets/), [Workers 무료 범위](https://developers.cloudflare.com/workers/platform/pricing/), [D1 무료 범위](https://developers.cloudflare.com/d1/platform/pricing/).
