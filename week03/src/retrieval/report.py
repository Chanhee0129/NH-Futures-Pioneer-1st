"""Rebuild a descriptive feasibility report from saved measurements (no network)."""
import argparse
import csv
import json
from pathlib import Path
from .probe import save_json


def make_report(out):
    out=Path(out)
    summary=json.loads((out/"latency_summary.json").read_text(encoding="utf-8"))
    connection=json.loads((out/"connection_test.json").read_text(encoding="utf-8"))
    articles=json.loads((out/"original_news_summary.json").read_text(encoding="utf-8")) if (out/"original_news_summary.json").exists() else {}
    experiments=summary["experiments"]
    targeted=next(x for x in experiments if x["experiment"]=="targeted")
    connected=connection["status"]=="PASS" and any(x["posts"] > 0 for x in experiments)
    measured=all(x["status"]=="COMPLETE" for x in experiments) and sum(x["posts"] for x in experiments)>0
    # Criteria describe a pilot, not a trading decision or proof of early news.
    judgments={"CONNECTION":"PASS" if connected else "BLOCKED",
               "LATENCY":"PARTIAL", "latency_measurement_complete":measured,
               "EVIDENCE_QUALITY":"PARTIAL", "recommendation":"PARTIAL" if connected else "NO-GO",
               "criteria":{"connection":"DNS/TLS/WS plus parsed live event",
                           "latency":"measured window plus independently bounded clock error and adequate source sample; latter two unverified",
                           "evidence":"manual newness/primary publication verification required, keyword hits insufficient",
                           "go":"repeat verified relevant primary-news observations with known publication time and useful latency; connection alone never sufficient"},
               "note":"Article metadata does not independently prove first public release or a lead over Polymarket"}
    save_json(out/"feasibility_verdict.json",judgments)
    lines=["# PECO Bluesky Jetstream 실측 보고서", "", "## 1. 목적 및 판정", "",
           f"최종 **{judgments['recommendation']}**. 공개 뉴스 공급원의 가능성만 평가한다. NH 인증·주문 및 LLM 호출은 수행하지 않았다.",
           "", "| 구분 | 판정 |", "|---|---|",
           *[f"| {k} | {judgments[k]} |" for k in ("CONNECTION","LATENCY","EVIDENCE_QUALITY")], "",
           "판정 기준: 공식 연결과 실수신, 두 구독의 600초 관측 완료, 출처 및 원문 시각 확인을 각각 분리한다. "
           "뉴스가 실제 새로운 정보인지, Polymarket보다 빠른지는 별도 검증 없이는 통과시키지 않는다.",
           "", "## 2. 관측 구간과 수량", "",
           "UTC 기준이며 KST는 +09:00. 두 스트림은 같은 시간대의 중복 구독이므로 합산하지 않는다.", "",
           "| 실험 | 시작 UTC | 종료 UTC | 연결 초 | 고유 create 게시물 | 키워드 일치 | 검증 출처 관련 |", "|---|---|---|---:|---:|---:|---:|"]
    for x in experiments:
        lines.append(f"| {x['experiment']} | {x['started_at']} | {x['ended_at']} | {x['connected_seconds']:.3f} | {x['posts']} | {x['keyword_matched_posts']} | {x['trusted_relevant_posts']} |")
    lines += ["", "전체 진단의 키워드 일치는 출처 불명 주장·의견을 포함한다. 신뢰 가능한 새 사건 수가 아니다. "
              "실제 새 사건·중복 보도 여부는 source_quality_audit.csv의 수동 검토 결과를 따른다.",
              "", "## 3. 지연 분포", "", "단위 초. 백분위수는 선형 보간. 음수·누락은 보존하되 분포에서 제외한다. "
              "아래는 연결 시작 전 이벤트를 제외한 표본이다. 자세한 전체·제외 표본 수는 latency_summary.json 참조.", "",
              "| 실험·기준 | n | mean | median | p90 | p95 | p99 | max | ≤5초 | ≤30초 | ≤60초 |", "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|"]
    def fmt(value): return "N/A" if value is None else f"{value:.3f}"
    for x in experiments:
        for field in ("post_to_local_live","jetstream_to_local_live"):
            d=x[field]
            lines.append("| "+" | ".join([x["experiment"]+" / "+field,str(d["n_valid_nonnegative"]),
                *[fmt(d[k]) for k in ("mean","median","p90","p95","p99","maximum","within_5s_fraction","within_30s_fraction","within_60s_fraction")]])+" |")
    lines += ["", "비율은 0~1. n<100 백분위수는 특히 불안정하다. createdAt은 작성자가 지정할 수 있다. "
              "v2 payload.time은 서버 표시 시각이며 통상 목격 시각이지만 timestamp import로 변경될 수 있다. "
              "jetstream_time_us는 time에서 변환한 값으로, 원본 v2 필드나 정치 사건 발생 시각이 아니다. "
              "이 실험의 B 지표는 표시 시각과 수신 시각의 차이다. 원시 네트워크 one-way 지연을 확정하지 않는다.",
              "", "clock_status.json은 Windows 시간 동기화 조회 결과다. 로컬 시계를 변경하지 않았다. "
              "독립적인 정밀 시계 오차 측정 없이 밀리초 단위 정확도를 주장하지 않는다.",
              "", "## 4. 원문 발표시각", "",
              f"최대20건 검토 표본 중 발표시각 확인: **{articles.get('publisher_timestamp_confirmed',0)}/{articles.get('reviewed_samples',0)}**.",
              "JSON-LD datePublished 및 article:published_time만 사용하며 수정시각·게시물시각으로 대체하지 않는다. "
              "원문 first_observed_at은 기사를 실제 조회한 시각으로, 게시물 수신보다 늦을 수 있다. "
              "이를 과거 LLM 입력에 이미 있었던 자료로 소급할 수 없다. 최초 공표 여부는 아카이브로 독립 확인되지 않았다.",
              "", "## 5. 계정·품질", "",
              "source_registry.csv에 후보 전체의 DID, 도메인 양방향 검증, 최신 게시시각, 최근 최대30건 표본을 기록했다. "
              "표본의 24시간 건수는 전체 빈도의 하한이며 전체 일일 게시량이 아니다. 계정 신원 검증은 개별 주장의 사실 검증과 별개다.",
              "", "영어 규칙의 관련성 분류는 사전 선별이다. 인용·답글은 별도 표시하고 repost 컬렉션은 이번 실측 구독에 포함하지 않았다. "
              "원문 게시물의 반복 배포, 번역, 기사 갱신은 새로운 사건과 다를 수 있다. 10분 관측으로 전체 뉴스 커버리지를 일반화하지 않는다.",
              "", "## 6. 재현", "", "작업 트리 루트에서 아래 명령을 실행한다. 새 실행은 반드시 새로운 출력 폴더를 사용한다.", "", "```powershell",
              "python -m pip install -r week03/requirements-bluesky.txt",
              "python -m week03.src.retrieval.probe registry --out week03/results/bluesky_repeat/source_registry.csv",
              "python -m week03.src.retrieval.probe connect --out week03/results/bluesky_repeat/connection_test.json",
              "python -m week03.src.retrieval.probe run --registry week03/results/bluesky_repeat/source_registry.csv --seconds 600 --out week03/results/bluesky_repeat --private week03/runtime/bluesky_repeat",
              "python -m week03.src.retrieval.article_audit --private week03/runtime/bluesky_repeat --out week03/results/bluesky_repeat --limit 20",
              "python -m week03.src.retrieval.report --out week03/results/bluesky_repeat",
              "python -m pytest week03/tests/test_bluesky_probe.py -q --basetemp=week03/runtime/bluesky_tests_new",
              "```", "", "한 번의 600초 실험은 종료된다. 상시 수집·예약 실행을 설정하지 않았다. "
              "재연결은 최대2회, 마지막 seq로 inclusive resume 후 이벤트 중복을 제거한다. "
              "이 프로세스만 Ctrl+C로 중단할 수 있으나 현재 구현은 정상 종료 시 결과를 저장하므로 중간 강제 종료 자료는 보장하지 않는다. "
              "다시 실행하면 새로운 구간이며 중단 공백을 채웠다고 표시하지 않는다.",
              "", "## 7. PECO 연결 제안", "",
              "향후 검증된 원문만 Evidence Store로 전달: evidence_id, source_url, source_did, "
              "published_at, received_at(원문 첫 실제 수신), post_created_at, jetstream_display_time, "
              "local_received_at, source_type, publication_verification, content_hash, related_topics, "
              "manual_newness_review를 포함한다. signal_decision_at 이전에 실제 수신한 근거만 Shadow가 사용한다. "
              "이 작업에서는 해당 연결을 실행하지 않았으며 정치 확률 신호와 뉴스 필터의 역할을 변경하지 않았다.",
              "", "## 8. 공식 근거", "",
              "- [Jetstream 공식 문서](https://bsky.network/docs/jetstream/)",
              "- [v2 이벤트 Lexicon](https://github.com/bluesky-social/jetstream/blob/main/lexicons/network/bsky/jetstream/subscribeEvents.json)",
              "- [공식 handle 양방향 검증](https://atproto.com/specs/handle)",
              "", "## 9. 테스트 및 상세 검토", "",
              "test_results.txt / probe_tests.xml은 실제 실행 결과다. 수동 원문 검토와 제한사항은 AUDIT_NOTES.md를 참조한다. "
              "합성 Mock 테스트와 실시간 WebSocket 수신 성과를 구분한다."]
    (out/"REPORT.md").write_text("\n".join(lines)+"\n",encoding="utf-8")
    return judgments


if __name__ == "__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out",required=True)
    print(json.dumps(make_report(parser.parse_args().out),indent=2))
