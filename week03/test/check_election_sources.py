"""미국 전국 상원 35경선과 비선거 65석의 공개 JSON 수신 진단."""
import argparse
from collections import Counter
from datetime import datetime, timezone, timedelta
import hashlib
import json
from pathlib import Path
import socket
import sys
import time
from urllib import request, error
import uuid

UTC = timezone.utc
KST = timezone(timedelta(hours=9))
ELECTION_URL = "https://sitmap.live/api/elections/us-2026.json"
EXPECTED_STATES = set(
    "AL AK AR CO DE FL GA ID IL IA KS KY LA ME MA MI MN MS MT NE NH NJ NM "
    "NC OH OK OR RI SC SD TN TX VA WV WY".split()
)


def now():
    return datetime.now(UTC).isoformat()


class NoRedirect(request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def fetch(timeout):
    record = {"url": ELECTION_URL, "requested_at_utc": now()}
    started = time.monotonic()
    body = b""
    limit = 8 * 1024 * 1024
    try:
        req = request.Request(ELECTION_URL, headers={
            "User-Agent": "NH-Futures-Pioneer-week03-senate-check/1.0",
            "Accept": "application/json",
        })
        with request.build_opener(NoRedirect()).open(req, timeout=timeout) as response:
            record.update(http_status=response.status, headers={
                k: response.headers.get(k) for k in
                ("Content-Type", "Date", "Last-Modified", "ETag", "Retry-After")
            })
            body = response.read(limit + 1)
            record["status"] = "BODY_TOO_LARGE" if len(body) > limit else "HTTP_OK_CONTENT_UNCHECKED"
            body = body[:limit]
    except error.HTTPError as exc:
        record.update(http_status=exc.code, status="HTTP_" + str(exc.code),
                      retry_after=exc.headers.get("Retry-After") if exc.headers else None)
        try:
            body = exc.read(8192)
        except OSError:
            pass
        finally:
            exc.close()
    except (error.URLError, OSError, TimeoutError) as exc:
        reason = getattr(exc, "reason", exc)
        status = "DNS_FAILURE" if isinstance(reason, socket.gaierror) else (
            "TIMEOUT" if isinstance(reason, TimeoutError) else "CONNECTION_FAILURE")
        record.update(http_status=None, status=status, error_type=type(reason).__name__)
    record.update(received_at_utc=now(), elapsed_seconds=round(time.monotonic() - started, 3),
                  bytes_received=len(body), body_sha256=hashlib.sha256(body).hexdigest())
    return record, body


def inspect_senate(body):
    data = json.loads(body)
    if not isinstance(data, dict):
        return {"content_status": "NATIONAL_SCHEMA_UNCONFIRMED"}
    election = data.get("election")
    if not isinstance(election, dict) or election.get("country") != "US" or election.get("date") != "2026-11-03":
        return {"content_status": "WRONG_ELECTION"}
    if data.get("test") is not False:
        return {"content_status": "TEST_OR_UNVERIFIED_DATA"}
    chambers = election.get("chambers")
    contests = data.get("contests")
    if not isinstance(chambers, list) or not isinstance(contests, list):
        return {"content_status": "NATIONAL_SCHEMA_UNCONFIRMED"}
    matches = [c for c in chambers if isinstance(c, dict) and c.get("id") == "senate"]
    if len(matches) != 1:
        return {"content_status": "SENATE_DEFINITION_UNCONFIRMED"}
    chamber = matches[0]
    races = [r for r in contests if isinstance(r, dict) and r.get("chamber") == "senate"]
    states, ids, rows, issues = [], [], [], []
    called = Counter()
    for race in races:
        jurisdiction = race.get("jurisdiction") or {}
        state = jurisdiction.get("state") if isinstance(jurisdiction, dict) else None
        states.append(state)
        ids.append(race.get("id"))
        if state not in EXPECTED_STATES or jurisdiction.get("country") != "US" or race.get("seats") != 1:
            issues.append("INVALID_JURISDICTION_OR_SEAT")
        if race.get("special") is not (state in {"FL", "OH"}):
            issues.append("SPECIAL_ELECTION_MISMATCH")
        candidates = race.get("candidates")
        if not isinstance(candidates, list) or not candidates:
            issues.append("CANDIDATES_MISSING")
            candidates = []
        valid = []
        for candidate in candidates:
            if not isinstance(candidate, dict) or not isinstance(candidate.get("name"), str):
                issues.append("CANDIDATE_SCHEMA_UNCONFIRMED")
                continue
            votes = candidate.get("votes")
            if votes is not None and (type(votes) is not int or votes < 0):
                issues.append("INVALID_CANDIDATE_VOTES")
                continue
            valid.append({k: candidate.get(k) for k in ("id", "name", "party", "group", "votes", "pct", "winner")})
        total = race.get("totalVotes")
        if total is not None and (type(total) is not int or total < 0):
            issues.append("INVALID_TOTAL_VOTES")
            total = None
        votes_known = bool(valid) and len(valid) == len(candidates) and all(c["votes"] is not None for c in valid)
        if total is not None and votes_known and total != sum(c["votes"] for c in valid):
            issues.append("VOTE_TOTAL_MISMATCH")
        call = race.get("call")
        if call is not None:
            winners = call.get("winners") if isinstance(call, dict) else None
            selected = [c for c in valid if isinstance(winners, list) and c["id"] in winners]
            if not isinstance(winners, list) or len(winners) != 1 or len(selected) != 1 or not call.get("caller"):
                issues.append("CALL_UNCONFIRMED")
            else:
                called[selected[0].get("group") or "unknown"] += 1
        rows.append({"id": race.get("id"), "state": state, "special": race.get("special"),
                     "source_id": race.get("sourceId"), "total_votes": total,
                     "candidate_votes_available": votes_known, "candidates": valid,
                     "reporting_pct_as_reported": race.get("reportingPct"),
                     "call": call, "updated_at_as_reported": race.get("updatedAt")})
    state_counts = Counter(states)
    actual = {s for s in states if isinstance(s, str)}
    missing = sorted(EXPECTED_STATES - actual)
    unexpected = sorted(actual - EXPECTED_STATES)
    duplicates = sorted(s for s, count in state_counts.items() if count != 1 and isinstance(s, str))
    coverage = len(races) == 35 and not missing and not unexpected and not duplicates and len(set(ids)) == 35 and None not in ids
    holdover = chamber.get("holdover")
    holdover_valid = (isinstance(holdover, dict) and bool(holdover)
                      and all(type(v) is int and v >= 0 for v in holdover.values())
                      and sum(holdover.values()) == 65)
    structure = chamber.get("seats") == 100 and chamber.get("up") == 35 and holdover_valid
    status = ("NATIONAL_SENATE_SCOPE_OK" if coverage and structure and not issues else
              "PARTIAL_OR_INVALID_NATIONAL_DATA")
    return {
        "content_status": status, "coverage_complete": coverage,
        "expected_contests": 35, "received_senate_contests": len(races),
        "states": sorted(actual), "missing_states": missing, "unexpected_states": unexpected,
        "duplicate_states": duplicates, "issues": sorted(set(issues)),
        "senate_seats_as_reported": chamber.get("seats"),
        "holdover_seats_as_reported": holdover,
        "holdover_total": sum(holdover.values()) if holdover_valid else None,
        "holdover_caucus_as_reported": chamber.get("holdoverCaucus"),
        "races_with_nonzero_votes": sum(type(r["total_votes"]) is int and r["total_votes"] > 0 for r in rows),
        "races_with_vote_fields": sum(r["candidate_votes_available"] for r in rows),
        "provider_called_races": sum(called.values()), "provider_calls_by_group": dict(called),
        "generated_at_as_reported": data.get("generatedAt"),
        "data_as_of_as_reported": data.get("dataAsOf"),
        "last_successful_fetch_as_reported": data.get("lastSuccessfulFetch"),
        "refresh_as_reported": data.get("refresh"),
        "attribution_as_reported": election.get("attribution"),
        "source_test_flag": data.get("test"),
        "live_update_and_per_race_freshness_verified": False,
        "races": sorted(rows, key=lambda r: r["state"] or ""),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", choices=("election", "senate"), default="senate",
                        help="두 값 모두 미국 전국 상원을 조회합니다.")
    parser.add_argument("--timeout", type=int, default=15)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if not 1 <= args.timeout <= 30:
        parser.error("timeout은 1~30초로 지정하세요.")
    output = args.output or Path(__file__).parent / "results" / (
        "senate_" + datetime.now(KST).strftime("%Y%m%d_%H%M%S") + "_" + uuid.uuid4().hex[:6])
    output.mkdir(parents=True, exist_ok=False)
    print("미국 전국 상원 수신 진단: 35경선 + 비선거 65석")
    record, body = fetch(args.timeout)
    if body:
        (output / "response.body").write_bytes(body)
        record["raw_body_file"] = "response.body"
    if record["status"] == "HTTP_OK_CONTENT_UNCHECKED":
        try:
            record.update(inspect_senate(body))
        except (ValueError, TypeError, KeyError, AttributeError) as exc:
            record.update(content_status="CONTENT_UNCONFIRMED", parse_error=type(exc).__name__)
    summary = {"created_at_utc": now(), "created_at_kst": datetime.now(KST).isoformat(),
               "python_executable": sys.executable, "requests": 1, "senate": record,
               "notes": [
                   "sitmap.live가 civicAPI 자료를 재제공하는 비정부 공개 피드입니다.",
                   "전국 35경선의 구성 확인과 35경선 모두의 실제 개표 갱신 확인은 다릅니다.",
                   "0표인 경선도 누락하지 않으며 선두를 당선자로 취급하지 않습니다.",
                   "비선거 65석과 이번 선거 35석을 구분합니다.",
                   "당선 판정은 제공처의 판정이며 선관위의 법적 인증과 구분합니다.",
                   "전국 통합 시각은 모든 경선의 최신성을 보장하지 않습니다.",
                   "이 스크립트는 자료원 1회 조회만 하며 주문·뉴스·LLM을 호출하지 않습니다.",
               ]}
    (output / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print("접속:", record["status"])
    print("전국 범위:", record.get("content_status", "내용 미확인"))
    if "received_senate_contests" in record:
        print(f"경선 구성: {record['received_senate_contests']}/35, 비선거 의석: {record['holdover_total']}/65")
        print("누락 주:", ", ".join(record["missing_states"]) or "없음")
        print("양수 득표가 있는 경선:", record["races_with_nonzero_votes"])
        print("제공처 당선 판정:", record["provider_called_races"])
        print("원자료 시각:", record["data_as_of_as_reported"])
        if record["issues"]:
            print("자료 검사:", ", ".join(record["issues"]))
    print("기록:", output.resolve())
    return 0 if record.get("content_status") == "NATIONAL_SENATE_SCOPE_OK" else 2


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(main())
