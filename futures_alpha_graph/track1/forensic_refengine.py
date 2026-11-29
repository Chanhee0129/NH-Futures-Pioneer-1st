"""Track 1 forensic audit (configs/track1_forensic.json) — independent reference engine and known-answer tests.

  python -m futures_alpha_graph.track1.forensic_refengine

The reference engine does NOT import kr_eval or backtest.*; it builds every trade from the panel and raw contract rows:
signal date -> availability (D+1 13:00 KST) -> entry at the D+1 close in the contract that is MAIN on D+1 -> exit at
the D+2 close of THE SAME contract -> integer contracts -> gross PnL, commission, half spread, slippage, net PnL.
It is then compared with the frozen engine (kr_eval.evaluate_factor) on the same 5 products and dates.
Outputs: reports/track1_forensic/REFERENCE_ENGINE_RECONCILIATION.csv, artifacts/track1_dataset/forensic/refengine.json
"""
from __future__ import annotations

import json

import numpy as np
import pandas as pd

from futures_alpha_graph.settings import ARTIFACTS, PKG, now_kst_iso, read_json, write_json

KR = ARTIFACTS / "track1_dataset" / "kr"
FO = ARTIFACTS / "track1_dataset" / "forensic"
REPF = PKG / "reports" / "track1_forensic"
CFG = read_json(PKG / "configs" / "track1_forensic.json")["reference_engine"]
CAP = 1_000_000_000
COMM = 0.000025


def hand_trade(side: int, n: int, entry: float, exit_: float, mult: float, tick: float) -> dict:
    """Plain arithmetic, written separately from the vectorised paths."""
    notional_in, notional_out = n * entry * mult, n * exit_ * mult
    gross = side * n * (exit_ - entry) * mult
    commission = COMM * (notional_in + notional_out)
    spread = 2 * 0.5 * tick * mult * n
    slippage = 2 * 0.5 * tick * mult * n
    return {"gross_pnl": gross, "commission": commission, "spread_cost": spread, "slippage": slippage,
            "net_pnl": gross - commission - spread - slippage}


def reference_trades() -> tuple[pd.DataFrame, pd.DataFrame]:
    panel = pd.read_parquet(KR / "kr_panel.parquet")
    rows = pd.read_parquet(KR / "kr_futures_all_rows.parquet", columns=["date", "session", "srtnCd", "clpr"])
    rows = rows[(rows.session == "DAY") & (rows.clpr > 0)].drop_duplicates(["srtnCd", "date"]).set_index(["srtnCd", "date"]).clpr
    ticks = pd.read_parquet(KR / "kr_ticks.parquet").set_index(["product", "ym"]).tick
    m = panel[(panel.contract_role == "MAIN") & panel["product"].isin(CFG["products"])].copy()
    m = m.sort_values(["product", "date"])
    m["mom5"] = m.groupby("product")["return"].transform(lambda s: s.fillna(0).rolling(5, min_periods=5).sum())
    dates = np.sort(m.date.unique())
    lo, hi = pd.Timestamp(CFG["window"][0]), pd.Timestamp(CFG["window"][1])
    sig_dates = [d for d in dates if lo <= d <= hi]
    trades = []
    for d in sig_dates:
        i = list(dates).index(d)
        if i + 2 >= len(dates):
            break
        e, x = dates[i + 1], dates[i + 2]
        s = m[m.date == d].set_index("product").mom5.dropna()
        if len(s) < 2:
            continue
        legs = [(1, s.idxmax()), (-1, s.idxmin())]                 # k = max(1, floor(0.1 n)) = 1 for n = 5
        for side, prod in legs:
            row_e = m[(m.date == e) & (m["product"] == prod)]
            if row_e.empty:
                continue
            c = row_e.contract_id.iloc[0]
            entry = float(row_e.close.iloc[0])
            exit_ = float(rows.get((c, x), np.nan))
            mult = float(row_e.contract_multiplier_est.iloc[0])
            tick = float(ticks.get((prod, pd.Timestamp(e).to_period("M").strftime("%Y-%m")), np.nan))
            n = int(round(CAP / (entry * mult)))
            h = hand_trade(side, n, entry, exit_, mult, tick)
            main_on_exit = m[(m.date == x) & (m["product"] == prod)].contract_id
            trades.append({"signal_date": str(pd.Timestamp(d).date()), "available_at": f"{pd.Timestamp(e).date()} 13:00 KST",
                           "entry_date": str(pd.Timestamp(e).date()), "exit_date": str(pd.Timestamp(x).date()), "product": prod,
                           "side": "LONG" if side > 0 else "SHORT", "contract": c, "entry_price": entry, "exit_price": exit_,
                           "multiplier": mult, "tick": tick, "contracts": n, **h,
                           "main_contract_on_exit": main_on_exit.iloc[0] if len(main_on_exit) else None,
                           "simple_return_same_contract": exit_ / entry - 1})
    return pd.DataFrame(trades), m


