"""Contract specifications used by every engine (virtual and NH DEMO).

Values come from configs/league.json and were cross-checked against NH DEMO product-detail on 2026-11-30
(reports/nh_checks/). `verify_against_check` re-runs that comparison so a changed NH spec blocks trading.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

from ..settings import league_config


@dataclass(frozen=True)
class Spec:
    root: str
    name: str
    tick_size: float
    tick_value: float
    multiplier: float
    exchange: str

    def ticks(self, price_diff: float) -> float:
        return price_diff / self.tick_size

    def on_grid(self, price: float) -> bool:
        q = price / self.tick_size
        return abs(q - round(q)) < 1e-6

    def round_to_tick(self, price: float) -> float:
        return round(round(price / self.tick_size) * self.tick_size, 10)

    def pnl(self, side: str, entry: float, exit_: float, qty: int = 1) -> float:
        """Gross PnL in USD. side LONG profits when exit > entry; SHORT when exit < entry."""
        sign = 1 if side == "LONG" else -1
        return round(sign * (exit_ - entry) * self.multiplier * qty, 6)


def specs(cfg: dict | None = None) -> dict[str, Spec]:
    cfg = cfg or league_config()
    out = {}
    for c in cfg["universe"]["candidates"]:
        s = Spec(c["root"], c["name"], float(c["tick_size"]), float(c["tick_value"]), float(c["multiplier"]),
                 c["exchange"])
        if not math.isclose(s.tick_value, s.tick_size * s.multiplier, rel_tol=1e-9):
            raise ValueError(f"inconsistent spec for {s.root}: tick_value != tick_size * multiplier")
        out[s.root] = s
    return out


def verify_against_check(check: dict, cfg: dict | None = None) -> dict:
    """Compare frozen specs with an NH product-detail check. Returns {root: ok|mismatch reason}."""
    result = {}
    for root, s in specs(cfg).items():
        live = (check.get("roots", {}).get(root) or {}).get("spec")
        if not live:
            result[root] = "MISSING_LIVE_SPEC"
            continue
        ok = (math.isclose(live["tick_size"], s.tick_size) and math.isclose(live["tick_value"], s.tick_value)
              and math.isclose(live["contract_unit"], s.multiplier) and live.get("currency") == "USD")
        result[root] = "OK" if ok else f"MISMATCH live={live}"
    return result
