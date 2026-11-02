"""Read-only Polymarket connectivity probe; Python standard library only."""
from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone
import hashlib
import json
import math
from pathlib import Path
import re
import socket
import ssl
import statistics
import sys
import time
from urllib import error, parse, request
import uuid


UTC = timezone.utc
KST = timezone(timedelta(hours=9))
GAMMA = "https://gamma-api.polymarket.com"
CLOB = "https://clob.polymarket.com"
DEFAULT_MARKET = "562793"
# Previously recorded official market mapping; a fallback is NOT fresh metadata.
KNOWN_MAPPING = {
    "token_id": "113287701564209339913693347405685749986285999146352375265161592243948562084773",
    "condition_id": "0x307a1ed89d60b61002dd5bbf00e1408c5ed2ab3fcdb056191ca7ef9bc34d38f3",
    "source": "week03/results/peco_discovery_20261102/selections.json",
}


def iso(value):
    return value.astimezone(UTC).isoformat()


def number(value):
    if isinstance(value, bool):
        raise ValueError("boolean_is_not_a_price")
    result = float(value)
    if not math.isfinite(result):
        raise ValueError("nonfinite_number")
    return result


def probability(value):
    result = number(value)
    if not 0 <= result <= 1:
        raise ValueError("probability_outside_0_1")
    return result


def array(value):
    result = json.loads(value) if isinstance(value, str) else value
    if not isinstance(result, list):
        raise ValueError("expected_array")
    return result


def parse_market(data, expected_id):
    if not isinstance(data, dict) or str(data.get("id")) != str(expected_id):
        raise ValueError("market_identity_mismatch")
    labels = array(data.get("outcomes", []))
    if len(labels) != 2 or set(labels) != {"Yes", "No"}:
        raise ValueError("explicit_yes_no_outcomes_required")
    index = labels.index("Yes")
    version = data.get("version")
    ids = array(data.get("positionIds" if version == "v2" else "clobTokenIds", []))
    if len(ids) != 2 or not str(ids[index]).isdigit():
        raise ValueError("outcome_identifier_missing")
    prices = array(data["outcomePrices"]) if data.get("outcomePrices") is not None else []
    if prices and len(prices) != len(labels):
        raise ValueError("outcome_price_mapping_mismatch")
    for value in prices:
        probability(value)
    if not data.get("question"):
        raise ValueError("question_missing")
    return {
        "id": str(data["id"]), "question": data["question"], "outcome": "Yes",
        "token_id": str(ids[index]), "condition_id": data.get("conditionId"),
        "display_probability": probability(prices[index]) if prices else None,
        "display_best_bid": probability(data["bestBid"]) if data.get("bestBid") is not None else None,
        "display_best_ask": probability(data["bestAsk"]) if data.get("bestAsk") is not None else None,
        "market_updated_at": data.get("updatedAt"), "version": version or "CTF",
        "active": data.get("active"), "closed": data.get("closed"),
        "accepting_orders": data.get("acceptingOrders"),
        "volume24hr_platform_units": data.get("volume24hr"),
        "liquidity_platform_units": data.get("liquidity"),
        "timestamp_note": "Gamma updatedAt is market-record time, not verified quote time.",
    }


def parse_book(data, token_id, condition_id, received_at, max_age_seconds=30):
    result = {"valid": False, "errors": [], "best_bid": None, "best_ask": None,
              "midpoint": None, "provider_timestamp_utc": None, "age_seconds": None}
    errors = result["errors"]
    if not isinstance(data, dict):
        errors.append("invalid_book_schema")
        return result
    if str(data.get("asset_id")) != str(token_id):
        errors.append("book_token_mismatch")
    if condition_id and data.get("market") != condition_id:
        errors.append("book_condition_mismatch")
    for side, best in (("bids", max), ("asks", min)):
        prices = []
        levels = data.get(side, [])
        if not isinstance(levels, list):
            levels = []
            errors.append("invalid_" + side)
        for level in levels:
            try:
                price, size = probability(level["price"]), number(level["size"])
                if size < 0:
                    raise ValueError("negative_size")
                if size > 0:
                    prices.append(price)
            except (KeyError, TypeError, ValueError):
                errors.append("invalid_" + side + "_level")
        result["best_bid" if side == "bids" else "best_ask"] = best(prices) if prices else None
    bid, ask = result["best_bid"], result["best_ask"]
    if bid is None or ask is None:
        errors.append("empty_or_one_sided_book")
    elif bid > ask:
        errors.append("crossed_book")
    else:
        result.update(midpoint=(bid + ask) / 2, spread=ask - bid)
    try:
        observed = datetime.fromtimestamp(number(data["timestamp"]) / 1000, UTC)
        age = (received_at.astimezone(UTC) - observed).total_seconds()
        result.update(provider_timestamp_utc=iso(observed), age_seconds=round(age, 3))
        if age < 0:
            errors.append("provider_timestamp_in_future")
        elif age > max_age_seconds:
            errors.append("provider_timestamp_older_than_limit")
    except (KeyError, TypeError, ValueError, OverflowError, OSError):
        errors.append("provider_timestamp_missing_or_invalid")
    result["errors"] = list(dict.fromkeys(errors))
    result["valid"] = not result["errors"]
    return result