def engine_compare(tr: pd.DataFrame, m: pd.DataFrame) -> pd.DataFrame:
    """Same 5 MAIN series through the frozen engine with continuous weights (MIN_N lowered to 1 for 5 series)."""
    from futures_alpha_graph.track1 import kr_eval
    m = m.copy()
    idx = pd.DatetimeIndex(np.sort(m.date.unique())).tz_localize("UTC")
    piv = lambda col: m.pivot_table(index="date", columns="product", values=col).reindex(idx.tz_localize(None)).set_index(idx)
    R = piv("return")
    sc = piv("mom5")
    zero = R * 0
    data = ({}, idx, R, R, zero.fillna(0), piv("close") * piv("contract_multiplier_est"),
            {"KR_PAPER": R.notna() | True, "KR_MAIN": R.notna() | True, "KR_NON_STOCK": R.isna() & False})
    old = kr_eval.MIN_N
    kr_eval.MIN_N = 1
    try:
        W = pd.DataFrame(kr_eval.weights(sc.to_numpy(float), False), index=idx, columns=sc.columns)
    finally:
        kr_eval.MIN_N = old
    gross = (W * np.expm1(R.shift(-2).fillna(0))).sum(axis=1)
    turn = W.diff().abs().sum(axis=1)
    out = []
    for d, g in tr.groupby("signal_date"):
        t = pd.Timestamp(d).tz_localize("UTC")
        ref_gross = g.gross_pnl.sum() / CAP
        ref_ret_cont = sum((1 if s == "LONG" else -1) * r for s, r in zip(g.side, g.simple_return_same_contract))
        out.append({"signal_date": d, "engine_gross_return": float(gross.get(t, np.nan)), "reference_gross_return_integer": ref_gross,
                    "reference_gross_return_continuous": ref_ret_cont, "diff_continuous_minus_engine": ref_ret_cont - float(gross.get(t, np.nan)),
                    "engine_turnover": float(turn.get(t, np.nan)), "reference_round_trip_turnover": 4.0,
                    "roll_between_entry_and_exit": bool(any(a != b for a, b in zip(g.contract, g.main_contract_on_exit) if b is not None))})
    return pd.DataFrame(out)


