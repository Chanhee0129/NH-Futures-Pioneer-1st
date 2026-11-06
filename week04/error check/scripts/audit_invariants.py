"""저장된 완전한 HTTP 로그의 정합성 검사. 네트워크·주문·인증정보 접근 없음."""
from collections import Counter
from datetime import datetime
from decimal import Decimal, InvalidOperation
import hashlib
import json
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
EVIDENCE = BASE.parent / "error_audit" / "evidence"


def number(value):
    try:
        return Decimal(str(value))
    except InvalidOperation:
        return None


def run():
    checks = Counter()
    violations = []
    sources = []
    for path in sorted(EVIDENCE.rglob("*.json")):
        if "log" not in path.name and path.name != "post_cancel_views.json":
            continue
        raw = path.read_bytes()
        records = json.loads(raw.decode("utf-8-sig"))
        if not isinstance(records, list):
            continue
        source = str(path.relative_to(EVIDENCE)).replace("\\", "/")
        sources.append({"file": source, "sha256": hashlib.sha256(raw).hexdigest()})
        for record_index, record in enumerate(records):
            response = record.get("response")
            if "path" not in record or not isinstance(response, dict):
                continue
            request = record.get("request")
            request = request if isinstance(request, dict) else {}
            rows = response.get("Occurs1", [])
            if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
                continue
            location = {"file": source, "record_index": record_index,
                        "test_id": record.get("test_id"), "path": record["path"]}

            def fail(check, **details):
                violations.append(dict(location, check=check, **details))

            if "nrec" in response:
                value = number(response["nrec"])
                if value is not None:
                    checks["nrec_equals_array_length"] += 1
                    if value != len(rows):
                        fail("nrec_equals_array_length", nrec=str(value), actual=len(rows))
            for row_index, row in enumerate(rows):
                for prefix in ("occurs1_", "occurs1_c_", "occurs1_p_"):
                    keys = [prefix + field + "_pric" for field in ("open", "high", "low", "close")]
                    if not all(row.get(key) for key in keys):
                        continue
                    values = [number(row[key]) for key in keys]
                    if any(value is None for value in values):
                        continue
                    open_, high, low, close = values
                    checks["ohlc_bounds"] += 1
                    if not low <= open_ <= high or not low <= close <= high:
                        fail("ohlc_bounds", row_index=row_index,
                             values={key: row[key] for key in keys})
                date = row.get("occurs1_ref_dt")
                if date:
                    checks["calendar_date_validity"] += 1
                    try:
                        datetime.strptime(date, "%Y%m%d")
                    except ValueError:
                        fail("calendar_date_validity", row_index=row_index, date=date)
                if date and request.get("inq_strt_dt") and request.get("inq_ed_dt"):
                    checks["requested_date_range"] += 1
                    if not request["inq_strt_dt"] <= date <= request["inq_ed_dt"]:
                        fail("requested_date_range", row_index=row_index, date=date)
            for row_index, row in enumerate([response] + rows):
                for prefix in ("", "occurs1_", "occurs1_c_", "occurs1_p_"):
                    keys = [prefix + side + "_pric" for side in ("bid", "ask")]
                    if not all(row.get(key) for key in keys):
                        continue
                    bid, ask = [number(row[key]) for key in keys]
                    if bid is None or ask is None:
                        continue
                    checks["bid_ask_non_crossing_including_empty_sides"] += 1
                    if bid > 0 and ask > 0:
                        checks["bid_ask_non_crossing_positive_sides"] += 1
                        if bid > ask:
                            fail("bid_ask_non_crossing_positive_sides", row_index=row_index,
                                 bid=str(bid), ask=str(ask))
    result = {"scope": "기존 완전한 로그의 오프라인 재검사; 신규 실측 아님",
              "sources": sources, "checks": dict(checks), "violations": violations,
              "excluded": ["response_corpus_sanitised.json: 생략된 행·부분 응답 포함",
                           "제3자 익명화 원본과 처리 규칙이 없는 날짜/연속키 값"]}
    destination = BASE / "evidence" / "offline_invariants.json"
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"source_files": len(sources), "checks": dict(checks),
                      "violation_count": len(violations)}, ensure_ascii=False))
    return result


if __name__ == "__main__":
    run()
