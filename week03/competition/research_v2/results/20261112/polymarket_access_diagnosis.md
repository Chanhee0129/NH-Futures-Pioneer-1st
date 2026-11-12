# Polymarket API 접근 진단 (2026-11-12 17:35 KST)

읽기 전용 진단만 했다. 네트워크·VPN 설정은 바꾸지 않았다. 공인 IP는 기록하지 않는다.

## 측정

| 확인 | 결과 |
| --- | --- |
| `polymarket.com/api/geoblock` (공식 국가 확인) | **HTTP 451**, 본문 `error code: 1026` — 국가 판정 결과를 받지 못함 |
| `polymarket.com/cdn-cgi/trace` (Cloudflare가 보는 위치) | `loc=KR`, `colo=ICN`, `warp=off`, `gateway=off` |
| `clob.polymarket.com/cdn-cgi/trace` | `loc=KR`, `colo=ICN` |
| `clob.polymarket.com/time` | HTTP 451, `Server: cloudflare`, `CF-RAY: a5943366b9263067-ICN`, `error code: 1026` |
| `data-api.polymarket.com/trades` | HTTP 451, `Server: cloudflare`, `CF-RAY: a59433678aba8c03-ICN`, `error code: 1026` |
| `gamma-api.polymarket.com/markets` | HTTP 200, `Server: istio-envoy`, `X-Cache: Hit from cloudfront` (AWS CloudFront, Cloudflare 아님) |
| User-Agent 변경(curl 기본 / Mozilla) | 결과 동일 (451) |
| IPv4 강제 | 451 / IPv6는 이 회선에서 연결 불가 |
| 활성 네트워크 | 이더넷 1개, 기본 경로가 국내 ISP 게이트웨이. VPN 터널 어댑터 없음, 시스템 프록시 없음 |
| VPN 프로그램 | ProtonVPN·OpenVPN GUI 프로세스는 떠 있으나 연결된 터널 없음 |

## 공식 문서 (docs.polymarket.com, Geographic Restrictions, 2026-11-12 조회)

- 완전 차단(OFAC): 이란, 시리아, 쿠바, 북한, 크림·도네츠크·루한스크.
- 한국(KR)은 "Close-Only on Frontend" 그룹이다. 웹사이트에서 신규 포지션 진입만 막히고, 문서는 **"the API itself is not restricted"** 라고 명시한다.

## 판단

1. **원인 1(출구 IP가 다른 국가) — 배제.** Cloudflare 자체 진단이 이 접속을 한국(KR), 인천 엣지(ICN)로 본다. VPN·프록시도 꺼져 있다.
2. **원인 2(API별 정책) — 일부만 맞다.** 차이는 API 종류가 아니라 앞단 CDN이다. Cloudflare를 거치는 Polymarket 호스트는 공식 국가 확인 엔드포인트와 웹사이트 본체까지 전부 451이다. AWS CloudFront를 거치는 Gamma만 통과한다.
3. **원인 3(Cloudflare 규칙) — 가장 유력.** Polymarket의 Cloudflare 설정이 이 접속에 451을 돌려준다. ISP 차단이라면 CF-RAY가 붙은 Cloudflare 응답이 오지 않는다.
4. **문서와 실제 동작이 다르다.** 문서상 한국에서 API는 제한이 없어야 하지만 실제로는 읽기 전용 엔드포인트까지 451이다. 이 결과만으로는 "한국 전체에 적용된 규칙(문서가 갱신되지 않음)"인지 "이 IP·ISP 대역에만 적용된 규칙"인지 가를 수 없다.
5. 앞선 보고에서 `error code: 1026`을 "Cloudflare 지역 차단 코드"라고 단정한 것은 근거가 부족했다. 1026은 표준으로 공개된 Cloudflare 오류 코드로 확인되지 않았다. 확인된 사실은 "Polymarket의 Cloudflare가 KR로 판정된 이 접속에 451을 반환한다"까지다.

## 가를 수 있는 방법

- **다른 국내 회선에서 같은 요청**(예: 다른 통신사 모바일 핫스팟): 거기서도 451이면 한국 전체 규칙, 200이면 이 IP·ISP 대역 규칙이다. 국내 회선이므로 제한 우회가 아니다.
- **Polymarket 지원팀 문의**: 위 CF-RAY 두 개와 시각을 주고 "문서상 KR은 API 무제한인데 읽기 전용 API가 451"이라고 묻는다.
- 해외 VPN으로 국가를 바꿔 접속하는 것은 권하지 않는다. 의도적인 제한이라면 이용약관상 우회에 해당할 수 있다.

## 지금 영향

Gamma 수집기(`research/gamma_collector.py`)는 CloudFront 경로라 영향 없이 계속 기록 중이다. CLOB 가격 이력이 열리기 전까지 선행성 검정은 자체 기록이 며칠 쌓인 뒤에만 가능하다.
