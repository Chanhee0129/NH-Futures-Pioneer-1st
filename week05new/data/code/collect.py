"""Massive에서 MGC의 한국시간 OHLCV를 수집한다."""
import argparse
import csv
from datetime import date, datetime, time as day_time, timedelta, timezone
from email.utils import parsedate_to_datetime
import hashlib
import io
import json
import math
from pathlib import Path
import re
import sys
import time
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

ROOT = Path(__file__).resolve().parents[2]
API = "https://api.massive.com"
UTC = timezone.utc
KST = timezone(timedelta(hours=9))
EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
FIELDS = ("ticker", "start_kst", "end_kst", "start_utc", "open", "high",
          "low", "close", "volume", "transactions")


class CollectionError(RuntimeError):
    pass


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def api_key():
    for line in (ROOT / ".env").read_text(encoding="utf-8-sig").splitlines():
        name, separator, value = line.strip().removeprefix("export ").partition("=")
        if separator and name.strip() == "MASSIVE_API_KEY":
            value = value.strip()
            if value.startswith(('"', "'")):
                quote = value[0]
                value, closed, tail = value[1:].partition(quote)
                if not closed or (tail.strip() and not tail.strip().startswith("#")):
                    raise CollectionError("MASSIVE_API_KEY의 따옴표를 확인하세요.")
            else:
                value = re.split(r"\s+#", value, maxsplit=1)[0].strip()
            if value:
                return value
    raise CollectionError("week05new/.env에 MASSIVE_API_KEY가 필요합니다.")


def clean_url(url):
    parts = urlsplit(url)
    if (parts.scheme != "https" or parts.netloc != "api.massive.com"
            or not parts.path.startswith("/futures/v1/")):
        raise CollectionError("예상하지 못한 API 페이지 주소입니다.")
    query = [(k, v) for k, v in parse_qsl(parts.query)
             if k.lower() not in {"apikey", "api_key", "token", "access_token"}]
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(query), ""))


def sanitized(value, secret):
    if isinstance(value, dict):
        return {k: sanitized(v, secret) for k, v in value.items()
                if k.lower() not in {"apikey", "api_key", "authorization", "access_token"}}
    if isinstance(value, list):
        return [sanitized(v, secret) for v in value]
    if isinstance(value, str):
        if value.startswith(API + "/futures/v1/"):
            value = clean_url(value)
        return value.replace(secret, "[비공개]")
    return value


class Client:
    def __init__(self, secret):
        self.secret = secret
        self.next_request = 0.0
        self.requests = []
        self.opener = build_opener(NoRedirect())

    def get(self, path, params=None):
        url = path if path.startswith("https://") else API + path
        if params:
            url += "?" + urlencode(params)
        url = clean_url(url)
        for attempt in range(3):
            while time.monotonic() < self.next_request:
                time.sleep(min(20, self.next_request - time.monotonic()))
            self.next_request = time.monotonic() + 13
            request = Request(url, headers={"Authorization": "Bearer " + self.secret,
                                           "User-Agent": "Week05GoldData/1.0"})
            record = {"url": url, "requested_at_utc": datetime.now(UTC).isoformat()}
            self.requests.append(record)
            print(f"Massive 요청 {len(self.requests)}: {urlsplit(url).path}", flush=True)
            try:
                with self.opener.open(request, timeout=25) as response:
                    record["http_status"] = response.status
                    payload = sanitized(json.load(response), self.secret)
                if (payload.get("status", "OK") not in {"OK", "DELAYED"}
                        or not isinstance(payload.get("results"), list)):
                    raise CollectionError("API 응답 상태 또는 데이터 형식이 예상과 다릅니다.")
                return payload
            except HTTPError as exc:
                record["http_status"] = exc.code
                retry_after = exc.headers.get("Retry-After", "65")
                exc.close()
                if exc.code == 429 and attempt < 2:
                    try:
                        delay = float(retry_after)
                    except ValueError:
                        try:
                            delay = (parsedate_to_datetime(retry_after)
                                     - datetime.now(UTC)).total_seconds()
                        except (ValueError, TypeError, OverflowError):
                            delay = 65
                    delay = max(65, delay)
                    self.next_request = time.monotonic() + delay
                    print(f"호출 제한으로 {delay:g}초 후 재시도합니다.", flush=True)
                elif exc.code in {500, 502, 503, 504} and attempt < 2:
                    continue
                else:
                    raise CollectionError(f"Massive HTTP {exc.code}: 수집을 중단했습니다.") from None
            except (URLError, TimeoutError, OSError):
                raise CollectionError("Massive 연결에 실패했습니다. 네트워크 또는 시간 초과를 확인하세요.") from None
        raise CollectionError("API 요청을 완료하지 못했습니다.")

    def pages(self, path, params):
        pages, seen = [], set()
        for _ in range(20):
            payload = self.get(path, params)
            pages.append(payload)
            next_url = payload.get("next_url")
            if not next_url:
                return pages
            path, params = clean_url(next_url), None
            if path in seen:
                raise CollectionError("API 페이지 주소가 반복되었습니다.")
            seen.add(path)
        raise CollectionError("하루 수집의 예상 페이지 수를 초과했습니다.")