def known_answer_tests() -> dict:
    from futures_alpha_graph.track1 import kr_eval
    rng = np.random.default_rng(42)
    idx = pd.date_range("2021-01-04", periods=750, freq="B", tz="UTC")
    cols = [f"K{i:03d}" for i in range(40)]

    def data(R):
        zero = R * 0
        M = pd.DataFrame(True, index=idx, columns=cols)
        return ({}, idx, R, R, zero, zero + 1e6, {"KR_PAPER": M, "KR_MAIN": M, "KR_NON_STOCK": M & False})

    per = {"full": idx}
    res = {}
    R = pd.DataFrame(rng.normal(0, 0.02, (750, 40)), index=idx, columns=cols)
    r = kr_eval.evaluate_factor(R.shift(-2), data(R), per)["KR_PAPER"]
    res["predictive_D2"] = {"primary_C0_sharpe": r["ls_primary_C0_full_sharpe"], "expected": "strongly positive"}
    sh = []
    for s in range(200):
        f = pd.DataFrame(np.random.default_rng(1000 + s).normal(size=(750, 40)), index=idx, columns=cols)
        sh.append(kr_eval.evaluate_factor(f, data(R), per)["KR_PAPER"]["ls_primary_C0_full_sharpe"])
    sh = np.array(sh)
    res["random_iid"] = {"n": 200, "mean_sharpe": float(sh.mean()), "std_sharpe": float(sh.std()), "share_t_gt_2": float((np.abs(sh) * np.sqrt(3) > 2).mean()),
                         "expected": "mean ~0, std ~ 1/sqrt(years) = 0.58"}
    # AR(1) reversal returns
    e = rng.normal(0, 0.02, (750, 40))
    x = np.zeros_like(e)
    for t in range(1, 750):
        x[t] = -0.3 * x[t - 1] + e[t]
    Ra = pd.DataFrame(x, index=idx, columns=cols)
    ra = kr_eval.evaluate_factor(-Ra, data(Ra), per)["KR_PAPER"]
    res["reversal_ar1_phi_-0.3"] = {"lag0_C0_sharpe": ra["ls_lag0_reference_C0_full_sharpe"], "primary_D2_C0_sharpe": ra["ls_primary_C0_full_sharpe"],
                                    "expected": "lag0 strongly positive (corr -phi); D+2 negative (corr of -R_t with R_t+2 = -phi^2 = -0.09)"}
    # roll gap: same-contract returns are zero, raw levels jump at rolls; factor = raw 5-day level change
    lvl = pd.DataFrame(100.0, index=idx, columns=cols)
    for k, c in enumerate(cols):
        for t in range(20 + k % 20, 750, 63):
            lvl.iloc[t:, k] *= 1.05                              # +5% gap at each roll in the raw continuous level
    Rz = lvl * 0.0                                               # true same-contract returns are zero
    f = lvl / lvl.shift(5) - 1
    rz = kr_eval.evaluate_factor(f, data(Rz), per)["KR_PAPER"]
    res["roll_gap"] = {"primary_C0_ann_return": rz["ls_primary_C0_full_ann_return"], "expected": "0 (gaps are not booked as returns)"}
    return res


def random_on_real(n: int = 200) -> dict:
    from futures_alpha_graph.track1 import kr_eval
    data = kr_eval.load()
    idx = data[1]
    per = {"full": idx}
    cols = data[2].columns
    sh_c0, sh_lag0 = [], []
    for s in range(n):
        f = pd.DataFrame(np.random.default_rng(5000 + s).normal(size=(len(idx), len(cols))), index=idx, columns=cols)
        r = kr_eval.evaluate_factor(f, data, per)["KR_PAPER"]
        sh_c0.append(r["ls_primary_C0_full_sharpe"])
        sh_lag0.append(r["ls_lag0_reference_C0_full_sharpe"])
    a, b = np.array(sh_c0), np.array(sh_lag0)
    yrs = len(idx) / 252
    return {"n": n, "primary_C0": {"mean": float(a.mean()), "std": float(a.std()), "p05": float(np.quantile(a, .05)), "p95": float(np.quantile(a, .95))},
            "lag0_C0": {"mean": float(b.mean()), "std": float(b.std())}, "theoretical_std_if_no_edge": float(1 / np.sqrt(yrs)),
            "mean_t_stat": float(a.mean() / (a.std() / np.sqrt(n)))}


def main():
    REPF.mkdir(parents=True, exist_ok=True)
    FO.mkdir(parents=True, exist_ok=True)
    tr, m = reference_trades()
    cmp_ = engine_compare(tr, m)
    out = tr.merge(cmp_, on="signal_date", how="left")
    out.to_csv(REPF / "REFERENCE_ENGINE_RECONCILIATION.csv", index=False, encoding="utf-8")
    ka = known_answer_tests()
    rr = random_on_real(200)
    summ = {"generated_at": now_kst_iso(), "config": CFG, "trades": int(len(tr)), "signal_days": int(cmp_.shape[0]),
            "max_abs_diff_continuous_vs_engine": float(cmp_.diff_continuous_minus_engine.abs().max()),
            "days_with_roll_between_entry_and_exit": int(cmp_.roll_between_entry_and_exit.sum()),
            "mean_abs_integer_vs_continuous": float((cmp_.reference_gross_return_integer - cmp_.reference_gross_return_continuous).abs().mean()),
            "reference_cost_round_trip_mean_krw": float((tr.commission + tr.spread_cost + tr.slippage).mean()),
            "engine_turnover_mean": float(cmp_.engine_turnover.mean()),
            "known_answer_tests": ka, "random_factors_real_krx": rr, "llm_calls": 0, "nh_calls": 0}
    write_json(FO / "refengine.json", summ)
    print(json.dumps({k: v for k, v in summ.items() if k != "config"}, ensure_ascii=False, indent=1, default=str))


if __name__ == "__main__":
    main()
