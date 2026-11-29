"""Independent virtual accounts (one per agent, reset to the same capital every generation)."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field

from ..market_data.specs import Spec


@dataclass
class Position:
    product: str
    contract: str
    side: str                 # LONG | SHORT
    qty: int
    entry_price: float
    entry_time: str
    stop_loss: float
    take_profit: float | None
    entry_fee: float
    decision_id: str
    trade_id: str
    status: str = "OPEN"      # OPEN | EXIT_PENDING


@dataclass
class PendingOrder:
    order_id: str
    decision_id: str
    product: str
    contract: str
    side: str
    qty: int
    entry_type: str           # MARKET | LIMIT
    limit_price: float | None
    stop_loss: float
    take_profit: float | None
    created_at: str
    expires_at: str
    purpose: str = "ENTRY"    # ENTRY | CLOSE
    state: str = "VALIDATED"


@dataclass
class VirtualAccount:
    agent_id: str
    initial_usd: float
    cash_usd: float = 0.0             # initial + realized gross - fees
    realized_gross_usd: float = 0.0
    fees_usd: float = 0.0
    position: Position | None = None
    pending: list[PendingOrder] = field(default_factory=list)
    entries_today: int = 0
    trades_closed: int = 0
    last_mark: float | None = None
    peak_equity: float = 0.0
    max_drawdown_usd: float = 0.0

    def __post_init__(self):
        if not self.cash_usd:
            self.cash_usd = self.initial_usd
        self.peak_equity = self.peak_equity or self.initial_usd

    @property
    def realized_net_usd(self) -> float:
        return round(self.realized_gross_usd - self.fees_usd, 6)

    def unrealized(self, spec: Spec | None, mark: float | None) -> float:
        if not self.position or spec is None or mark is None:
            return 0.0
        return spec.pnl(self.position.side, self.position.entry_price, mark, self.position.qty)

    def equity(self, spec: Spec | None = None, mark: float | None = None) -> float:
        return round(self.cash_usd + self.unrealized(spec, mark), 6)

    def update_drawdown(self, equity: float):
        self.peak_equity = max(self.peak_equity, equity)
        self.max_drawdown_usd = round(max(self.max_drawdown_usd, self.peak_equity - equity), 6)

    def open(self, pos: Position):
        if self.position is not None:
            raise ValueError("account already has a position (no averaging / pyramiding)")
        if pos.qty != 1:
            raise ValueError("only 1-contract positions are allowed")
        self.position = pos
        self.fees_usd = round(self.fees_usd + pos.entry_fee, 6)
        self.cash_usd = round(self.cash_usd - pos.entry_fee, 6)
        self.entries_today += 1

    def close(self, spec: Spec, exit_price: float, exit_fee: float) -> dict:
        pos = self.position
        if pos is None:
            raise ValueError("no position to close")
        gross = spec.pnl(pos.side, pos.entry_price, exit_price, pos.qty)
        self.realized_gross_usd = round(self.realized_gross_usd + gross, 6)
        self.fees_usd = round(self.fees_usd + exit_fee, 6)
        self.cash_usd = round(self.cash_usd + gross - exit_fee, 6)
        self.position = None
        self.trades_closed += 1
        return {"gross_usd": gross, "fees_usd": round(pos.entry_fee + exit_fee, 6),
                "net_usd": round(gross - pos.entry_fee - exit_fee, 6)}

    def to_dict(self) -> dict:
        d = asdict(self)
        d["realized_net_usd"] = self.realized_net_usd
        return d
