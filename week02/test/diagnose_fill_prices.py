"""저장된 모의 주문의 체결가격을 6개 조회 조건으로 비교합니다. 주문·취소는 금지합니다."""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import time
from datetime import datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from urllib import error, parse, request
from uuid import uuid4

import test_api as api
from check_fills import PUBLIC_FIELDS, PrivateLog
from demo_broker import BASE_URL, PATHS, BrokerError, DemoBroker, count, identifier, succeeded, symbol_text

RESULT_ROOT = Path(__file__).resolve().parents[1] / "results"
ACTIVE_PATH = Path(__file__).resolve().parents[1] / "runtime" / "scheduled_demo" / "active.json"
HISTORY_PATH = PATHS["order-history"]
ALLOWED_PATHS = frozenset({api.TOKEN_PATH, HISTORY_PATH})
FILTERS = tuple(
    {"trd_div": side, "exec_div": execution, "trd_tm_div_cd": session, "ord_div_cd": "0"}
    for side, execution, session in (
        ("0", "0", "0"), ("0", "0", "1"), ("0", "1", "0"),
        ("0", "1", "1"), ("1", "1", "1"), ("2", "1", "1"))
)
PRICE_FIELDS = ("occurs1_avg_exec_pric", "occurs1_exec_pric")


class DiagnosticError(BrokerError):
    pass


def same_day(day, now):
    if now().astimezone(api.KST).strftime("%Y%m%d") != day:
        raise DiagnosticError("저장 거래일이 한국시간 오늘과 다릅니다. 날짜 지정 없는 주문내역 조회를 중단합니다.")


def raw_post(path, payload, authorization=None):
    """고정 모의 호스트, 두 경로만 허용. 원문은 메모리에서 해시한 뒤 폐기합니다."""
    if path not in ALLOWED_PATHS:
        raise DiagnosticError("인증·주문내역 조회 이외의 경로는 금지합니다.")
    headers = {"Accept": "application/json"}
    if path == api.TOKEN_PATH:
        headers["Content-Type"] = "application/x-www-form-urlencoded"
        data = parse.urlencode(payload).encode("utf-8")
    else:
        if not authorization:
            raise DiagnosticError("조회 인증정보가 없습니다.")
        headers.update({"Content-Type": "application/json", "Authorization": authorization})
        data = json.dumps(payload).encode("utf-8")
    req = request.Request(BASE_URL + path, data=data, headers=headers, method="POST")
    opener = request.build_opener(api.NoRedirect())
    try:
        response = opener.open(req, timeout=5)
    except error.HTTPError as exc:
        response = exc
    with response:
        raw = response.read(2_000_001)
        return response.code, raw, dict(response.headers.items())


class ReadOnlyTransport:
    def __init__(self, day, *, now=None, sleep=time.sleep, monotonic=time.monotonic, post=None):
        self.day = day
        self.now = now or (lambda: datetime.now(api.KST))
        self.sleep, self.monotonic, self.post = sleep, monotonic, post or raw_post
        self.last_started = None
        self.last_exchange = {}
        self.request_count = 0

    def __call__(self, path, payload, authorization=None):
        self.last_exchange = {}
        if path not in ALLOWED_PATHS:
            raise DiagnosticError("인증·주문내역 조회 이외의 경로는 금지합니다.")
        if path == HISTORY_PATH:
            filters = {key: value for key, value in payload.items() if key != "nxt_key"}
            if filters not in FILTERS or set(payload) != {*FILTERS[0], "nxt_key"} or not isinstance(payload["nxt_key"], str):
                raise DiagnosticError("허용하지 않은 진단 조회 조건입니다.")
        same_day(self.day, self.now)
        if self.last_started is not None:
            remaining = 1 - (self.monotonic() - self.last_started)
            if remaining > 0:
                self.sleep(remaining)
        same_day(self.day, self.now)
        self.last_started = self.monotonic()
        self.request_count += 1
        if path == HISTORY_PATH:
            self.last_exchange = {
                "requested_at": self.now().isoformat(), "method": "POST", "path": path,
                "request_body": {**payload, "nxt_key": "[present]" if payload["nxt_key"] else ""},
                "request_next_key_present": bool(payload["nxt_key"]),
                "request_headers": {"Accept": "application/json", "Content-Type": "application/json"},
            }
        status, raw, headers = self.post(path, payload, authorization)
        if len(raw) > 2_000_000:
            raise DiagnosticError("응답 크기 제한 초과")
        if path == HISTORY_PATH:
            public_headers = {str(key).lower(): str(value) for key, value in headers.items()
                              if str(key).lower() in {"content-type", "content-length", "date"}}
            self.last_exchange.update(
                received_at=self.now().isoformat(), http_status=status,
                response_headers=public_headers, raw_response_sha256=hashlib.sha256(raw).hexdigest(),
                response_bytes=len(raw))
        return status, json.loads(raw)


