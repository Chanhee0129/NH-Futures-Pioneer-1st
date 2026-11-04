# Bluesky Jetstream 뉴스 공급원 실측

이 모듈은 `run.py`, NH 인증·주문, Qwen3-8B 및 LLM 프롬프트를 import하지 않는다.
공개 뉴스의 수신 가능성과 지연을 측정하는 독립 프로그램이다. 자동매매 입력이나 자동 사실 검증기가 아니다.

실측 보고서: [2026-11-03 결과](../results/bluesky_probe_20261103/REPORT.md).

## 구현 및 재현

작업 트리 루트에서 실행한다. Python 3.10+, `requirements-bluesky.txt`가 필요하다.
새 실행은 아래의 `bluesky_repeat`를 사용하지 않은 다른 폴더명으로 바꾼다.

```powershell
python -m pip install -r week03/requirements-bluesky.txt
python -m week03.src.retrieval.probe registry --out week03/results/bluesky_repeat/source_registry.csv
python -m week03.src.retrieval.probe connect --out week03/results/bluesky_repeat/connection_test.json
python -m week03.src.retrieval.probe run --registry week03/results/bluesky_repeat/source_registry.csv --seconds 600 --out week03/results/bluesky_repeat --private week03/runtime/bluesky_repeat
python -m week03.src.retrieval.article_audit --private week03/runtime/bluesky_repeat --out week03/results/bluesky_repeat --limit 20
python -m week03.src.retrieval.report --out week03/results/bluesky_repeat
python -m pytest week03/tests/test_bluesky_probe.py -q --basetemp=week03/runtime/bluesky_tests_new
```

`probe run`의 설정은 `config/bluesky_probe.yaml`이다. 600초 및 재연결2회가 기본값이다.
공식 v2 호스트만 허용하고 proxy=None, TLS 검증, 20초 ping/10초 timeout을 사용한다.
`collections=app.bsky.feed.post`, `kinds=commit`, 복수 `dids`, 정수 seq cursor를 사용한다.
구형 wantedCollections/time_us와 혼용하지 않는다. inclusive resume 중복은 DID/collection/rkey/rev/operation으로 제거한다.
OutdatedCursor/FutureCursor 공지를 받으면 완전한 수신 구간으로 판정하지 않는다.
프로세스 종료 후 다음 실행은 새 live tail이며 이전 중단 공백 복원을 주장하지 않는다.

원본 게시물 본문은 스트림별 관련 표본 최대20건만 `week03/runtime/`에 남긴다.
이 경로는 기존 .gitignore에 의해 제외된다. 공개 CSV에는 일반 이용자의 DID·본문·링크가 없다.
익명 sample ID는 실행별 랜덤 salt를 사용한다. 언론사의 공개 신원과 검토한 공식 기사 링크는 별도로 기록한다.
`received_posts.csv`는 익명 측정값이며 전체 스트림 본문 아카이브가 아니다.
재실행 시 기존 결과를 덮어쓰지 않는다. 강제 종료 중간 자료는 보장하지 않으므로 정상 600초 종료를 권장한다.

## 지연과 증거의 의미

- `post_created_at`: 클라이언트가 기록한 시각. 임의 지정, 과거 시각, clock skew 가능.
- `jetstream_time`: v2 payload.time 표시 시각. 통상 서버 목격 시각이지만 timestamp import로 덮어쓸 수 있다.
- `jetstream_time_us`: 위 표시 시각을 마이크로초 epoch로 정규화한 파생값. 원본 v2 필드가 아니다.
- `jetstream_witnessed_at`: 최종 클라이언트가 선택적으로 보존하는 v2 witnessedAt. 없으면 만들지 않는다.
- `local_received_at`: await recv 직후 파싱 전의 Windows UTC 시각.
- `original_news_published_at`: 원문 HTML의 명시적인 publication metadata. 수정시각을 대체 사용하지 않는다.
- `original_news_first_observed_at`: 우리 프로그램이 원문 HTTP 응답을 최초 확인한 시각.

작성→수신, 서버 표시→수신, 원문 발표→수신 차이를 각각 계산한다. 음수는 0으로 바꾸지 않는다.
음수·누락 개수를 공개하고 분포에서는 제외한다. 재연결/연결 이전 이벤트는 별도로 표시한다.
서버 시계와 PC 시계의 독립적인 오차 검증 없이는 매우 짧은 차이를 정확한 one-way latency라고 부르지 않는다.
두 구독의 같은 게시물은 두 번 관측될 수 있으므로 스트림 건수를 합산하지 않는다.

원문 검사는 공개 publisher allowlist 내 HTTPS만 조회하고 redirect마다 검증한다.
로그인, paywall, 접근 제한을 우회하지 않는다. 원문 HTML은 저장하지 않고 publication metadata와 content hash만 남긴다.
본문을 읽고 새 사건/의견/재보도 여부를 판단하는 수동 감사는 별도다. 소셜 계정의 신원이 확인되어도 모든 주장이 사실은 아니다.
현재 규칙은 영어 키워드 중심이며 다국어 recall은 검증하지 않았다.

## 이후 Evidence Store 인터페이스 제안

자동 연결은 구현하지 않았다. 추후 사람이 승인한 원문만 다음과 같이 내보낼 수 있다.

```json
{
  "evidence_id": "content-hash-plus-version",
  "source_url": "verified-original-article-url",
  "source_did": "verified-publisher-did",
  "published_at": "precise-original-publication-time",
  "received_at": "actual-first-original-document-receipt",
  "post_created_at": "social-post-client-time",
  "local_received_at": "social-post-receipt-time",
  "source_type": "news",
  "text": "reviewed-excerpt",
  "publication_verification": "publisher_metadata",
  "manual_newness_review": "required",
  "content_hash": "sha256",
  "topics": ["election", "iran_military", "oil_supply"]
}
```

`published_at <= received_at <= signal_decision_at`인 실제 수신 문서만 이후 PECO Shadow에 제공한다.
사후 원문 조회를 과거에 이미 존재한 근거로 소급하지 않는다. 뉴스가 Polymarket보다 빠른지는 별도 동시 수집 연구가 필요하다.

공식 근거: [Jetstream](https://bsky.network/docs/jetstream/),
[이벤트 스키마](https://github.com/bluesky-social/jetstream/blob/main/lexicons/network/bsky/jetstream/subscribeEvents.json),
[handle 검증](https://atproto.com/specs/handle).