def parse_history(data, start_ts, end_ts):
    result = {"valid": False, "errors": [], "points": 0, "unique_points": 0,
              "first_timestamp_utc": None, "last_timestamp_utc": None,
              "median_interval_seconds": None}
    if not isinstance(data, dict) or not isinstance(data.get("history"), list):
        result["errors"].append("invalid_history_schema")
        return result
    if not data["history"]:
        result["errors"].append("empty_history")
        return result
    points = {}
    count = 0
    for row in data["history"]:
        try:
            stamp, price = number(row["t"]), probability(row["p"])
            if not start_ts <= stamp <= end_ts:
                raise ValueError("outside_requested_range")
            datetime.fromtimestamp(stamp, UTC)
            if stamp in points and points[stamp] != price:
                result["errors"].append("conflicting_duplicate_timestamps")
            points[stamp] = price
            count += 1
        except (KeyError, TypeError, ValueError, OverflowError, OSError):
            result["errors"].append("invalid_or_out_of_range_history_point")
    stamps = sorted(points)
    result.update(points=count, unique_points=len(stamps))
    if stamps:
        result.update(first_timestamp_utc=iso(datetime.fromtimestamp(stamps[0], UTC)),
                      last_timestamp_utc=iso(datetime.fromtimestamp(stamps[-1], UTC)))
    if len(stamps) > 1:
        result["median_interval_seconds"] = statistics.median(b - a for a, b in zip(stamps, stamps[1:]))
    result["errors"] = list(dict.fromkeys(result["errors"]))
    result["valid"] = bool(stamps) and not result["errors"]
    return result