def targets_from(summary, now):
    if not isinstance(summary, dict) or summary.get("mode") != "DEMO":
        raise DiagnosticError("국내 모의 실행 요약이 필요합니다.")
    day = summary.get("date", "")
    if not isinstance(day, str) or not re.fullmatch(r"[0-9]{8}", day):
        raise DiagnosticError("저장된 거래일 형식이 올바르지 않습니다.")
    datetime.strptime(day, "%Y%m%d")
    same_day(day, now)
    symbol = symbol_text(summary.get("symbol"))
    if not isinstance(summary.get("legs"), list):
        raise DiagnosticError("저장된 주문 목록이 없습니다.")
    targets = {}
    for index, leg in enumerate(summary["legs"], 1):
        if not isinstance(leg, dict):
            raise DiagnosticError("저장된 주문 구조가 올바르지 않습니다.")
        if not leg.get("id"):
            continue
        if leg.get("side") not in {"BUY", "SELL"} or leg.get("stage") not in {"entry", "exit"}:
            raise DiagnosticError("저장된 주문 방향·단계가 올바르지 않습니다.")
        order_id = identifier(leg["id"])
        if order_id in targets:
            raise DiagnosticError("저장된 주문번호가 중복됩니다.")
        targets[order_id] = {"order_id": order_id, "label": ("진입" if leg["stage"] == "entry" else "청산") + f" {index}",
                             "stage": leg["stage"], "side": "1" if leg["side"] == "BUY" else "2",
                             "symbol": symbol, "date": day}
    if not targets:
        raise DiagnosticError("비교할 저장 주문번호가 없습니다.")
    return targets


