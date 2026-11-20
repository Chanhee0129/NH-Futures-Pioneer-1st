"""영국 경제지표 발표 전후의 CME 파운드 선물 1분봉을 수집합니다."""
from __future__ import annotations

import argparse
from contextlib import contextmanager
import csv
from datetime import date, datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
import hashlib
import json
import math
import os
from pathlib import Path
import re
import sys
import time
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
import uuid
from zoneinfo import ZoneInfo

import requests

PROJECT = Path(__file__).resolve().parents[1]
if str(PROJECT.parent) not in sys.path:
    sys.path.insert(0, str(PROJECT.parent))

from week05_old.data.feasibility.common import read_env_settings

ROOT = Path(__file__).resolve().parent
API = "https://api.massive.com"
UTC = timezone.utc
KST = ZoneInfo("Asia/Seoul")
EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
MINUTE_NS = 60_000_000_000
REQUEST_INTERVAL = 13.0
BAR_FIELDS = (
    "event_id", "product", "ticker", "start_utc", "start_kst", "end_utc",
    "open", "high", "low", "close", "volume", "transactions", "received_at",
)
COVERAGE_FIELDS = (
    "event_id", "event_time_utc", "event_time_kst", "product", "ticker",
    "last_trade_date", "status", "expected_minutes", "received_minutes",
    "missing_minutes", "initial_33_complete", "pre_minutes", "impulse_minutes",
    "post_minutes", "duplicate_rows", "invalid_rows", "error",
)


class CollectionError(RuntimeError):
    pass


def utc_now():
    return datetime.now(UTC)


def atomic_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + "." + uuid.uuid4().hex + ".tmp")
    try:
        temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2,
                                        allow_nan=False), encoding="utf-8")
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def write_csv(path, rows, fields):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + "." + uuid.uuid4().hex + ".tmp")
    try:
        with temporary.open("w", encoding="utf-8-sig", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=fields, extrasaction="ignore")
            writer.writeheader()
            writer.writerows(rows)
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