class NoRedirect(request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class ProbeHTTP:
    def __init__(self, output, timeout=10):
        self.output, self.timeout = Path(output), timeout
        self.opener = request.build_opener(NoRedirect())
        self.stopped_hosts = {}
        self.records = []

    def get(self, name, url):
        host = parse.urlparse(url).hostname
        if parse.urlparse(url).scheme != "https" or host not in {
                "gamma-api.polymarket.com", "clob.polymarket.com"}:
            raise ValueError("only_official_public_https_hosts_allowed")
        row = {"name": name, "url": url, "method": "GET", "sent_at": iso(datetime.now(UTC))}
        if host in self.stopped_hosts:
            row["status"] = "SKIPPED_AFTER_" + self.stopped_hosts[host]
            row["http_status"] = None
            self.records.append(row)
            return row, None
        begin = time.monotonic()
        payload = None
        try:
            req = request.Request(url, headers={"User-Agent": "NH-week03-public-data-check/1.0",
                                                "Accept": "application/json"})
            with self.opener.open(req, timeout=self.timeout) as response:
                row["http_status"] = response.status
                row["headers"] = {k.lower(): v for k, v in response.headers.items()
                                  if k.lower() in {"content-type", "date", "server", "retry-after", "cf-ray"}}
                body = response.read(8 * 1024 * 1024 + 1)
                if len(body) > 8 * 1024 * 1024:
                    row["status"] = "RESPONSE_TOO_LARGE"
                else:
                    row["body_sha256"] = hashlib.sha256(body).hexdigest()
                    try:
                        payload = json.loads(body.decode("utf-8-sig"))
                        row["status"] = "HTTP_JSON_OK"
                        raw_file = self.output / (name + ".json")
                        write_json(raw_file, payload)
                        row["payload_file"] = raw_file.name
                    except (UnicodeError, ValueError):
                        row["status"] = "INVALID_JSON"
        except error.HTTPError as exc:
            row.update(http_status=exc.code, status="HTTP_" + str(exc.code))
            # Do not retain arbitrary error pages, cookies, IP addresses or credentials.
            match = re.search(r"error code:\s*(\d+)", exc.read(4096).decode("utf-8", "replace"), re.I)
            if match:
                row["provider_error_code"] = match.group(1)
            exc.close()
            if row["http_status"] in (403, 451, 429):
                self.stopped_hosts[host] = row["status"]
        except (error.URLError, OSError, TimeoutError) as exc:
            reason = getattr(exc, "reason", exc)
            status = ("DNS_FAILURE" if isinstance(reason, socket.gaierror) else
                      "TLS_FAILURE" if isinstance(reason, ssl.SSLError) else
                      "TIMEOUT" if isinstance(reason, (TimeoutError, socket.timeout)) else
                      "CONNECTION_FAILURE")
            row.update(status=status, http_status=None, error_type=type(reason).__name__,
                       error_code=getattr(reason, "errno", None))
            # Repeating the same failing host adds no evidence in this bounded check.
            self.stopped_hosts[host] = status
        row.update(received_at=iso(datetime.now(UTC)), elapsed_seconds=round(time.monotonic() - begin, 3))
        self.records.append(row)
        return row, payload


def write_json(path, data):
    Path(path).write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def run(args):
    output = Path(args.output) if args.output else Path(__file__).parent / "results" / (
        datetime.now(KST).strftime("%Y%m%d_%H%M%S") + "_" + uuid.uuid4().hex[:6])
    output.mkdir(parents=True, exist_ok=False)
    client = ProbeHTTP(output, args.timeout)
    started = datetime.now(UTC)
    end_ts = int(started.timestamp())
    start_ts = end_ts - args.days * 86400
    markets, books, samples = [], [], []
    history = {"valid": False, "errors": ["not_requested"], "points": 0}
    fallback = KNOWN_MAPPING if args.market_id == DEFAULT_MARKET else None
    mapping = None
    interrupted = False
    print("폴리마켓 공개 데이터 수신 진단을 시작합니다.", flush=True)
    try:
        for index in range(args.samples):
            if index:
                time.sleep(args.interval)
            tag = f"sample_{index + 1:02d}"
            metadata_row, raw = client.get(tag + "_gamma", GAMMA + "/markets/" + args.market_id)
            market = None
            if raw is not None:
                try:
                    market = parse_market(raw, args.market_id)
                    markets.append(market)
                    if mapping and any(mapping.get(k) != market.get(k) for k in ("token_id", "condition_id")):
                        metadata_row["validation_error"] = "market_mapping_changed_between_samples"
                        client.stopped_hosts["clob.polymarket.com"] = "MARKET_MAPPING_CHANGED"
                    mapping = market
                except (ValueError, TypeError, KeyError) as exc:
                    metadata_row["validation_error"] = str(exc)
            selected = mapping or fallback
            sample = {"sample": index + 1, "gamma_status": metadata_row["status"], "market": market,
                      "mapping_source": "THIS_RUN_GAMMA" if mapping else "PREVIOUSLY_RECORDED_MAPPING"}
            if selected:
                url = CLOB + "/book?" + parse.urlencode({"token_id": selected["token_id"]})
                book_row, raw_book = client.get(tag + "_book", url)
                sample["book_status"] = book_row["status"]
                if raw_book is not None:
                    book = parse_book(raw_book, selected["token_id"], selected.get("condition_id"),
                                      datetime.fromisoformat(book_row["received_at"]), args.max_age)
                    books.append(book)
                    sample["book"] = book
                if index == 0:
                    url = CLOB + "/prices-history?" + parse.urlencode({
                        "market": selected["token_id"], "startTs": start_ts,
                        "endTs": end_ts, "fidelity": args.fidelity})
                    history_row, raw_history = client.get("history", url)
                    history = parse_history(raw_history, start_ts, end_ts) if raw_history is not None else {
                        "valid": False, "errors": [history_row["status"]], "points": 0}
                    history["request_status"] = history_row["status"]
                    history["requested_start_utc"] = iso(datetime.fromtimestamp(start_ts, UTC))
                    history["requested_end_utc"] = iso(datetime.fromtimestamp(end_ts, UTC))
            else:
                sample["book_status"] = "NOT_REQUESTED_NO_OUTCOME_ID"
            samples.append(sample)
            with (output / "samples.jsonl").open("a", encoding="utf-8") as stream:
                stream.write(json.dumps(sample, ensure_ascii=False) + "\n")
            price = market.get("display_probability") if market else None
            print(f"관측 {index + 1}: Gamma={sample['gamma_status']}, 표시 확률={price}, "
                  f"CLOB={sample['book_status']}", flush=True)
    except KeyboardInterrupt:
        interrupted = True
    shape_errors = {"book_token_mismatch", "book_condition_mismatch", "crossed_book",
                    "invalid_bids_level", "invalid_asks_level", "empty_or_one_sided_book"}
    capabilities = {
        "metadata_received": bool(markets),
        "gamma_display_probability_received": any(m["display_probability"] is not None for m in markets),
        "order_book_received": any(b["midpoint"] is not None and not shape_errors.intersection(b["errors"]) for b in books),
        "order_book_provider_time_within_limit": any(b["valid"] for b in books),
        "history_points_received": history.get("points", 0) > 0,
        "history_validation_passed": history["valid"],
    }
    any_data = any(capabilities.values())
    complete = all(capabilities.values())
    overall = "ALL_READ_PATHS_AVAILABLE" if complete else "PARTIAL_DATA_AVAILABLE" if any_data else "NO_DATA_OBSERVED"
    summary = {"started_at_utc": iso(started), "finished_at_utc": iso(datetime.now(UTC)),
               "finished_at_kst": datetime.now(KST).isoformat(), "execution_context": "LOCAL_PYTHON_PROCESS",
               "python_executable": sys.executable, "python_version": sys.version.split()[0],
               "market_id": args.market_id, "overall": overall, "capabilities": capabilities,
               "samples_requested": args.samples, "samples_recorded": len(samples), "samples": samples,
               "history": history, "requests": client.records, "interrupted": interrupted,
               "notes": ["Gamma display prices are received public data; their quote freshness is not established.",
                         "DNS_FAILURE diagnoses this execution context, not a Polymarket legal block.",
                         "Paths skipped after a host failure were not individually tested.",
                         "Price history is not historical bid/ask or historical local availability time.",
                         "This script has no authentication, NH connection, strategy, or order methods."]}
    write_json(output / "summary.json", summary)
    labels = {"metadata_received": "시장 정보", "gamma_display_probability_received": "Gamma 표시 확률",
              "order_book_received": "양방향 호가", "order_book_provider_time_within_limit": "제공 시각 기준 최근 호가",
              "history_points_received": "과거 가격 표본", "history_validation_passed": "과거 표본 검증"}
    for key, value in capabilities.items():
        print(f"{labels[key]}: {'확인' if value else '미확인'}")
    print("과거 가격 요청:", history.get("request_status", "NOT_REQUESTED"))
    print("결과:", output.resolve())
    if interrupted:
        return 130
    if complete:
        return 0
    return 2 if any(r.get("http_status") is not None for r in client.records) else 3


def main():
    parser = argparse.ArgumentParser(description="전략·키 없이 폴리마켓 공개 확률·호가·과거 가격 수신을 확인합니다.")
    parser.add_argument("--market-id", default=DEFAULT_MARKET, help="기본값: 민주당 상원 장악 시장 562793")
    parser.add_argument("--samples", type=int, default=3)
    parser.add_argument("--interval", type=float, default=5)
    parser.add_argument("--days", type=int, default=7)
    parser.add_argument("--fidelity", type=int, default=1, help="과거 가격 요청 간격(분); 실제 응답 간격도 기록")
    parser.add_argument("--timeout", type=float, default=10)
    parser.add_argument("--max-age", type=float, default=30, help="제공 시각의 경과 시간을 따로 평가할 기준(초)")
    parser.add_argument("--output", help="새 결과 디렉터리; 기존 경로 덮어쓰기 금지")
    args = parser.parse_args()
    if (not args.market_id.isdigit() or not 1 <= args.samples <= 12 or
            not 1 <= args.interval <= 30 or not 1 <= args.days <= 30 or
            not 1 <= args.fidelity <= 1440 or not 1 <= args.timeout <= 30 or args.max_age <= 0):
        parser.error("시장 번호와 요청 횟수·간격·기간 범위를 확인하세요.")
    try:
        return run(args)
    except FileExistsError:
        print("결과 경로가 이미 있습니다. 새 경로를 사용하세요.", file=sys.stderr)
        return 4


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(main())
