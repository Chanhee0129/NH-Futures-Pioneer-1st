"""기존 마스킹 증거를 재검산합니다. 네트워크·주문·인증 호출은 없습니다."""
from __future__ import annotations

import datetime as dt
import email.utils
import hashlib
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
SOURCE = HERE.parent / "error_audit" / "evidence"
KST = dt.timezone(dt.timedelta(hours=9))


def read(relative: str):
    return json.loads((SOURCE / relative).read_text(encoding="utf-8"))


def brief_row(row: dict) -> dict:
    names = (
        "ord_no", "org_ord_no", "ord_div_cd", "ord_sts", "ord_sts_nm",
        "ord_qty", "exec_qty", "rem_ord_qty", "ord_rem_qty", "mod_qty", "cxl_qty",
    )
    return {name: row["occurs1_" + name] for name in names if "occurs1_" + name in row}


def main():
    first = read("live_readonly_20261105/live_log.json")
    confirm = read("live_readonly_20261105/live_log_confirm.json")
    second = read("live_readonly_round2_20261106/live_log_r2.json")
    quotes = []
    for row in first + confirm:
        if row.get("path") != "/trade/v1/overseas/price":
            continue
        symbols = row["request"]["Iccurs1"]
        body = row["response"]
        quotes.append({
            "test_id": row["test_id"], "sent_at": row["sent_at"],
            "input_shape": "array" if isinstance(symbols, list) else "object",
            "input_count": len(symbols) if isinstance(symbols, list) else 1,
            "http_status": row["http_status"], "content_length": row["response_headers"].get("Content-Length"),
            "empty_body": body == "", "output_count": len(body.get("Occurs1", [])) if isinstance(body, dict) else None,
        })

    chart = []
    for test_id in ("R-04", "R-05", "R-21", "R-22"):
        pair = [r for r in second if r.get("test_id") == test_id]
        a, b = pair
        chart.append({
            "test_id": test_id, "path": a["path"], "request": a["request"],
            "first_count": len(a["response"].get("Occurs1", [])),
            "second_count": len(b["response"].get("Occurs1", [])),
            "first_next_key": a["response"].get("nxt_key"),
            "second_input_key": b["request"].get("nxt_key"),
            "second_next_key": b["response"].get("nxt_key"),
            "same_rows": a["response"].get("Occurs1") == b["response"].get("Occurs1"),
        })

    tokens = []
    sources = set()
    for path in sorted(SOURCE.rglob("*.json")):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (ValueError, OSError):
            continue
        if not isinstance(data, list):
            continue
        for row in data:
            if not isinstance(row, dict) or not isinstance(row.get("response"), dict):
                continue
            body = row["response"]
            if not all(k in body for k in ("expires_in", "expires_at")):
                continue
            expiry = dt.datetime.strptime(body["expires_at"], "%Y-%m-%d %H:%M:%S").replace(tzinfo=KST)
            server = email.utils.parsedate_to_datetime(row["response_headers"]["Date"])
            remaining = int((expiry - server).total_seconds())
            sources.add(path)
            tokens.append({
                "source": str(path.relative_to(SOURCE)).replace("\\", "/"),
                "market": row.get("note"), "server_time_kst": server.astimezone(KST).isoformat(),
                "expires_at": body["expires_at"], "expires_in_seconds": int(body["expires_in"]),
                "remaining_seconds_if_expires_at_kst": remaining,
                "overstatement_seconds": int(body["expires_in"]) - remaining,
                "timezone_assumption": "expires_at은 한국시간으로 해석. 최초 국내 발급 2건이 이 해석에서 정확히 24시간 일치.",
            })

    domestic = read("paper_orders_20261106/p02/paper_orders_state.json")["P-02"]
    overseas = read("paper_orders_20261106/p03_overseas/paper_orders_ovs_state.json")
    views = read("paper_orders_20261106/p03_overseas/post_cancel_views.json")
    sources.update(SOURCE / p for p in [
        "live_readonly_20261105/live_log.json", "live_readonly_20261105/live_log_confirm.json",
        "live_readonly_round2_20261106/live_log_r2.json",
        "paper_orders_20261106/p02/paper_orders_state.json",
        "paper_orders_20261106/p03_overseas/paper_orders_ovs_state.json",
        "paper_orders_20261106/p03_overseas/post_cancel_views.json",
    ])
    result = {
        "method": "저장된 마스킹 로그의 오프라인 독립 재계산. 새 서버 호출 및 주문 없음.",
        "F24_quotes": quotes,
        "F24_repeat_gap_seconds": round((dt.datetime.fromisoformat(next(r for r in confirm if r.get('test_id') == 'T-02r')['sent_at']) - dt.datetime.fromisoformat(next(r for r in first if r.get('test_id') == 'T-02')['sent_at'])).total_seconds(), 3),
        "F16_F27_chart_pairs": chart,
        "F32_F33_domestic": {
            "entry": brief_row(domestic["entry_row"]),
            "after_modify": [brief_row(r) for r in domestic["rows_after_modify"]],
            "after_cancel": [brief_row(r) for r in domestic["rows_final"]],
        },
        "F36_overseas": {
            key: [brief_row(r) for r in overseas[key]] for key in
            ("unfilled_view", "rows_after_modify", "rows_after_cancel", "rows_after_stop_cancel")
        },
        "F36_other_views": [{
            "inq_div": r["request"]["inq_div"],
            "nrec": r["response"].get("nrec"), "nxt_key": r["response"].get("nxt_key"),
            "orders": [brief_row(x) for x in r["response"].get("Occurs1", [])],
        } for r in views if r.get("path") == "/trade/v1/overseas/order-history"],
        "new_token_expiry_candidate": tokens,
        "token_response_count": len(tokens),
        "token_mismatch_count": sum(abs(x["overstatement_seconds"]) > 2 for x in tokens),
        "source_sha256": {str(p.relative_to(SOURCE)).replace("\\", "/"): hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(sources)},
    }
    dest = HERE / "evidence" / "existing_behaviour_evidence.json"
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"해외 현재가 {len(quotes)}건, 차트 비교 {len(chart)}쌍, 인증 {len(tokens)}건 검산 완료.")
    print(f"인증 만료 정보 불일치: {result['token_mismatch_count']}/{len(tokens)}건. 저장: {dest}")


if __name__ == "__main__":
    main()