@contextmanager
def collection_lock(path):
    """동시 실행을 막아 여러 수집기가 호출 한도를 공유하게 합니다."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+b") as stream:
        stream.seek(0, os.SEEK_END)
        if stream.tell() == 0:
            stream.write(b"0")
            stream.flush()
        stream.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise CollectionError("다른 Massive 수집기가 실행 중입니다.") from None
        yield


class RateLimiter:
    def __init__(self, path, clock=time.time, sleep=time.sleep):
        self.path = Path(path)
        self.clock, self.sleep = clock, sleep

    def wait(self):
        state = json.loads(self.path.read_text(encoding="utf-8")) if self.path.exists() else {}
        next_at = float(state.get("next_request_at", 0))
        while next_at > self.clock():
            self.sleep(min(next_at - self.clock(), 30))
        atomic_json(self.path, {"next_request_at": self.clock() + REQUEST_INTERVAL})

    def defer(self, seconds):
        atomic_json(self.path, {"next_request_at": self.clock() + max(REQUEST_INTERVAL, seconds)})


def safe_url(url):
    parts = urlsplit(url)
    if (parts.scheme != "https" or parts.netloc != "api.massive.com"
            or not parts.path.startswith("/futures/v1/")):
        raise CollectionError("예상하지 못한 API 주소입니다.")
    query = [(key, value) for key, value in parse_qsl(parts.query, keep_blank_values=True)
             if key.lower() not in {"apikey", "api_key", "token", "access_token"}]
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(sorted(query)), ""))


def sanitize(value, key):
    if isinstance(value, dict):
        return {name: sanitize(item, key) for name, item in value.items()
                if name.lower() not in {"apikey", "api_key", "authorization", "access_token"}}
    if isinstance(value, list):
        return [sanitize(item, key) for item in value]
    if isinstance(value, str):
        if value.startswith(API + "/futures/v1/"):
            value = safe_url(value)
        return value.replace(key, "<REDACTED>")
    return value


class MassiveClient:
    def __init__(self, key, *, refresh=False, session=None, limiter=None):
        self.key = key
        self.refresh = refresh
        self.session = session or requests.Session()
        self.limiter = limiter or RateLimiter(ROOT / ".state" / "rate_limit.json")
        self.cache_dir = ROOT / ".cache"
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.requests_sent = 0
        self.cache_hits = 0

    def get(self, path, params=None):
        url = path if path.startswith("https://") else API + path
        if params:
            url += "?" + urlencode(params)
        url = safe_url(url)
        # 권한이 바뀐 다른 키의 응답 캐시와 섞이지 않게 구분합니다.
        identity = hashlib.sha256(self.key.encode()).hexdigest()[:16]
        cache_file = self.cache_dir / (hashlib.sha256((identity + url).encode()).hexdigest() + ".json")
        if cache_file.exists() and not self.refresh:
            try:
                cached = json.loads(cache_file.read_text(encoding="utf-8"))
                if (cached["url"] == url and cached["received_at"]
                        and cached["response"].get("status", "OK") in ("OK", "DELAYED")
                        and isinstance(cached["response"].get("results"), list)):
                    self.cache_hits += 1
                    return cached
            except (ValueError, KeyError, TypeError, AttributeError):
                pass
        for attempt in range(3):
            self.limiter.wait()
            self.requests_sent += 1
            sent = utc_now().isoformat()
            received = sent
            status, payload = None, {}
            try:
                response = self.session.get(url, headers={"Authorization": "Bearer " + self.key},
                                            timeout=(6, 20), allow_redirects=False)
                received = utc_now().isoformat()
                status = response.status_code
                try:
                    payload = sanitize(response.json(), self.key)
                except ValueError:
                    payload = {"error": "NON_JSON_RESPONSE"}
            except requests.RequestException as exc:
                received = utc_now().isoformat()
                payload = {"error": type(exc).__name__}
            self._audit(url, status, sent, received)
            if (status == 200 and isinstance(payload, dict)
                    and payload.get("status", "OK") in ("OK", "DELAYED")
                    and isinstance(payload.get("results"), list)):
                envelope = {"url": url, "received_at": received, "response": payload}
                atomic_json(cache_file, envelope)
                return envelope
            message = str(payload.get("message") or payload.get("error") or payload.get("status") or "")[:250] if isinstance(payload, dict) else "INVALID_RESPONSE"
            if status == 429:
                # 재시작하더라도 서버가 요구한 대기 시간을 유지합니다.
                retry_after = response.headers.get("Retry-After", "65")
                try:
                    server_delay = float(retry_after)
                except ValueError:
                    try:
                        server_delay = (parsedate_to_datetime(retry_after) - utc_now()).total_seconds()
                    except (ValueError, TypeError, OverflowError):
                        server_delay = 65
                delay = max(65, server_delay)
                self.limiter.defer(delay)
                print(f"호출 제한 응답, 최소 {delay:g}초 후 재시도 ({attempt + 1}/3)", flush=True)
            elif status is None or status in (500, 502, 503, 504):
                self.limiter.defer(REQUEST_INTERVAL * (attempt + 1))
            else:
                raise CollectionError(f"HTTP {status}: {message}")
        raise CollectionError(f"3회 요청 실패, HTTP {status}: {message}")

    def _audit(self, url, status, sent, received):
        path = ROOT / ".state" / "requests.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps({"url": url, "http_status": status,
                                     "sent_at": sent, "received_at": received}, ensure_ascii=False) + "\n")

    def pages(self, path, params):
        seen = set()
        for page in range(100):
            envelope = self.get(path, params)
            yield envelope
            next_url = envelope["response"].get("next_url")
            if not next_url:
                return
            path, params = safe_url(next_url), None
            if path in seen:
                raise CollectionError("페이지 커서가 반복됩니다.")
            seen.add(path)
        raise CollectionError("페이지 100개를 초과했습니다.")


def timestamp_ns(value):
    delta = value.astimezone(UTC) - EPOCH
    return str((delta.days * 86400 + delta.seconds) * 1_000_000_000 + delta.microseconds * 1000)


def load_events(path, event_type, start_date=None, end_date=None, max_events=None):
    with Path(path).open(encoding="utf-8-sig", newline="") as stream:
        rows = list(csv.DictReader(stream))
    selected = {}
    latest = utc_now() - timedelta(hours=8, minutes=65)
    for row in rows:
        if row["event_type"] != event_type:
            continue
        moment = datetime.fromisoformat(row["release_datetime_utc"])
        if moment.utcoffset() is None or moment > latest:
            continue
        day = moment.astimezone(KST).date()
        if (start_date and day < start_date) or (end_date and day > end_date):
            continue
        row["event_time"] = moment.astimezone(UTC)
        if row["event_id"] in selected:
            raise CollectionError("경제지표 목록에 중복 event_id가 있습니다.")
        selected[row["event_id"]] = row
    events = sorted(selected.values(), key=lambda row: row["event_time"])
    return events[:max_events] if max_events else events


def select_contract(client, product, event_time):
    day = event_time.astimezone(UTC).date().isoformat()
    # M6B와 대응하는 3·6·9·12월물을 비교합니다.
    pattern = re.compile(re.escape(product) + r"[HMUZ]\d{1,2}\Z")
    candidates = {}
    params = {"product_code": product, "date": day, "active": "true", "limit": 1000}
    for envelope in client.pages("/futures/v1/contracts", params):
        for row in envelope["response"]["results"]:
            ticker = row.get("ticker", "")
            last = row.get("last_trade_date", "")
            first = row.get("first_trade_date", "")
            if (pattern.fullmatch(ticker) and row.get("product_code", product) == product
                    and last and last >= day and (not first or first <= day)):
                candidates[ticker] = row
    if not candidates:
        raise CollectionError("해당 날짜에 거래 가능한 단일 월물을 찾지 못했습니다.")
    return min(candidates.values(), key=lambda row: (row["last_trade_date"], row["ticker"]))


def normalize_bars(envelopes, event, product, ticker):
    start = event["event_time"] - timedelta(minutes=30)
    end = event["event_time"] + timedelta(minutes=65)
    rows, duplicates, invalid = {}, 0, 0
    for envelope in envelopes:
        for raw in envelope["response"]["results"]:
            try:
                ns = int(raw["window_start"])
                if ns % MINUTE_NS:
                    raise ValueError("봉 시각이 1분 경계와 다릅니다.")
                moment = EPOCH + timedelta(microseconds=ns // 1000)
                prices = [float(raw[name]) for name in ("open", "high", "low", "close")]
                volume = float(raw["volume"])
                opening, high, low, close = prices
                if (not start <= moment < end or raw.get("ticker", ticker) != ticker
                        or not all(math.isfinite(value) and value > 0 for value in prices)
                        or not math.isfinite(volume) or volume < 0 or not volume.is_integer()
                        or not low <= min(opening, close) <= max(opening, close) <= high):
                    raise ValueError("분봉 값 또는 조회 구간이 잘못됐습니다.")
                bar = dict(event_id=event["event_id"], product=product, ticker=ticker,
                           start_utc=moment.isoformat(), start_kst=moment.astimezone(KST).isoformat(),
                           end_utc=(moment + timedelta(minutes=1)).isoformat(),
                           open=opening, high=high, low=low, close=close, volume=int(volume),
                           transactions=raw.get("transactions"), received_at=envelope["received_at"])
            except (KeyError, TypeError, ValueError, OverflowError):
                invalid += 1
                continue
            if moment in rows:
                previous = rows[moment]
                if any(previous[name] != bar[name] for name in ("open", "high", "low", "close", "volume")):
                    raise CollectionError("같은 시각의 분봉 가격 또는 거래량이 서로 다릅니다.")
                duplicates += 1
            else:
                rows[moment] = bar
    return [rows[moment] for moment in sorted(rows)], duplicates, invalid


def coverage(event, product, contract, bars, duplicates=0, invalid=0, error=""):
    t = event["event_time"]
    times = {datetime.fromisoformat(row["start_utc"]) for row in bars}
    expected = [t + timedelta(minutes=i) for i in range(-30, 65)]
    missing = [moment for moment in expected if moment not in times]
    initial = all(t + timedelta(minutes=i) in times for i in range(-30, 3))
    status = "COMPLETE" if not missing else "PARTIAL" if bars else "EMPTY"
    if error:
        status = "ERROR"
    elif invalid:
        status = "INVALID_ROWS"
    result = dict(event_id=event["event_id"], event_time_utc=t.isoformat(),
                  event_time_kst=t.astimezone(KST).isoformat(), product=product,
                  ticker=contract.get("ticker", ""), last_trade_date=contract.get("last_trade_date", ""),
                  status=status, expected_minutes=95, received_minutes=len(times), missing_minutes=len(missing),
                  initial_33_complete=initial, pre_minutes=sum(moment < t for moment in times),
                  impulse_minutes=sum(t <= moment < t + timedelta(minutes=3) for moment in times),
                  post_minutes=sum(moment >= t for moment in times), duplicate_rows=duplicates,
                  invalid_rows=invalid, error=error)
    return result, [dict(event_id=event["event_id"], product=product, ticker=contract.get("ticker", ""),
                         start_utc=moment.isoformat(), start_kst=moment.astimezone(KST).isoformat())
                    for moment in missing]


def save_outputs(out, events, reports, bars, missing, client, state, error=""):
    write_csv(out / "bars_1min.csv", bars, BAR_FIELDS)
    write_csv(out / "coverage.csv", reports, COVERAGE_FIELDS)
    write_csv(out / "missing_minutes.csv", missing,
              ("event_id", "product", "ticker", "start_utc", "start_kst"))
    event_fields = ("event_id", "event_type", "release_datetime_utc", "release_datetime_kst", "source_url")
    write_csv(out / "events.csv", events, event_fields)
    summary = dict(state=state, updated_at=utc_now().isoformat(), error=error,
                   target_events=len(events), processed_events=len(reports),
                   total_bars=len(bars), complete_windows=sum(r["status"] == "COMPLETE" for r in reports),
                   initial_33_complete=sum(r["initial_33_complete"] for r in reports),
                   empty_windows=sum(r["status"] == "EMPTY" for r in reports),
                   failed_windows=sum(r["status"] in ("ERROR", "INVALID_ROWS") for r in reports),
                   missing_minutes=len(missing), requests_sent=client.requests_sent,
                   cache_hits=client.cache_hits, minimum_request_interval_seconds=REQUEST_INTERVAL,
                   contract_selection="EARLIEST_LAST_TRADE_DATE_AMONG_ACTIVE_QUARTERLY_OUTRIGHT_CONTRACTS",
                   bar_timestamp="START_OF_MINUTE_UTC", missing_bar_fill="NONE",
                   provider="Massive Futures REST API", event_source="ONS calendar from economic_events.csv")
    atomic_json(out / "summary.json", summary)
    return summary


def collect(args, client, events):
    out = args.out / args.product / args.event_type
    reports, bars, missing = [], [], []
    print(f"{args.product} {len(events)}개 발표, 요청 간격 최소 {REQUEST_INTERVAL:g}초", flush=True)
    try:
        for index, event in enumerate(events, 1):
            t = event["event_time"]
            print(f"[{index}/{len(events)}] {t.astimezone(KST).isoformat()} 월물 조회", flush=True)
            contract = {}
            contract = select_contract(client, args.product, t)
            ticker = contract["ticker"]
            params = {"resolution": "1min", "window_start.gte": timestamp_ns(t - timedelta(minutes=30)),
                      "window_start.lt": timestamp_ns(t + timedelta(minutes=65)),
                      "limit": 1000, "sort": "window_start.asc"}
            envelopes = client.pages("/futures/v1/aggs/" + ticker, params)
            event_bars, duplicates, invalid = normalize_bars(envelopes, event, args.product, ticker)
            report, absent = coverage(event, args.product, contract, event_bars, duplicates, invalid)
            reports.append(report)
            bars.extend(event_bars)
            missing.extend(absent)
            save_outputs(out, events, reports, bars, missing, client, "RUNNING")
            print(f"  {ticker}: {len(event_bars)}/95분, 초기 33분 확보={report['initial_33_complete']}", flush=True)
    except (CollectionError, KeyboardInterrupt) as exc:
        error = "사용자가 수집을 중단했습니다." if isinstance(exc, KeyboardInterrupt) else str(exc)
        if len(reports) < index:
            report, absent = coverage(event, args.product, contract, [], error=error)
            reports.append(report)
            missing.extend(absent)
        save_outputs(out, events, reports, bars, missing, client, "BLOCKED", error)
        raise CollectionError(error) from None
    summary = save_outputs(out, events, reports, bars, missing, client, "FINISHED")
    print(json.dumps(summary, ensure_ascii=False, indent=2), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--product", choices=("M6B", "6B"), default="M6B")
    parser.add_argument("--event-type", choices=("CPI", "RETAIL_SALES"), default="CPI")
    parser.add_argument("--events", type=Path, default=PROJECT / "results" / "economic_events.csv")
    parser.add_argument("--env", type=Path, default=PROJECT / ".env")
    parser.add_argument("--out", type=Path, default=ROOT / "output")
    parser.add_argument("--start-date", type=date.fromisoformat)
    parser.add_argument("--end-date", type=date.fromisoformat)
    parser.add_argument("--max-events", type=int)
    parser.add_argument("--refresh", action="store_true", help="성공 응답 캐시도 다시 요청")
    parser.add_argument("--dry-run", action="store_true", help="대상 발표 목록만 확인")
    args = parser.parse_args()
    if args.max_events is not None and args.max_events < 1:
        parser.error("--max-events는 1 이상이어야 합니다.")
    if args.start_date and args.end_date and args.start_date > args.end_date:
        parser.error("시작일은 종료일보다 늦을 수 없습니다.")
    try:
        events = load_events(args.events, args.event_type, args.start_date, args.end_date, args.max_events)
        if not events:
            raise CollectionError("조회 조건에 해당하는 과거 발표가 없습니다.")
        if args.dry_run:
            for event in events:
                print(event["event_id"], event["event_time"].astimezone(KST).isoformat())
            print(f"대상 {len(events)}개, 일반적인 최초 요청 수 약 {2 * len(events)}회")
            return 0
        settings = read_env_settings(args.env) if args.env.exists() else {}
        key = (settings.get("MASSIVE_API_KEY") or os.getenv("MASSIVE_API_KEY", "")).strip()
        if not key:
            raise CollectionError(f"{args.env}에 MASSIVE_API_KEY가 필요합니다.")
        with collection_lock(ROOT / ".state" / "collector.lock"):
            collect(args, MassiveClient(key, refresh=args.refresh), events)
        return 0
    except (CollectionError, OSError, ValueError) as exc:
        print(f"수집 중단: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