def owner_check(directory, summary, settings, active_path=ACTIVE_PATH):
    result = {"status": "unverifiable", "matches": None}
    try:
        active = json.loads(active_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return result
    if (not isinstance(active, dict) or not active.get("result_directory")
            or Path(active["result_directory"]).resolve() != directory.resolve()
            or active.get("day") != summary["date"] or active.get("symbol") != summary["symbol"]):
        return result
    fingerprint = active.get("owner_fingerprint")
    if not fingerprint:
        return result
    if hashlib.sha256(settings["NH_APP_KEY"].encode("utf-8")).hexdigest() != fingerprint:
        raise DiagnosticError("현재 모의 키가 해당 실행의 저장 키와 다릅니다. 조회를 중단합니다.")
    return {"status": "verified", "matches": True}


def price_field(row, key):
    if key not in row:
        return {"present": False, "state": "missing"}
    value = row[key]
    if type(value) not in {str, int, float, bool, type(None)}:
        return {"present": True, "state": "unsupported_type", "raw_type": type(value).__name__}
    state = "null" if value is None else "empty" if isinstance(value, str) and not value.strip() else "non_numeric"
    try:
        number = Decimal(str(value).strip())
        state = ("non_finite" if not number.is_finite() else "zero" if number == 0
                 else "positive" if number > 0 else "negative")
    except InvalidOperation:
        pass
    return {"present": True, "raw": value, "state": state}


def select_rows(rows, targets):
    selected = []
    for row in rows:
        if not isinstance(row, dict):
            raise DiagnosticError("주문내역 행 구조를 확인해야 합니다.")
        try:
            order_id = identifier(row.get("occurs1_ord_no"))
        except BrokerError:
            continue
        target = targets.get(order_id)
        if target is None or any(str(row.get(field, "")).strip() != target[name] for field, name in (
                ("occurs1_sym", "symbol"), ("occurs1_trd_dt", "date"), ("occurs1_trd_div", "side"))):
            continue
        selected.append({"order_id": order_id, "label": target["label"],
                         "fields": {key: row[key] if type(row[key]) in {str, int, float, bool, type(None)}
                                    else "[unsupported_type]" for key in PUBLIC_FIELDS if key in row},
                         "missing_fields": [key for key in PUBLIC_FIELDS if key not in row],
                         "prices": {key: price_field(row, key) for key in PRICE_FIELDS}})
    return selected


def collect(client, transport, targets):
    queries = []
    for index, filters in enumerate(FILTERS, 1):
        expected = {key: value for key, value in targets.items()
                    if filters["trd_div"] == "0" or value["side"] == filters["trd_div"]}
        query = {"condition": index, "filters": filters, "pages": [], "rows": [], "status": "complete"}
        key, seen = "", set()
        for page_number in range(1, 51):
            same_day(transport.day, transport.now)
            client.ensure_token(30)
            try:
                status, body = transport(HISTORY_PATH, {**filters, "nxt_key": key}, client.authorization)
                page = {**transport.last_exchange, "page": page_number}
                query["pages"].append(page)
                page["codes"] = api.public_codes(body) if isinstance(body, dict) else {}
                page["msg_cd_present"] = isinstance(body, dict) and "msg_cd" in body
                if not succeeded(status, body):
                    query["status"] = "response_error"
                    break
                records = count(body.get("nrec"))
                rows = body.get("Occurs1", [] if records == 0 else None)
                page.update(reported_records=records, records_on_page=len(rows) if isinstance(rows, list) else None,
                            next_key_field_present="nxt_key" in body,
                            next_key_present=bool(body.get("nxt_key")))
                if not isinstance(rows, list) or len(rows) != records or not isinstance(body.get("nxt_key"), str):
                    raise DiagnosticError("주문내역 페이지 구조를 확인해야 합니다.")
                matches = select_rows(rows, expected)
                page["matched_records"] = len(matches)
                query["rows"].extend(matches)
                key = body["nxt_key"].strip()
                if not key:
                    break
                if key in seen:
                    query["status"] = "repeated_page_key"
                    break
                seen.add(key)
            except Exception as exc:
                if not query["pages"] or query["pages"][-1].get("page") != page_number:
                    query["pages"].append({**transport.last_exchange, "page": page_number})
                query["pages"][-1]["error_type"] = type(exc).__name__
                query["status"] = "request_or_schema_error"
                break
        else:
            query["status"] = "page_limit"
        query["missing_order_ids"] = sorted(set(expected) - {row["order_id"] for row in query["rows"]})
        queries.append(query)
    same_day(transport.day, transport.now)
    return queries


def save_report(directory, report, now):
    filename = "fill_price_diagnostic_" + now().strftime("%Y%m%d_%H%M%S_%f") + "_" + uuid4().hex[:8] + ".json"
    output = directory / filename
    with output.open("x", encoding="utf-8") as stream:
        json.dump(report, stream, ensure_ascii=False, indent=2)
        stream.write("\n")
    return output


def print_comparison(report):
    for query in report["queries"]:
        print(f"조건 {query['condition']}: {query['filters']} / {query['status']}")
        for row in query["rows"]:
            def show(key):
                value = row["prices"][key]
                return str(value.get("raw")) if value["state"] in {"zero", "positive", "negative"} else value["state"]
            print(f"  {row['label']}: 평균체결가={show(PRICE_FIELDS[0])}, 일반체결가={show(PRICE_FIELDS[1])}")
        if query["missing_order_ids"]:
            print(f"  해당 조건에서 저장 주문 {len(query['missing_order_ids'])}건 미조회")
    print("필터별 응답 비교 기록입니다. 이 결과만으로 서버 버그를 판정하지 않습니다.")
    print("신규 주문·취소 요청: 0회")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--result-dir", type=Path, help="기존 전략 결과 폴더. 기본값은 가장 최근 실행")
    args = parser.parse_args(argv)
    now = lambda: datetime.now(api.KST)
    try:
        directory = args.result_dir
        if directory is None:
            candidates = sorted(RESULT_ROOT.glob("strategy_*/summary.json"))
            if not candidates:
                raise DiagnosticError("조회할 전략 결과가 없습니다.")
            directory = candidates[-1].parent
        directory = directory.resolve()
        summary = json.loads((directory / "summary.json").read_text(encoding="utf-8"))
        targets = targets_from(summary, now)
        settings = api.read_settings()
        if api.settings_problem(settings):
            raise DiagnosticError("국내 모의 인증 설정을 확인해야 합니다.")
        owner = owner_check(directory, summary, settings)
        log = PrivateLog()
        transport = ReadOnlyTransport(summary["date"], now=now)
        client = DemoBroker(log, transport=transport, settings=settings, now=now)
        client.connect()
        queries = collect(client, transport, targets)
        report = api.redact({
            "purpose": "체결가격 응답의 조회 조건별 비교; 서버 버그 자동 판정 아님",
            "queried_at": now().isoformat(), "date": summary["date"], "symbol": summary["symbol"],
            "owner_verification": owner, "orders_sent": 0, "cancels_sent": 0,
            "requests_attempted": transport.request_count, "queries": queries,
            "note": "가격 원문·필드 누락을 구분합니다. 일반 체결가를 다계약 평균가로 간주하지 않습니다. 코드 의미의 공식 명세 확인은 별도입니다.",
        }, log.secrets)
        output = save_report(directory, report, now)
        print_comparison(report)
        print("저장 파일:", output.name)
        return 0 if all(q["status"] == "complete" and not q["missing_order_ids"] for q in queries) else 1
    except (Exception, KeyboardInterrupt) as exc:
        # 서버 문구·설정값·경로·예외 repr에는 인증정보나 계좌정보가 포함될 수 있습니다.
        print("체결가격 진단 실패:", str(exc) if isinstance(exc, DiagnosticError) else type(exc).__name__)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())