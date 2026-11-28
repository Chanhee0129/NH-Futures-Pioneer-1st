"""Phase 2 — transaction-cost decomposition and contract-spec verification (no parameter changes).

For every factor with stored trades: trade frequency, contracts per trade, hedge ratio, commission / spread /
slippage per trade, gross vs net, and churn (an exit immediately followed by a re-entry on the same side, i.e. a
round trip that a position-carrying rule would have avoided). Also re-derives each leg's PnL from the contract
spec to check multiplier / tick value / FX, and records what the commission assumption is based on.

  python -m futures_alpha_graph.research.cost_audit --run runs/v1_20261129_0250
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd

from futures_alpha_graph.settings import ARTIFACTS, PKG, now_kst_iso, read_json, write_json

# Exchange contract standards used as an independent reference (developer's reference values, not fetched in this
# run); NH-reported values are compared against them.
REFERENCE_SPECS = {
    "CL": ("NYMEX WTI 1,000 bbl", 0.01, 10.0, "USD"), "HO": ("NYMEX ULSD 42,000 gal", 0.0001, 4.2, "USD"),
    "RB": ("NYMEX RBOB 42,000 gal", 0.0001, 4.2, "USD"), "NG": ("NYMEX NG 10,000 MMBtu", 0.001, 10.0, "USD"),
    "MGC": ("COMEX Micro Gold 10 oz", 0.1, 1.0, "USD"), "GC": ("COMEX Gold 100 oz", 0.1, 10.0, "USD"),
    "SI": ("COMEX Silver 5,000 oz", 0.005, 25.0, "USD"), "HG": ("COMEX Copper 25,000 lb", 0.0005, 12.5, "USD"),
    "MES": ("CME Micro E-mini S&P $5 x index", 0.25, 1.25, "USD"), "MNQ": ("CME Micro Nasdaq $2 x index", 0.25, 0.5, "USD"),
    "ZN": ("CBOT 10Y Note $100k", 1 / 64, 15.625, "USD"), "ZF": ("CBOT 5Y Note $100k", 1 / 128, 7.8125, "USD"),
    "ZT": ("CBOT 2Y Note $200k", 1 / 256, 7.8125, "USD"), "ZB": ("CBOT Bond $100k", 1 / 32, 31.25, "USD"),
    "FGBL": ("Eurex Bund EUR 100k", 0.01, 10.0, "EUR"), "FOAT": ("Eurex OAT EUR 100k", 0.01, 10.0, "EUR"),
    "FGBM": ("Eurex Bobl EUR 100k", 0.01, 10.0, "EUR"), "FGBS": ("Eurex Schatz EUR 100k", 0.005, 5.0, "EUR"),
    "6E": ("CME EUR 125,000", 0.00005, 6.25, "USD"), "6J": ("CME JPY 12.5m (quote per 100 JPY on NH)", 0.0000005, 6.25, "USD"),
    "ZC": ("CBOT Corn 5,000 bu (NH quote in cents)", 0.0025, 12.5, "USD"), "ZS": ("CBOT Soybeans 5,000 bu (cents)", 0.0025, 12.5, "USD"),
}
COMMISSION_EVIDENCE = {
    "assumption": "base 2.5 USD per contract per side, stressed 3.75 (configs/research*.json)",
    "observed": "NH DEMO fills in this repository (week03 README, MCLZ26 micro WTI, Nov 2026): 4 USD round trip per "
                "contract = 2 USD per side",
    "verdict": "assumption is above the one observed micro-contract fee; NO NH fee evidence exists for full-size "
               "contracts (CL, FOAT, FGBL, ZN, SI ...), where exchange + clearing fees are usually higher, so costs for "
               "full-size legs may be UNDER-stated",
}


def decompose(trades: pd.DataFrame, products: dict, cfg_costs: dict) -> dict:
    if trades.empty:
        return {"n_trades": 0}
    rows = []
    for t in trades.itertuples():
        comm = spread_slip = sides = 0.0
        qtys = []
        for leg in t.legs:
            base = leg["code"][:-3] if leg["code"].endswith("_M2") else leg["code"]
            p = products[base]
            q = leg["qty"]
            qtys.append(q)
            sides += 2 * q
            comm += 2 * q * cfg_costs["commission_usd_per_contract_side"]
            fx = leg.get("usd_rate") or 1.0
            spread_slip += 2 * q * (cfg_costs["half_spread_ticks"] + cfg_costs["slippage_ticks_per_side"]) \
                * p["tick_value_quote"] * fx
            # spec re-derivation of the leg PnL
            mult = p["tick_value_quote"] / p["tick_size_quote"]
            g = (leg["exit"] - leg["entry"]) * mult * q * leg["side"] * fx
            if not np.isclose(g, leg["gross"], rtol=1e-6, atol=1e-6):
                rows.append({"spec_mismatch": True})
        rows.append({"period": t.period, "gross": t.gross, "cost": t.cost, "net": t.net, "comm": comm,
                     "spread_slip": spread_slip, "contract_sides": sides, "qty": tuple(qtys), "side": t.side,
                     "entry": pd.Timestamp(t.entry_time), "exit": pd.Timestamp(t.exit_time), "hold": t.hold_min})
    spec_mismatch = sum(1 for r in rows if r.get("spec_mismatch"))
    d = pd.DataFrame([r for r in rows if "spec_mismatch" not in r])
    d = d.sort_values("entry")
    # churn: next trade enters at the bar this one exits (or one bar later) on the same side
    nxt_entry, nxt_side = d["entry"].shift(-1), d["side"].shift(-1)
    churn = ((nxt_entry - d["exit"]).dt.total_seconds().between(0, 300)) & (nxt_side == d["side"])
    days = d["entry"].dt.tz_convert("Asia/Seoul").dt.date.nunique()
    out = {"n_trades": int(len(d)), "trading_days": int(days), "trades_per_day": float(len(d) / max(days, 1)),
           "avg_contract_sides_per_trade": float(d["contract_sides"].mean()),
           "qty_patterns": {str(k): int(v) for k, v in d["qty"].value_counts().head(5).items()},
           "commission_per_trade": float(d["comm"].mean()), "spread_slippage_per_trade": float(d["spread_slip"].mean()),
           "cost_per_trade": float(d["cost"].mean()), "gross_per_trade": float(d["gross"].mean()),
           "net_per_trade": float(d["net"].mean()), "gross_total": float(d["gross"].sum()),
           "cost_total": float(d["cost"].sum()), "net_total": float(d["net"].sum()),
           "cost_to_abs_gross": float(d["cost"].sum() / max(abs(d["gross"].sum()), 1e-9)),
           "churn_share": float(churn.mean()), "churn_cost": float(d.loc[churn, "cost"].sum()),
           "avg_hold_min": float(d["hold"].mean()),
           # engine converts tick costs at the ENTRY FX rate, the stored leg rate is the EXIT rate -> tiny differences
           "cost_recomputed_matches": bool(np.allclose(d["comm"] + d["spread_slip"], d["cost"], rtol=5e-3)),
           "spec_pnl_mismatches": spec_mismatch,
           "by_period": {p: {"n": int(len(g)), "gross": float(g["gross"].sum()), "net": float(g["net"].sum())}
                         for p, g in d.groupby("period")}}
    return out


def spec_table(products: dict) -> list[dict]:
    rows = []
    for code, (desc, tick, tv, cur) in REFERENCE_SPECS.items():
        p = products.get(code)
        if not p:
            continue
        adj = p.get("price_adj") or 1.0
        nh_tick_true = (p["tick_size_quote"] or 0) * adj
        rows.append({"code": code, "reference": desc, "ref_tick": tick, "ref_tick_value": tv, "ref_currency": cur,
                     "nh_tick_quote": p["tick_size_quote"], "nh_price_adj": adj, "nh_tick_true": nh_tick_true,
                     "nh_tick_value": p["tick_value_quote"], "nh_currency": p.get("currency"),
                     "tick_ok": bool(np.isclose(nh_tick_true, tick, rtol=1e-6)),
                     "tick_value_ok": bool(np.isclose(p["tick_value_quote"], tv, rtol=1e-6)),
                     "currency_ok": (p.get("currency") or "USD") == cur})
    return rows


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--run", default="runs/v1_20261129_0250")
    ap.add_argument("--tag", default="v1")
    a = ap.parse_args(argv)
    root = PKG / a.run / "artifacts" if (PKG / a.run / "artifacts").exists() else ARTIFACTS
    products = {p["code"]: p for p in read_json(ARTIFACTS / "universe" / "products.json") if p["market"] == "overseas"}
    cfg = read_json(PKG / a.run / "research.json") or read_json(PKG / "configs" / "research.json")
    reg = {f["factor_id"]: f for f in read_json(root / "factors" / "registry.json", [])}
    out = {"generated_at": now_kst_iso(), "run": a.run, "commission_evidence": COMMISSION_EVIDENCE,
           "spec_check": spec_table(products), "factors": {}}
    for p in sorted((root / "backtest" / "trades").glob("*.json")):
        fid = p.stem
        tr = pd.DataFrame(json.loads(p.read_text(encoding="utf-8")))
        if tr.empty:
            continue
        rec = decompose(tr, products, cfg["costs"]["base"])
        rec["group"] = (reg.get(fid) or {}).get("group")
        rec["state"] = (reg.get(fid) or {}).get("state")
        rec["target_type"] = ((reg.get(fid) or {}).get("target") or {}).get("type")
        out["factors"][fid] = rec
    agg = {}
    for fid, r in out["factors"].items():
        k = f"{r['group']}|{r['target_type']}"
        a_ = agg.setdefault(k, {"factors": 0, "trades": 0, "gross": 0.0, "cost": 0.0, "net": 0.0, "churn_cost": 0.0})
        a_["factors"] += 1
        a_["trades"] += r["n_trades"]
        for kk in ("gross", "cost", "net", "churn_cost"):
            a_[kk] += r[kk + "_total"] if kk + "_total" in r else r.get(kk, 0.0)
    out["by_group_and_book"] = agg
    write_json(ARTIFACTS / "audit" / f"cost_audit_{a.tag}.json", out)
    print(json.dumps(agg, indent=1))
    print(json.dumps({k: v for k, v in out["factors"].get("PROPOSED-F03", {}).items() if k != "by_period"}, indent=1))
    print([r for r in out["spec_check"] if not (r["tick_ok"] and r["tick_value_ok"] and r["currency_ok"])])


if __name__ == "__main__":
    main()
