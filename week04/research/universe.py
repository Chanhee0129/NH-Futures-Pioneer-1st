"""Tradable-universe scan of NH domestic DEMO futures boards (read-only, no orders).

One `price-all-futures` request per product code, sequential and paced. The scan
records what the broker actually lists and quotes right now; it selects nothing.

    python -X utf8 -m week04.research.universe --out week04/results/cost_aware/futures_board.csv
"""
from __future__ import annotations

import argparse
import csv
from datetime import datetime, timedelta, timezone
from pathlib import Path
import re

from .backtest import krx_stock_futures_tick
from .nh_readonly import NHReadOnly, ReadOnlyError

KST = timezone(timedelta(hours=9))
INDEX_PRODUCTS = {  # product code -> (label, multiplier, tick). From /domestic/product-detail.
    "01": ("KOSPI200", 250_000.0, 0.05), "05": ("MINI_KOSPI200", 50_000.0, 0.02),
    "06": ("KOSDAQ150", 10_000.0, 0.1), "08": ("KRX300", 50_000.0, 0.2),
}
HEADER = ["scanned_at", "product_code", "kind", "symbol", "name", "contract_month", "last_trading_day",
          "last", "bid", "ask", "bid_qty", "ask_qty", "volume", "open_interest", "multiplier", "tick",
          "tick_bps", "quoted_spread_ticks", "quoted_spread_bps", "contract_notional_krw", "traded_value_krw"]
_MONTH = re.compile(r"(20[0-9]{4})")


def _number(value):
    try:
        return float(str(value).strip())
    except (TypeError, ValueError):
        return None


def board_rows(nh, code, scanned_at):
    rows = []
    for row in nh.rows("/trade/v1/domestic/price-all-futures", {"prd": code}):
        symbol, name = row.get("occurs1_sym_exch"), str(row.get("occurs1_sym_nm", "")).strip()
        last, bid, ask = (_number(row.get(f"occurs1_{key}_pric")) for key in ("last", "bid", "ask"))
        if not symbol or not last or last <= 0:
            continue
        if code in INDEX_PRODUCTS:
            kind, (_, multiplier, tick) = "index", INDEX_PRODUCTS[code]
        else:
            kind, multiplier, tick = "stock", 10.0, krx_stock_futures_tick(last)
            match = re.search(r"\(\s*([0-9.]+)\s*\)", name)
            if match:
                multiplier = float(match.group(1))
        month = _MONTH.search(name)
        volume = _number(row.get("occurs1_trd_qty")) or 0.0
        quoted = (ask - bid) if bid and ask and ask > bid else None
        rows.append([scanned_at, code, kind, symbol, re.sub(r"\s+", " ", name), month.group(1) if month else None,
                     row.get("occurs1_lst_trd_dt"), last, bid, ask, _number(row.get("occurs1_bid_qty")),
                     _number(row.get("occurs1_ask_qty")), volume, _number(row.get("occurs1_opint")), multiplier, tick,
                     round(tick / last * 1e4, 3), None if quoted is None else round(quoted / tick, 2),
                     None if quoted is None else round(quoted / last * 1e4, 3),
                     round(last * multiplier), round(last * multiplier * volume)])
    return rows


def product_codes():
    """Two-character product codes as used in the symbol (A + code + month + '000')."""
    alphabet = "0123456789ABCDEFGHJKLMNPQRSTVWXYZ"
    return [a + b for a in alphabet for b in alphabet]


def scan(out, *, env_file=None, pause=0.5, codes=None, log=print):
    nh = NHReadOnly(env_file, min_interval=pause)
    scanned_at = datetime.now(KST).isoformat(timespec="seconds")
    rows, listed, failures = [], 0, 0
    for code in codes or product_codes():
        try:
            part = board_rows(nh, code, scanned_at)
        except ReadOnlyError as exc:
            if exc.http_status not in (400, 404):
                failures += 1
            continue
        if part:
            listed += 1
            rows.extend(part)
    Path(out).parent.mkdir(parents=True, exist_ok=True)
    with Path(out).open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(HEADER)
        writer.writerows(rows)
    log(f"products listed {listed}, contracts {len(rows)}, requests {nh.requests}, other failures {failures}")
    return rows


def main(argv=None):
    parser = argparse.ArgumentParser(description="NH 국내 선물 시세판 스캔(읽기 전용)")
    parser.add_argument("--out", required=True)
    parser.add_argument("--pause", type=float, default=0.5)
    parser.add_argument("--codes", help="쉼표로 구분한 상품코드만 조회")
    args = parser.parse_args(argv)
    scan(args.out, pause=args.pause, codes=args.codes.split(",") if args.codes else None)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
