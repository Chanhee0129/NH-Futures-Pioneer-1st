"""Market snapshots shared by all agents (one collector, identical content, content hash recorded).

ReplaySource reveals NH 5-minute bars strictly in time order: at decision time T only bars whose END (start + 5 min)
is <= T are visible. Fills for orders created at T use bars that START at or after T.
"""
from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path

import pandas as pd

from ..settings import KST, MARKET_RAW, UTC, canonical_json, league_config, sha256_text
from . import indicators
from .specs import Spec, specs

BAR = timedelta(minutes=5)
SHOW_BARS = 12


def _bar_rows(frame: pd.DataFrame) -> list[list]:
    out = []
    for r in frame.itertuples(index=False):
        out.append([r.start_utc.tz_convert(KST).strftime("%H:%M"), float(r.open), float(r.high), float(r.low),
                    float(r.close), int(r.volume)])
    return out


def build_product_view(root: str, contract: str, spec: Spec, completed: pd.DataFrame, *, as_of: datetime,
                       bid=None, ask=None, quote_age_s=None, mode: str, cfg: dict) -> dict:
    risk, costs = cfg["risk"], cfg["costs"]
    view = {"product": root, "contract": contract, "name": spec.name,
            "spec": {"tick_size": spec.tick_size, "tick_value_usd": spec.tick_value, "multiplier": spec.multiplier,
                     "exchange": spec.exchange, "currency": "USD"}}
    if completed.empty:
        view.update(tradable=False, tradable_reason="NO_COMPLETED_BARS", last=None, indicators={})
        return view
    last_bar = completed.iloc[-1]
    bar_end = last_bar["start_utc"] + BAR
    age = (as_of.astimezone(UTC) - bar_end.to_pydatetime()).total_seconds()
    last = float(last_bar["close"])
    spread_ticks = None
    if bid is not None and ask is not None and ask >= bid:
        spread_ticks = round((ask - bid) / spec.tick_size, 2)
    reasons = []
    if age > risk["max_bar_age_seconds"]:
        reasons.append("STALE_BARS")
    if mode == "LIVE":
        if bid is None or ask is None:
            reasons.append("NO_QUOTE")
        elif spread_ticks is not None and spread_ticks > risk["max_spread_ticks"]:
            reasons.append("SPREAD_TOO_WIDE")
        if quote_age_s is not None and quote_age_s > risk["max_quote_age_seconds"]:
            reasons.append("STALE_QUOTE")
    slip = costs["replay_slippage_ticks_per_side"] if mode == "REPLAY" else costs["live_slippage_ticks_per_side"]
    est_spread = costs["replay_spread_ticks"] if spread_ticks is None else spread_ticks
    rt_cost = 2 * costs["commission_usd_per_side"] + (est_spread + 2 * slip) * spec.tick_value
    view.update({
        "last": last, "bid": bid, "ask": ask, "spread_ticks": spread_ticks,
        "quote_note": None if mode == "LIVE" else "Replay has 5-minute bars only; bid/ask not observed (1-tick spread assumed for costs).",
        "last_bar_end_kst": bar_end.tz_convert(KST).isoformat(timespec="minutes"),
        "data_age_seconds": round(age, 1), "quote_age_seconds": quote_age_s,
        "recent_volume_6bars": int(completed["volume"].tail(6).sum()),
        "bars_5m_recent": {"columns": ["time_kst_start", "open", "high", "low", "close", "volume"],
                           "rows": _bar_rows(completed.tail(SHOW_BARS))},
        "indicators": indicators.compute(completed.tail(48), spec.tick_size),
        "est_round_trip_cost_usd": round(rt_cost, 2),
        "tradable": not reasons, "tradable_reason": ",".join(reasons) or "OK",
    })
    return view


def finalize(products: dict, *, as_of: datetime, mode: str, source: str, label: str) -> dict:
    body = canonical_json(products)
    h = sha256_text(body)
    return {"snapshot_id": f"MKT-{label}-{h[:8]}", "as_of_kst": as_of.astimezone(KST).isoformat(timespec="seconds"),
            "mode": mode, "data_source": source, "content_sha256": h, "products": products,
            "indicator_definitions": indicators.INDICATOR_DEFS}


class ReplaySource:
    def __init__(self, contracts: dict[str, str], *, folder: Path | None = None, cfg: dict | None = None):
        self.cfg = cfg or league_config()
        self.specs = specs(self.cfg)
        self.contracts = contracts                      # root -> contract code
        folder = folder or (MARKET_RAW / "replay")
        self.frames: dict[str, pd.DataFrame] = {}
        for root, code in contracts.items():
            f = pd.read_parquet(folder / f"{code}.parquet")
            f["start_utc"] = pd.to_datetime(f["start_utc"], utc=True)
            f = f.sort_values("start_utc").drop_duplicates("start_utc").reset_index(drop=True)
            self.frames[root] = f

    def completed(self, root: str, as_of: datetime, lookback: int = 48) -> pd.DataFrame:
        f = self.frames[root]
        cutoff = pd.Timestamp(as_of.astimezone(UTC)) - BAR
        return f[f["start_utc"] <= cutoff].tail(lookback)

    def bars_between(self, root: str, start: datetime, end: datetime) -> pd.DataFrame:
        """Bars whose START is in [start, end)."""
        f = self.frames[root]
        s, e = pd.Timestamp(start.astimezone(UTC)), pd.Timestamp(end.astimezone(UTC))
        return f[(f["start_utc"] >= s) & (f["start_utc"] < e)]

    def snapshot(self, as_of: datetime, label: str) -> dict:
        products = {}
        for root, code in self.contracts.items():
            products[root] = build_product_view(root, code, self.specs[root], self.completed(root, as_of),
                                                as_of=as_of, mode="REPLAY", cfg=self.cfg)
        return finalize(products, as_of=as_of, mode="REPLAY", label=label,
                        source="NH DEMO chart-minute 5-minute bars (historical copy, see DATA_MANIFEST.json)")

    def day_has_window(self, day: str) -> dict:
        """Data availability check used for replay-day selection (no returns are looked at)."""
        out = {}
        d = datetime.strptime(day, "%Y-%m-%d")
        s = datetime(d.year, d.month, d.day, 15, 0, tzinfo=KST)
        e = datetime(d.year, d.month, d.day, 18, 0, tzinfo=KST)
        for root in self.contracts:
            out[root] = int(len(self.bars_between(root, s, e)))
        return out
