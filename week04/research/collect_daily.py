"""Read-only collector of NH domestic DEMO daily closes (same contract, no roll).

    python -X utf8 -m week04.research.collect_daily --symbols A116B000,A056B000

`chart-daily` treats the end date as exclusive, so the request ends today and today's
partial row is dropped. One request per symbol.
"""
from __future__ import annotations

import argparse
import csv
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path

from .nh_readonly import NHReadOnly, ReadOnlyError

WEEK04 = Path(__file__).resolve().parents[1]
DEFAULT_OUT = WEEK04 / "data" / "research" / "daily_bars"
KST = timezone(timedelta(hours=9))


def parse_daily(rows, today):
    out = {}
    for row in rows:
        day = str(row.get("occurs1_ref_dt", ""))
        if len(day) != 8 or not day.isdigit():
            continue
        iso = f"{day[:4]}-{day[4:6]}-{day[6:]}"
        if iso >= today:
            continue
        try:
            close = float(str(row.get("occurs1_close_pric")).strip().rstrip("."))
            volume = int(float(str(row.get("occurs1_cum_trd_qty", "0")).strip() or 0))
        except (TypeError, ValueError):
            continue
        if close > 0 and volume >= 0:
            out[iso] = (close, volume)
    return [(day, *out[day]) for day in sorted(out)]


def collect(symbols, out=DEFAULT_OUT, *, calendar_days=200, env_file=None):
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    nh = NHReadOnly(env_file, min_interval=1.0)
    now = datetime.now(KST)
    start, today = (now - timedelta(days=calendar_days)).strftime("%Y%m%d"), now.strftime("%Y-%m-%d")
    report = {}
    for symbol in symbols:
        body = {"nght_tp": "1", "sym": symbol, "inq_strt_dt": start, "inq_ed_dt": now.strftime("%Y%m%d"),
                "req_qty": "300", "cidx_yn": "0", "nxt_key": "99999999", "fut_cidx_exp_mod": "0"}
        try:
            rows = parse_daily(nh.rows("/trade/v1/domestic/chart-daily", body), today)
        except ReadOnlyError as exc:
            report[symbol] = {"status": "failed", "reason": exc.category, "http_status": exc.http_status}
            continue
        if not rows:
            report[symbol] = {"status": "empty"}
            continue
        with (out / f"{symbol}.csv").open("w", encoding="utf-8", newline="") as stream:
            writer = csv.writer(stream)
            writer.writerow(["symbol", "date", "close", "volume"])
            writer.writerows([symbol, *row] for row in rows)
        traded = [row for row in rows if row[2] > 0]
        report[symbol] = {"status": "available", "rows": len(rows), "traded_days": len(traded),
                          "first_traded": traded[0][0] if traded else None, "last": rows[-1][0],
                          "collected_at": now.isoformat(timespec="seconds")}
    (out / "manifest.json").write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description="NH 국내 DEMO 일봉 수집(읽기 전용)")
    parser.add_argument("--symbols", required=True)
    parser.add_argument("--out", default=str(DEFAULT_OUT))
    args = parser.parse_args(argv)
    report = collect([s.strip() for s in args.symbols.split(",") if s.strip()], args.out)
    print(json.dumps(report, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
