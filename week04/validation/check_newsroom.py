"""삼성 뉴스룸의 실제 수집·본문 검증만 검사한다. 인증·LLM·주문은 사용하지 않는다."""
from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sys
import time
from uuid import uuid4

BASE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE.parent))
sys.path.insert(0, str(BASE / "trading" / "Opportunity Engine"))

from week04.trading.llm_decision.decision_logger import DecisionLogger
from week04.trading.llm_decision.live_evidence import LiveEvidenceCollector


KST = timezone(timedelta(hours=9))
SOURCE_FIELDS = ("source", "status", "error_type", "reason", "feed_items", "relevant_items",
                 "documents_verified", "future_dated_items", "timestamp_recovered_items",
                 "quarantined_items")


def _arguments(argv=None):
    parser = argparse.ArgumentParser(description="실제 삼성 뉴스룸 RSS·기사 본문 수집 검사. LLM·NH 접속 없음")
    parser.add_argument("--cycles", type=int, choices=range(1, 4), default=1, metavar="1~3",
                        help="수집 횟수, 기본 1회")
    parser.add_argument("--interval", type=int, choices=range(1, 61), default=60, metavar="1~60",
                        help="반복 수집 사이 대기 시간(초), 기본 60초")
    parser.add_argument("--output", help="새 결과 폴더. 기존 폴더는 덮어쓰지 않음")
    return parser.parse_args(argv)


def _cycle_result(number, snapshot, collector):
    last = collector.summary().get("last_collection") or {}
    sources = [{key: source[key] for key in SOURCE_FIELDS if key in source}
               for source in last.get("sources", [])]
    verified = sum(source.get("documents_verified", 0) for source in sources)
    complete = snapshot.coverage == "COMPLETE"
    body_verified = verified > 0
    return {"cycle": number, "checked_at": datetime.now(KST).isoformat(),
            "coverage": snapshot.coverage, "collection_complete": complete,
            "body_verified": body_verified, "verified_documents": verified,
            "timestamp_recovered_items": sum(source.get("timestamp_recovered_items", 0) for source in sources),
            "quarantined_items": sum(source.get("quarantined_items", 0) for source in sources),
            "missing_sources": list(snapshot.missing_sources), "sources": sources,
            "success": complete and body_verified,
            "reason": ("news_collection_incomplete" if not complete else
                       "no_recent_relevant_article" if not body_verified else "newsroom_verified")}


def main(argv=None):
    args = _arguments(argv)
    output = (Path(args.output).resolve() if args.output else
              BASE / "results" / ("news_check_" + datetime.now(KST).strftime("%m%d_%H%M%S_") + uuid4().hex[:6]))
    try:
        output.mkdir(parents=True, exist_ok=False)
    except OSError as exc:
        print(json.dumps({"success": False, "reason": "new_output_directory_required",
                          "error_type": type(exc).__name__}, ensure_ascii=False), file=sys.stderr)
        return 2

    report = {"mode": "public_newsroom_check", "output": str(output),
              "requested_cycles": args.cycles, "interval_seconds": args.interval,
              "cycle_timeout_seconds": 30, "checks": [], "success": False,
              "llm_calls": 0, "broker_calls": 0, "orders_sent": 0}
    logger = collector = None
    interrupted = False
    try:
        logger = DecisionLogger(output / "audit")
        # 실제 실행과 같은 기본 HTTP 수집기를 쓰며 별도 fetch·인증 설정을 주입하지 않는다.
        collector = LiveEvidenceCollector(logger, cycle_timeout_seconds=30)
        for number in range(1, args.cycles + 1):
            if number > 1:
                time.sleep(args.interval)
            snapshot = collector.poll_once()
            result = _cycle_result(number, snapshot, collector)
            report["checks"].append(result)
            print(json.dumps({"status": "newsroom_check_cycle", **result}, ensure_ascii=False),
                  file=sys.stderr, flush=True)
        report["success"] = len(report["checks"]) == args.cycles and all(check["success"] for check in report["checks"])
        report["reason"] = ("newsroom_verified" if report["success"] else
                            next(check["reason"] for check in report["checks"] if not check["success"]))
    except KeyboardInterrupt:
        interrupted = True
        report.update(reason="user_cancelled", success=False)
    except Exception as exc:
        # 예외 원문에 응답 내용·경로·인증값이 섞여도 공개하지 않는다.
        report.update(reason="newsroom_check_failed", error_type=type(exc).__name__, success=False)
    finally:
        try:
            if collector is not None:
                report["collector_closed"] = bool(collector.close())
                if not report["collector_closed"]:
                    report.update(reason="collector_shutdown_failed", success=False)
        except Exception as exc:
            report.update(reason="collector_shutdown_failed", error_type=type(exc).__name__, success=False)
        finally:
            if logger is not None:
                try:
                    logger.close()
                except Exception as exc:
                    report.update(reason="audit_shutdown_failed", error_type=type(exc).__name__, success=False)
    try:
        (output / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    except OSError as exc:
        report.update(reason="report_write_failed", error_type=type(exc).__name__, success=False)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 130 if interrupted else 0 if report["success"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
