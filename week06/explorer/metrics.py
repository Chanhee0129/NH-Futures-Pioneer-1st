"""원장·백테스트·배수 산정 결과에서 화면 수치를 계산한다. 숫자를 하드코딩하지 않는다."""
from __future__ import annotations

import csv
from decimal import Decimal, ROUND_HALF_UP
import io
import json
from pathlib import Path

from .event_schema import parse_time

TICK = Decimal("0.10")
TICK_VALUE_USD = Decimal("1")  # MGC 0.10 = $1
# 엔진 _day_net()의 추정 왕복 수수료(engine.ROUND_TRIP_FEE_USD). 실제 부과 수수료가 아니다.
LIVE_FEE_ESTIMATE_USD = Decimal("4")
SESSION_WINDOWS = [  # risk.SESSION_ATR와 같은 경계(테스트에서 대조)
    {"window": "morning", "from": "07:00", "to": "19:59", "stop": "1.2258", "target": "1.8672",
     "calibrated": "09:00~12:00"},
    {"window": "evening", "from": "20:00", "to": "23:30", "stop": "1.2956", "target": "1.9547",
     "calibrated": "21:00~24:00"},
]


def dec(value) -> Decimal | None:
    if value in (None, ""):
        return None
    try:
        result = Decimal(str(value))
    except Exception:
        return None
    return result if result.is_finite() else None


def ticks(diff: Decimal | None) -> int | None:
    if diff is None:
        return None
    return int((diff / TICK).quantize(Decimal(1), rounding=ROUND_HALF_UP))


def exit_levels(side: str, entry, stop_ticks, target_ticks):
    """risk.exit_levels와 같은 식: 실제 체결가 ± 틱 거리 × 0.10."""
    entry = dec(entry)
    if entry is None or side not in ("LONG", "SHORT") or not isinstance(stop_ticks, int) \
            or not isinstance(target_ticks, int) or min(stop_ticks, target_ticks) <= 0:
        return None
    direction = 1 if side == "LONG" else -1
    return entry - direction * stop_ticks * TICK, entry + direction * target_ticks * TICK


def adverse_ticks(side: str, reference, actual) -> int | None:
    """reference에서 actual까지 포지션에 불리한 방향의 틱 수(양수=불리)."""
    reference, actual = dec(reference), dec(actual)
    if reference is None or actual is None:
        return None
    diff = (reference - actual) if side == "LONG" else (actual - reference)
    return ticks(diff)


def slippage_breakdown(side, stop_price, trigger_price, exit_price, reason) -> dict:
    """1) 기준가 → 발동 호가, 2) 발동 호가 → 체결가. 각각 틱·USD."""
    level = stop_price if reason == "STOP_LOSS" else None
    first = adverse_ticks(side, level, trigger_price) if level is not None else None
    second = adverse_ticks(side, trigger_price, exit_price)
    return {
        "level_to_trigger_ticks": first,
        "level_to_trigger_usd": float(first * TICK_VALUE_USD) if first is not None else None,
        "trigger_to_fill_ticks": second,
        "trigger_to_fill_usd": float(second * TICK_VALUE_USD) if second is not None else None,
    }


def window_for(decision_kst_hhmm: str) -> dict | None:
    for item in SESSION_WINDOWS:
        if item["from"] <= decision_kst_hhmm <= item["to"]:
            return item
    return None


