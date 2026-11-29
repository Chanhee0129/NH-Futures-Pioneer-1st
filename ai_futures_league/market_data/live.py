"""Shared live market collector (one NH read client for all agents; agents never call NH themselves)."""
from __future__ import annotations

import threading
from datetime import datetime, timedelta

import pandas as pd

from ..settings import KST, UTC, league_config
from .snapshot import BAR, build_product_view, finalize
from .specs import specs as load_specs


def parse_minute_rows(rows: list[dict], now: datetime) -> pd.DataFrame:
    """NH overseas chart-minute rows -> completed bars (start time = KST bar start, as verified in week05/06)."""
    out = {}
    for r in rows:
        day = str(r.get("occurs1_ref_dt") or r.get("occurs1_dt") or "").strip()
        clock = str(r.get("occurs1_exch_tm") or r.get("occurs1_tm") or "").strip().zfill(6)
        try:
            start = datetime.strptime(day + clock, "%Y%m%d%H%M%S").replace(tzinfo=KST)
            o, h, l, c = (float(str(r.get(f"occurs1_{k}_pric")).replace(",", "")) for k in ("open", "high", "low", "close"))
            v = float(str(r.get("occurs1_cum_trd_qty") or 0).replace(",", ""))
        except (ValueError, TypeError):
            continue
        if not (l <= min(o, c) <= max(o, c) <= h) or l <= 0:
            continue
        out[start] = {"start_utc": pd.Timestamp(start.astimezone(UTC)), "open": o, "high": h, "low": l, "close": c,
                      "volume": v}
    frame = pd.DataFrame(sorted(out.values(), key=lambda x: x["start_utc"]),
                         columns=["start_utc", "open", "high", "low", "close", "volume"])
    if frame.empty:
        return frame
    cutoff = pd.Timestamp(now.astimezone(UTC)) - BAR
    return frame[frame["start_utc"] <= cutoff].reset_index(drop=True)


def quote_age_seconds(qt_rcv_tm: str, received: datetime) -> float | None:
    t = str(qt_rcv_tm or "").strip().zfill(6)
    try:
        wall = datetime.strptime(t, "%H%M%S").time()
    except ValueError:
        return None
    local = received.astimezone(KST)
    # The quote carries only HH:MM:SS. Take the most recent wall-clock occurrence that is not in the future
    # (2 s clock tolerance), so a stale weekend quote reads as hours old - never as a negative/"fresh" age.
    stamps = [datetime.combine(local.date() + timedelta(days=d), wall, KST) for d in (-1, 0, 1)]
    past = [s for s in stamps if (s - local).total_seconds() <= 2]
    best = max(past)
    return round(max(0.0, (local - best).total_seconds()), 1)


class LiveMarket:
    def __init__(self, client, contracts: dict[str, str], exchanges: dict[str, str], cfg: dict | None = None):
        self.client, self.contracts, self.exch = client, contracts, exchanges
        self.cfg = cfg or league_config()
        self.specs = load_specs(self.cfg)
        self.lock = threading.Lock()
        self.last_quotes: dict[str, dict] = {}

    def quotes(self) -> dict[str, dict]:
        out = {}
        with self.lock:
            for root, code in self.contracts.items():
                try:
                    b = self.client.book(self.exch[root], code)
                    age = quote_age_seconds(b["quote_time_kst"], datetime.now(KST))
                    ok = bool(b["bid"] and b["ask"] and b["ask"] >= b["bid"] and age is not None
                              and age <= self.cfg["risk"]["max_quote_age_seconds"])
                    out[root] = {**b, "age_s": age, "ok": ok}
                except Exception as e:
                    out[root] = {"ok": False, "error": type(e).__name__}
        self.last_quotes = out
        return out

    def snapshot(self, as_of: datetime, label: str) -> dict:
        now = datetime.now(KST)
        products = {}
        with self.lock:
            for root, code in self.contracts.items():
                bars = pd.DataFrame(columns=["start_utc", "open", "high", "low", "close", "volume"])
                bid = ask = age = None
                try:
                    rows = self.client.minute_bars(self.exch[root], code, minutes=5, pages=1)
                    bars = parse_minute_rows(rows, now).tail(48)
                except Exception:
                    pass
                try:
                    b = self.client.book(self.exch[root], code)
                    bid, ask = b["bid"], b["ask"]
                    age = quote_age_seconds(b["quote_time_kst"], datetime.now(KST))
                except Exception:
                    pass
                products[root] = build_product_view(root, code, self.specs[root], bars, as_of=now, bid=bid, ask=ask,
                                                    quote_age_s=age, mode="LIVE", cfg=self.cfg)
        return finalize(products, as_of=now, mode="LIVE", label=label,
                        source="NH DEMO REST chart-minute (5m) + bid-price, shared collector")
