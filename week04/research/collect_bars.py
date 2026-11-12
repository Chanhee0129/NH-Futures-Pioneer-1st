"""Read-only collector of NH domestic DEMO 1-minute bars for factor research.

One chart-minute request per (symbol, session). No orders, no account calls.
Existing files are never re-requested, so the script is safe to re-run.

    python -X utf8 -m week04.research.collect_bars --symbols A116C000,A506C000 --weekdays 20
"""
from __future__ import annotations

import argparse
import csv
from datetime import date, datetime, timedelta
import json
from pathlib import Path
import sys
import time

WEEK04 = Path(__file__).resolve().parents[1]
ENGINE = WEEK04 / "Opportunity Engine"
if str(ENGINE) not in sys.path:
    sys.path.insert(0, str(ENGINE))

from opportunity.environment import load_live_environment  # noqa: E402
from opportunity.history import HistoryHTTP, _request_body  # noqa: E402
from opportunity.models import KST  # noqa: E402
from opportunity.nh_websocket import DemoSessionProvider  # noqa: E402

DEFAULT_OUT = WEEK04 / "data" / "research" / "minute_bars"
FIELDS = ("symbol", "date", "time", "open", "high", "low", "close", "volume", "open_interest")


def _number(value):
    text = str(value).strip().rstrip(".")
    return float(text) if text else None


def parse_rows(symbol, rows, day):
    """Keep only well-formed regular-session bars of the requested date."""
    parsed = {}
    for row in rows:
        if not isinstance(row, dict) or row.get("occurs1_ref_dt") != day.strftime("%Y%m%d"):
            continue
        stamp = row.get("occurs1_exch_tm")
        if not isinstance(stamp, str) or len(stamp) != 6 or not stamp.isdigit() or stamp[4:] != "00":
            continue
        if not "090000" <= stamp <= "154500":
            continue
        try:
            values = [_number(row.get(f"occurs1_{key}_pric")) for key in ("open", "high", "low", "close")]
            volume = int(float(str(row.get("occurs1_cum_trd_qty", "")).strip() or 0))
            opint = _number(row.get("occurs1_opint"))
        except (TypeError, ValueError):
            continue
        if any(value is None or value <= 0 for value in values) or volume < 0:
            continue
        parsed[stamp] = (symbol, day.isoformat(), f"{stamp[:2]}:{stamp[2:4]}", *values, volume, opint)
    return [parsed[key] for key in sorted(parsed)]


def previous_weekdays(today, count):
    day, result = today, []
    while len(result) < count:
        day -= timedelta(days=1)
        if day.weekday() < 5:
            result.append(day)
    return result


def collect(symbols, days, out, env_file, *, timeout=30.0, pause=0.4):
    out.mkdir(parents=True, exist_ok=True)
    manifest_path = out / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8")) if manifest_path.exists() else {}
    credentials = load_live_environment(WEEK04 / ".env", env_file=env_file)
    token = DemoSessionProvider(environ=credentials).get_access_token()
    requests = 0
    for symbol in symbols:
        http = HistoryHTTP((symbol, "A000X000"), timeout=timeout)
        for day in days:
            key = f"{symbol}_{day.isoformat()}"
            path = out / f"{key}.csv"
            if path.exists() or manifest.get(key, {}).get("status") == "empty":
                continue
            entry = {"symbol": symbol, "date": day.isoformat(), "requested_at": datetime.now(KST).isoformat()}
            try:
                requests += 1
                response = http.fetch_chart(_request_body(symbol, day, "99999999", "090000", "154500"), token)
                rows = parse_rows(symbol, response.get("Occurs1") or [], day)
                if rows:
                    with path.open("w", encoding="utf-8", newline="") as stream:
                        writer = csv.writer(stream)
                        writer.writerow(FIELDS)
                        writer.writerows(rows)
                    entry.update(status="available", rows=len(rows), first=rows[0][2], last=rows[-1][2])
                else:
                    entry.update(status="empty", rows=0)
            except Exception as exc:  # category only: bodies may contain credentials
                entry.update(status="failed", reason=getattr(exc, "category", type(exc).__name__),
                             http_status=getattr(exc, "http_status", None))
            manifest[key] = entry
            manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=1, sort_keys=True),
                                     encoding="utf-8")
            print(json.dumps(entry, ensure_ascii=False), flush=True)
            time.sleep(pause)
    return {"requests": requests, "orders_sent": 0, "files": len(list(out.glob("*.csv")))}


def main(argv=None):
    parser = argparse.ArgumentParser(description="NH 국내 DEMO 1분봉 연구용 수집(읽기 전용)")
    parser.add_argument("--symbols", required=True, help="쉼표로 구분한 종목코드")
    parser.add_argument("--weekdays", type=int, default=20, help="오늘 이전 평일 수")
    parser.add_argument("--dates", help="쉼표로 구분한 YYYY-MM-DD. 지정하면 --weekdays 대신 사용")
    parser.add_argument("--pause", type=float, default=0.4, help="요청 간 대기(초)")
    parser.add_argument("--out", default=str(DEFAULT_OUT))
    parser.add_argument("--env-file", default=str(WEEK04 / ".env"))
    args = parser.parse_args(argv)
    if args.dates:
        days = [date.fromisoformat(value) for value in args.dates.split(",")]
    else:
        days = previous_weekdays(datetime.now(KST).date(), args.weekdays)
    summary = collect([value.strip() for value in args.symbols.split(",") if value.strip()],
                      days, Path(args.out), args.env_file, pause=args.pause)
    print(json.dumps(summary, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