def ledger_metrics(trades: list[dict], fee_per_trade: Decimal = LIVE_FEE_ESTIMATE_USD) -> dict:
    """체결 원장 기준(수수료 전). 추정 비용은 별도 필드로만 제공한다."""
    closed = [t for t in trades if dec(t.get("gross_pnl_usd")) is not None]
    gross = [dec(t["gross_pnl_usd"]) for t in closed]
    wins = [g for g in gross if g > 0]
    losses = [g for g in gross if g < 0]
    peak = cum = Decimal(0)
    max_dd = Decimal(0)
    curve = []
    for trade, value in zip(closed, gross):
        cum += value
        peak = max(peak, cum)
        max_dd = max(max_dd, peak - cum)
        curve.append({"time": trade.get("exit_filled_at"), "cum_gross": float(cum), "drawdown": float(peak - cum)})
    reasons = {}
    for trade, value in zip(closed, gross):
        item = reasons.setdefault(trade.get("reason") or "UNKNOWN", {"count": 0, "gross_pnl_usd": 0.0})
        item["count"] += 1
        item["gross_pnl_usd"] += float(value)
    holds = []
    for trade in closed:
        a, b = parse_time(trade.get("entry_filled_at")), parse_time(trade.get("exit_filled_at"))
        if a and b:
            holds.append((b - a).total_seconds())
    estimated_cost = fee_per_trade * len(closed)
    total = sum(gross, Decimal(0))
    return {
        "trade_count": len(closed), "open_or_unknown": len(trades) - len(closed),
        "wins": len(wins), "losses": len(losses), "flat": len(gross) - len(wins) - len(losses),
        "win_rate_pct": round(100 * len(wins) / len(gross), 2) if gross else None,
        "gross_profit_usd": float(sum(wins, Decimal(0))), "gross_loss_usd": float(sum(losses, Decimal(0))),
        "gross_pnl_usd": float(total),
        "avg_win_usd": float(sum(wins, Decimal(0)) / len(wins)) if wins else None,
        "avg_loss_usd": float(sum(losses, Decimal(0)) / len(losses)) if losses else None,
        "avg_pnl_usd": float(total / len(gross)) if gross else None,
        "max_drawdown_usd": float(max_dd), "curve": curve,
        "exit_reasons": reasons,
        "stop_loss_count": reasons.get("STOP_LOSS", {}).get("count", 0),
        "take_profit_count": reasons.get("TAKE_PROFIT", {}).get("count", 0),
        "time_exit_count": sum(v["count"] for k, v in reasons.items() if k not in ("STOP_LOSS", "TAKE_PROFIT")),
        "avg_holding_seconds": sum(holds) / len(holds) if holds else None,
        "fee": {"basis": "ESTIMATE", "per_trade_round_trip_usd": float(fee_per_trade),
                "estimated_total_usd": float(estimated_cost),
                "note": "원장 net_pnl_usd가 비어 있어 실제 부과 수수료 미확인. 엔진 ROUND_TRIP_FEE_USD=$4 추정치"},
        "estimated_net_pnl_usd": float(total - estimated_cost),
        "actual_fee_recorded": any(dec(t.get("net_pnl_usd")) is not None for t in closed),
    }