def nanoseconds(moment):
    delta = moment.astimezone(UTC) - EPOCH
    return str((delta.days * 86400 + delta.seconds) * 1_000_000_000)


def normalize(pages, symbol, start, end, minutes):
    rows = {}
    for page in pages:
        for raw in page["results"]:
            ns = int(raw["window_start"])
            moment = EPOCH + timedelta(microseconds=ns // 1000)
            values = [float(raw[k]) for k in ("open", "high", "low", "close", "volume")]
            opening, high, low, close, volume = values
            if (ns % (minutes * 60_000_000_000) or not start <= moment < end
                    or raw.get("ticker", symbol) != symbol
                    or not all(math.isfinite(v) and v > 0 for v in values[:4])
                    or not math.isfinite(volume) or volume < 0 or not volume.is_integer()
                    or not low <= min(opening, close) <= max(opening, close) <= high):
                raise CollectionError("봉의 시간·가격·거래량 검증에 실패했습니다.")
            row = dict(ticker=symbol, start_kst=moment.astimezone(KST).isoformat(),
                       end_kst=(moment + timedelta(minutes=minutes)).astimezone(KST).isoformat(),
                       start_utc=moment.isoformat(), open=opening, high=high, low=low,
                       close=close, volume=int(volume), transactions=raw.get("transactions", ""))
            if moment in rows:
                raise CollectionError("동일 시각의 봉이 중복되었습니다.")
            rows[moment] = row
    if not rows:
        raise CollectionError("조회 범위에 반환된 봉이 없습니다.")
    return [rows[t] for t in sorted(rows)]


def target_dates(last_day, count):
    if count == 1:
        return [last_day], None
    reference = ROOT / "data" / "reference" / f"contract_check_{last_day}_{count}sessions.json"
    if not reference.exists():
        raise CollectionError("동일 기간의 --check-contracts 점검을 먼저 실행하세요.")
    audit = json.loads(reference.read_text(encoding="utf-8"))
    days = sorted(date.fromisoformat(row["session_end_date"]) for row in audit["daily_comparison"])
    if (not audit["summary"]["all_requested_weekdays_observed"] or len(days) != count
            or len(set(days)) != count or days[-1] != last_day):
        raise CollectionError("월물 점검 자료의 거래일 목록을 확인하세요.")
    return days, str(reference.relative_to(ROOT))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--date", type=date.fromisoformat, required=True, help="한국시간 날짜 YYYY-MM-DD")
    parser.add_argument("--symbol", default="MGCZ6", help="Massive 월물 코드; 기본 MGCZ6(2026년 12월물)")
    parser.add_argument("--interval", choices=("5min", "1min"), default="5min")
    parser.add_argument("--trading-days", type=int, default=1, help="마지막 날짜까지 수집할 거래일 수")
    parser.add_argument("--refresh", action="store_true", help="저장된 같은 날짜 자료를 다시 요청")
    args = parser.parse_args()
    try:
        if not re.fullmatch(r"MGC[FGHJKMNQUVXZ]\d{1,2}", args.symbol):
            raise CollectionError("MGC 월물 코드를 확인하세요.")
        if not 1 <= args.trading_days <= 120:
            raise CollectionError("수집 일수는 1~120일로 지정하세요.")
        days, calendar_reference = target_dates(args.date, args.trading_days)
        start = datetime.combine(days[0], day_time(), KST)
        end = datetime.combine(args.date + timedelta(days=1), day_time(), KST)
        if end.astimezone(UTC) > datetime.now(UTC) - timedelta(hours=8):
            raise CollectionError("무료 요금제의 8시간 제한 이후에 하루 전체를 받을 수 있습니다.")
        minutes = int(args.interval.removesuffix("min"))
        output_dir = ROOT / "data" / f"bars_{args.interval}"
        output_dir.mkdir(parents=True, exist_ok=True)
        date_label = str(args.date) if len(days) == 1 else f"{days[0]}_{days[-1]}"
        stem = output_dir / f"{args.symbol}_{date_label}_{args.interval}"
        csv_path, json_path = stem.with_suffix(".csv"), stem.with_suffix(".json")
        if csv_path.exists() and json_path.exists() and not args.refresh:
            cached = json.loads(json_path.read_text(encoding="utf-8"))
            if cached["metadata"]["csv_sha256"] == hashlib.sha256(csv_path.read_bytes()).hexdigest():
                print("저장된 자료를 사용합니다. API를 호출하지 않았습니다.")
                metadata = cached["metadata"]
                summary = {k: metadata[k] for k in (
                    "ticker", "interval", "trading_days", "bars", "volume_contracts",
                    "first_bar_kst", "last_bar_kst") if k in metadata}
                summary["api_requests_this_run"] = 0
                print(json.dumps(summary, ensure_ascii=False, indent=2))
                return 0
        client = Client(api_key())
        contract_pages = client.pages("/futures/v1/contracts", {
            "date": args.date.isoformat(), "ticker": args.symbol, "limit": 1000})
        contracts = [r for page in contract_pages for r in page["results"]
                     if r.get("ticker") == args.symbol and r.get("product_code") == "MGC"]
        if len(contracts) != 1 or not contracts[0].get("active"):
            raise CollectionError("해당 날짜에 거래 가능한 MGC 월물 정보를 확인하지 못했습니다.")
        if (date.fromisoformat(contracts[0]["first_trade_date"]) > days[0]
                or date.fromisoformat(contracts[0]["last_trade_date"]) < days[-1]):
            raise CollectionError("지정한 월물이 전체 수집 기간에 거래 가능하지 않습니다.")
        pages = client.pages("/futures/v1/aggs/" + args.symbol, {
            "resolution": args.interval, "window_start.gte": nanoseconds(start),
            "window_start.lt": nanoseconds(end), "limit": 50000, "sort": "window_start.asc"})
        range_rows = normalize(pages, args.symbol, start, end, minutes)
        selected_days = {day.isoformat() for day in days}
        rows = [r for r in range_rows if r["start_kst"][:10] in selected_days]
        observed_days = {r["start_kst"][:10] for r in rows}
        if observed_days != selected_days:
            raise CollectionError("일부 대상 거래일의 봉이 하나도 반환되지 않았습니다.")
        observed = {r["start_kst"] for r in rows}
        slots = [datetime.combine(day, day_time(), KST) + timedelta(minutes=i)
                 for day in days for i in range(0, 1440, minutes)]
        absent = [t.isoformat() for t in slots if t.isoformat() not in observed]
        stream = io.StringIO(newline="")
        writer = csv.DictWriter(stream, fieldnames=FIELDS)
        writer.writeheader()
        writer.writerows(rows)
        csv_bytes = stream.getvalue().encode("utf-8-sig")
        metadata = dict(provider="Massive Futures REST API", product="MGC", ticker=args.symbol,
                        interval=args.interval, contract=contracts[0],
                        start_kst_inclusive=start.isoformat(), end_kst_exclusive=end.isoformat(),
                        start_utc_inclusive=start.astimezone(UTC).isoformat(),
                        end_utc_exclusive=end.astimezone(UTC).isoformat(),
                        collected_at_utc=datetime.now(UTC).isoformat(),
                        all_pages_received=True, bars=len(rows), calendar_slots=len(slots),
                        trading_days=len(days), target_dates_kst=sorted(selected_days),
                        date_basis="KST_CALENDAR_DATES_FROM_VERIFIED_SESSION_DATE_LIST",
                        calendar_reference=calendar_reference,
                        excluded_non_target_bars=len(range_rows) - len(rows),
                        unobserved_slots=len(absent), unobserved_starts_kst=absent,
                        gap_note="미생성 봉을 채우지 않음. 휴장·무거래 원인은 별도 확인 필요.",
                        timestamp_basis="START_OF_INTERVAL", volume_contracts=sum(r["volume"] for r in rows),
                        first_bar_kst=rows[0]["start_kst"], last_bar_kst=rows[-1]["start_kst"],
                        csv_sha256=hashlib.sha256(csv_bytes).hexdigest(),
                        requests_sent=len(client.requests), minimum_request_interval_seconds=13)
        document = dict(metadata=metadata, requests=client.requests,
                        contract_pages=contract_pages, aggregate_pages=pages)
        # 원본과 CSV 두 파일만 남긴다. 인증 헤더와 키는 저장하지 않는다.
        for path, content in ((csv_path, csv_bytes), (json_path, json.dumps(
                document, ensure_ascii=False, indent=2, allow_nan=False).encode("utf-8"))):
            temporary = path.with_suffix(path.suffix + ".tmp")
            try:
                temporary.write_bytes(content)
                temporary.replace(path)
            finally:
                temporary.unlink(missing_ok=True)
        print(json.dumps({k: metadata[k] for k in (
            "ticker", "interval", "trading_days", "bars", "calendar_slots", "unobserved_slots", "volume_contracts",
            "first_bar_kst", "last_bar_kst", "requests_sent")}, ensure_ascii=False, indent=2))
        print(f"저장: {csv_path}\n원본·수집정보: {json_path}")
        return 0
    except (CollectionError, OSError, ValueError, KeyError, TypeError) as exc:
        message = str(exc) if isinstance(exc, CollectionError) else type(exc).__name__
        print(f"수집 중단: {message}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("수집을 중단했습니다.", file=sys.stderr)
        return 130