class Backtest:
    """results/backtest_through_*/summary.json + trades.csv."""

    LABELS = {"baseline": "기본 30분 청산", "atr": "ATR 손익절", "limited": "ATR + 손실 한도"}

    def __init__(self, folder: Path):
        self.folder = Path(folder)
        self.summary = json.loads((self.folder / "summary.json").read_text(encoding="utf-8"))
        text = (self.folder / "trades.csv").read_text(encoding="utf-8-sig")
        self.trades = list(csv.DictReader(io.StringIO(text)))
        self._curves = {}

    def table(self, sample: str) -> list[dict]:
        rows = []
        for key, label in self.LABELS.items():
            variant = self.summary[sample]["variants"].get(key)
            if not variant:
                continue
            m = variant["metrics"]
            rows.append({"strategy": key, "label": label, **{k: m.get(k) for k in (
                "trade_count", "net_pnl_usd", "gross_pnl_usd", "total_cost_usd", "max_drawdown_usd",
                "worst_day_usd", "worst_day", "best_day_usd", "win_rate_pct", "trading_days",
                "ambiguous_bar_count")}, "exit_reasons": m.get("exit_reasons"),
                "blocked": variant.get("blocked"),
                "sessions": {name: {k: s.get(k) for k in ("trade_count", "net_pnl_usd", "max_drawdown_usd",
                                                          "win_rate_pct", "worst_day_usd")}
                             for name, s in (variant.get("sessions") or {}).items()}})
        return rows

    def same_entry(self, sample: str) -> list[dict]:
        rows = []
        base = self.summary[sample]["variants"]["baseline"]["metrics"]
        rows.append({"strategy": "baseline", "label": self.LABELS["baseline"], **{k: base.get(k) for k in (
            "trade_count", "net_pnl_usd", "max_drawdown_usd", "worst_day_usd", "win_rate_pct")},
            "exit_reasons": base.get("exit_reasons")})
        for key, value in (self.summary[sample].get("same_entries_as_baseline") or {}).items():
            m = value["metrics"]
            rows.append({"strategy": key, "label": self.LABELS.get(key, key) + " (동일 진입)", **{k: m.get(k) for k in (
                "trade_count", "net_pnl_usd", "max_drawdown_usd", "worst_day_usd", "win_rate_pct")},
                "exit_reasons": m.get("exit_reasons")})
        return rows

    def curves(self, sample: str) -> dict:
        if sample in self._curves:
            return self._curves[sample]
        out = {}
        for key in self.LABELS:
            rows = sorted((t for t in self.trades if t["sample"] == sample and t["strategy"] == key),
                          key=lambda t: t["exit_at"])
            cum = peak = 0.0
            points = []
            for row in rows:
                cum += float(row["net_pnl_usd"])
                peak = max(peak, cum)
                points.append([row["exit_at"], round(cum, 2), round(peak - cum, 2)])
            if len(points) > 900:  # 화면용 축약: 마지막 점과 최대낙폭 점은 보존
                step = len(points) / 900
                keep = {int(i * step) for i in range(900)} | {len(points) - 1}
                worst = max(range(len(points)), key=lambda i: points[i][2])
                keep.add(worst)
                points = [points[i] for i in sorted(keep)]
            out[key] = points
        self._curves[sample] = out
        return out

    def reason_perf(self, sample: str) -> dict:
        out = {}
        for row in self.trades:
            if row["sample"] != sample:
                continue
            item = out.setdefault(row["strategy"], {}).setdefault(row["reason"], {"count": 0, "net_pnl_usd": 0.0,
                                                                                    "gross_pnl_usd": 0.0})
            item["count"] += 1
            item["net_pnl_usd"] += float(row["net_pnl_usd"])
            item["gross_pnl_usd"] += float(row["gross_pnl_usd"])
        return out

    def stop_gap(self, sample: str) -> dict:
        """백테스트 체결 가정: 손절 체결가 - 계획 손실(5분봉 근사)."""
        out = {}
        for row in self.trades:
            if row["sample"] != sample or row["reason"] != "STOP_LOSS" or not row.get("planned_loss_usd"):
                continue
            item = out.setdefault(row["strategy"], {"count": 0, "gap_true": 0})
            item["count"] += 1
            item["gap_true"] += row.get("stop_gap") == "True"
        return out

    def payload(self) -> dict:
        return {
            "assumptions": self.summary.get("assumptions"), "data": {
                k: self.summary["data"].get(k) for k in ("original_weekdays", "original_through_kst", "through_kst")},
            "policy_full": self.summary["full"].get("policy"),
            "policy_holdout": self.summary["holdout"].get("policy"),
            "recalibrated": self.summary["full"].get("recalibrated_policy"),
            "samples": {s: {"table": self.table(s), "same_entry": self.same_entry(s), "curves": self.curves(s),
                            "reason_perf": self.reason_perf(s), "stop_gap": self.stop_gap(s)}
                        for s in ("full", "holdout")},
            "source": {"summary": (self.folder / "summary.json").as_posix(),
                       "trades": (self.folder / "trades.csv").as_posix(), "trade_rows": len(self.trades)},
        }


def load_calibration(path: Path) -> dict:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    return {"source": Path(path).as_posix(), "method": data.get("method"),
            "requested_through_kst": data.get("requested_through_kst"),
            "windows": data.get("including_available_recent_complete_days"),
            "original_only": data.get("massive_original_only"),
            "recent_coverage": data.get("recent_coverage_kst"),
            "distribution_available": False,
            "distribution_note": "calibration JSON에는 분위수 결과만 있고 MAE/MFE 표본 분포가 없다. 분포를 그리지 않는다."}
