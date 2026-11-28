"""Track C — daily factor ranks -> one low-turnover intraday trade per day (15:00-18:00 KST), universe-v2 TRACK_C.

  python -m futures_alpha_graph.research.track_c

Pre-registered: configs/overnight_tracks.json (track_c) + configs/overnight_universe_v2.json. No LLM / NH calls.
Timing: daily scores come from NH chart-daily (stitched listed contracts). A CME/ICE trade date D runs from about
07:00/08:00 KST on D to 06:00/07:00 KST on D+1, so at 15:00 KST on day X the last COMPLETED session is trade date
X-1 -> a trade on KST date X uses only daily bars dated < X (session X is still open).
Entry: open of the 15:00 KST 5-minute bar; exit: close of the last window bar before 18:00 KST; same contract.
"""
from __future__ import annotations

import time
from datetime import time as dtime

import numpy as np
import pandas as pd

from futures_alpha_graph.backtest import portfolio as pf
from futures_alpha_graph.backtest.dsr import deflated
from futures_alpha_graph.data import daily_panel, panel
from futures_alpha_graph.data import daily_universe as du
from futures_alpha_graph.data.integrity import liquidity_ticks
from futures_alpha_graph.data.universe_v2 import PIT_RULES, pit_daily_mask, pit_intraday_mask
from futures_alpha_graph.factors import dsl, paper_factors
from futures_alpha_graph.settings import ARTIFACTS, CONFIGS, KST, now_kst_iso, read_json, write_json

CFG = read_json(CONFIGS / "overnight_tracks.json")
COSTS = CFG["common"]["costs"]
OUT = ARTIFACTS / "track_c"
DEV = (pd.Timestamp("2026-07-01"), pd.Timestamp("2026-10-21"))
RETRO = (pd.Timestamp("2026-10-23"), pd.Timestamp("2026-11-27"))


def daily_frames(codes, products):
    e6, j6 = daily_panel.continuous_daily("6E"), daily_panel.continuous_daily("6J")
    fx_eur = e6.set_index("date")["close"] if not e6.empty else pd.Series(dtype=float)
    fx_jpy = j6.set_index("date")["close"] * 0.01 if not j6.empty else pd.Series(dtype=float)
    return {c: du.frame_ov(c, products[c], fx_eur, fx_jpy) for c in codes}


def intraday_day_table(codes, products):
    """Per KST weekday and product: entry/exit prices, contract, bar volumes, window stats, pre-window move."""
    rows = []
    for c in codes:
        f = panel.cached_continuous(c)
        if f.empty:
            continue
        k = f["start_utc"].dt.tz_convert(KST)
        f = f.assign(kd=k.dt.normalize().dt.tz_localize(None), tm=k.dt.time)
        for d, g in f.groupby("kd"):
            w = g[(g["tm"] >= dtime(15, 0)) & (g["tm"] < dtime(18, 0))]
            e = g[g["tm"] == dtime(15, 0)]
            sess = g[g["tm"] >= dtime(7, 0)]
            pre = g[(g["tm"] >= dtime(7, 0)) & (g["tm"] < dtime(15, 0))]
            rec = {"d": d, "code": c, "win_bars": len(w), "win_med_vol": float(w["volume"].median()) if len(w) else np.nan}
            if len(e) and len(w):
                x = w.iloc[-1]
                e0 = e.iloc[0]
                rec.update({"entry": float(e0["open"]), "entry_ohlc4": float((e0["open"] + e0["high"] + e0["low"] + e0["close"]) / 4),
                            "entry_vol": float(e0["volume"]), "exit": float(x["close"]),
                            "exit_ohlc4": float((x["open"] + x["high"] + x["low"] + x["close"]) / 4), "exit_vol": float(x["volume"]),
                            "same_contract": bool(e0["symbol"] == x["symbol"]), "contract": e0["symbol"],
                            "hold_min": (x["start_utc"] - e0["start_utc"]).total_seconds() / 60 + 5})
            if len(pre) and len(sess):
                rec["pre_move"] = float(pre.iloc[-1]["close"] / sess.iloc[0]["open"] - 1)
            rows.append(rec)
    t = pd.DataFrame(rows)
    t = t[t["d"].dt.weekday < 5]
    return t


def scores(dframes, idx, products):
    """Daily score panels indexed by daily bar date (score at date s is known after session s completes)."""
    ev = dsl.Evaluator(dframes, idx)
    out = {"C0": pd.DataFrame({c: ev.eval(dsl.parse(f'cumret("{c}", 20)')) for c in dframes})}
    # C1: B2 schema-only composite with static polarity from Track A (OV book) training
    ta = read_json(ARTIFACTS / "track_a" / "OV" / "multi.json", {})
    pol = (ta.get("B2") or {}).get("static_polarity", {})
    b2 = {f["factor_id"]: f for f in read_json(ARTIFACTS / "paper" / "llm_factors_B2_daily.json")["factors"]}
    zs = {}
    for fid, sgn in pol.items():
        if not sgn or fid not in b2:
            continue
        try:
            sc = pd.DataFrame({c: ev.eval(dsl.parse(paper_factors.instantiate(b2[fid]["expr"], c))) for c in dframes})
        except dsl.DSLError:
            continue
        zs[fid] = pf.cs_zscore(sc) * sgn
    if zs:
        tot = sum(z.fillna(0) for z in zs.values())
        cnt = sum(z.notna().astype(float) for z in zs.values())
        out["C1"] = tot / cnt.replace(0, np.nan)
    # C2: Economic Graph neighbour momentum (deterministic feature on cached LLM relations)
    rels = read_json(ARTIFACTS / "graph" / "relations_all.json", {}).get("llm", [])
    neigh = {}
    for r in rels:
        a, b = r["source_product"].split(":")[0].replace("_M2", ""), r["target_product"].split(":")[0].replace("_M2", "")
        if a == b:
            continue
        neigh.setdefault(b, set()).add(a)
        if r.get("directionality") != "SOURCE_TO_TARGET":
            neigh.setdefault(a, set()).add(b)
    m5 = {}
    for c in set().union(*neigh.values()) | set(neigh):
        if c in dframes:
            m5[c] = dframes[c].set_index("start_utc")["ret"].reindex(idx).fillna(0).rolling(5, min_periods=3).sum()
        else:
            p = products.get(c)
            if p is not None:
                fr = du.frame_ov(c, p, pd.Series(dtype=float), pd.Series(dtype=float))
                if not fr.empty:
                    m5[c] = fr.set_index("start_utc")["ret"].reindex(idx).fillna(0).rolling(5, min_periods=3).sum()
    c2 = {}
    for c in dframes:
        ns = [m5[n] for n in neigh.get(c, []) if n in m5]
        c2[c] = pd.concat(ns, axis=1).mean(axis=1) if ns else pd.Series(np.nan, index=idx)
    out["C2"] = pd.DataFrame(c2)
    out["_meta"] = {"C1_factors": list(zs), "C2_neighbours": {c: sorted(neigh.get(c, [])) for c in dframes}}
    return out


def cost_usd(row, side, products, key):
    """Round-trip cost in USD for one contract of this leg under cost model key."""
    p = products[row["code"]]
    mult = p["multiplier_quote"]
    tick = p["tick_size_quote"]
    fx = row.get("fx", 1.0)
    notional_e, notional_x = row["entry"] * mult * fx, row["exit"] * mult * fx
    if key == "C0":
        return 0.0, row["entry"], row["exit"]
    if key in ("C1a", "C1b"):
        return COSTS[key]["pct_per_side"] * (notional_e + notional_x), row["entry"], row["exit"]
    base = {"C2": (2.5, 0, False), "C3": (2.5, 1.0, False), "C4": (3.75, 2.0, True)}
    if key in base:
        comm, ticks_e, adverse = base[key]
        ticks_x = ticks_e
    else:   # liquidity-tier models
        te, tx = liquidity_ticks(row["entry_vol"]), liquidity_ticks(row["exit_vol"])
        if key == "C3L":
            comm, ticks_e, ticks_x, adverse = 2.5, te, tx, False
        else:   # C4L
            comm, ticks_e, ticks_x, adverse = 3.75, 2 * te, 2 * tx, True
    pe, px = row["entry"], row["exit"]
    if adverse:
        pe = max(row["entry"], row["entry_ohlc4"]) if side > 0 else min(row["entry"], row["entry_ohlc4"])
        px = min(row["exit"], row["exit_ohlc4"]) if side > 0 else max(row["exit"], row["exit_ohlc4"])
    c = 2 * comm + (ticks_e + ticks_x) * tick * mult * fx
    return c, pe, px


COST_KEYS = ["C0", "C1a", "C1b", "C2", "C3", "C3L", "C4", "C4L"]


def score_date_for(daily_idx: pd.DatetimeIndex, trade_day: pd.Timestamp):
    """Latest daily bar date strictly before the KST trade day (session trade_day is still open at 15:00 KST)."""
    prior = daily_idx[daily_idx.tz_localize(None) < pd.Timestamp(trade_day)]
    return prior[-1] if len(prior) else None


def simulate(arm, sc, days, table, pit_d, pit_i, products, filt, daily_idx) -> dict:
    trades = []
    for d in days:
        s_date = score_date_for(daily_idx, d)
        if s_date is None:
            continue
        s = sc.loc[s_date] if s_date in sc.index else pd.Series(dtype=float)
        ok_d = pit_d.loc[s_date] if s_date in pit_d.index else pd.Series(False, index=sc.columns)
        ok_i = pit_i.loc[d] if d in pit_i.index else pd.Series(False, index=sc.columns)
        tday = table[table["d"] == d].set_index("code")
        elig = [c for c in sc.columns if np.isfinite(s.get(c, np.nan)) and bool(ok_d.get(c, False)) and bool(ok_i.get(c, False))]
        if arm == "C3":
            cr = {c: (2.5 + products[c]["tick_value_quote"]) / max(tday.loc[c, "entry"] * products[c]["multiplier_quote"], 1e-9)
                  if c in tday.index and np.isfinite(tday.loc[c].get("entry", np.nan)) else np.nan for c in elig}
            med = np.nanmedian(list(cr.values())) if cr else np.nan
            elig = [c for c in elig if np.isfinite(cr.get(c, np.nan)) and cr[c] <= med]
        n = len(elig)
        if n < 4:
            continue
        k = max(1, int(np.floor(0.1 * n)))
        ranked = s[elig].sort_values()
        legs = [(c, +1) for c in ranked.index[-k:]] + [(c, -1) for c in ranked.index[:k]]
        for c, side in legs:
            if c not in tday.index:
                continue
            r = tday.loc[c]
            if not np.isfinite(r.get("entry", np.nan)) or not r.get("same_contract", False):
                continue
            if filt == "F1F2" and np.isfinite(r.get("pre_move", np.nan)) and np.sign(r["pre_move"]) != side:
                continue
            row = {**r.to_dict(), "code": c}
            p = products[c]
            fx = 1.0
            rec = {"d": str(d.date()), "code": c, "contract": r["contract"], "side": side, "k": k, "n": n,
                   "score": float(s[c]), "score_date": str(s_date.date()), "hold_min": r["hold_min"],
                   "ret": side * (r["exit"] / r["entry"] - 1), "entry_vol": r["entry_vol"], "exit_vol": r["exit_vol"]}
            for key in COST_KEYS:
                c_usd, pe, px = cost_usd({**row, "fx": fx}, side, products, key)
                gross = side * (px - pe) * p["multiplier_quote"] * fx
                notional = r["entry"] * p["multiplier_quote"] * fx
                rec[f"pnl1c_{key}"] = gross - c_usd                     # one contract, USD
                rec[f"ret_{key}"] = (gross - c_usd) / notional          # return on the leg's notional
            trades.append(rec)
    return {"trades": trades}


def daily_portfolio(trades: pd.DataFrame, days, key: str) -> pd.Series:
    """Equal-notional legs, weight +-1/k per leg (gross 2, same as Track A LS); one decision per day."""
    s = pd.Series(0.0, index=pd.DatetimeIndex(days))
    if trades.empty:
        return s
    t = trades.assign(w=1.0 / trades["k"])
    g = (t["w"] * t[f"ret_{key}"]).groupby(pd.to_datetime(t["d"])).sum()
    return s.add(g.reindex(s.index).fillna(0), fill_value=0)


def main():
    t0 = time.time()
    V2 = read_json(ARTIFACTS / "universe" / "universe_v2.json")
    codes = V2["TRACK_C"]
    products = {p["code"]: p for p in read_json(ARTIFACTS / "universe" / "products.json") if p["market"] == "overseas"}
    dfr = {c: f for c, f in daily_frames(codes, products).items() if not f.empty}
    didx = pd.DatetimeIndex(sorted(set().union(*[set(d["start_utc"]) for d in dfr.values()])))
    S = scores(dfr, didx, products)
    pit_d = pit_daily_mask(dfr, didx, PIT_RULES["daily"])
    table = intraday_day_table(codes, products)
    wb = table.pivot_table(index="d", columns="code", values="win_bars").fillna(0)
    wv = table.pivot_table(index="d", columns="code", values="win_med_vol")
    pit_i = pit_intraday_mask(wb, wv, PIT_RULES["intraday"])
    gaps = pd.read_parquet(ARTIFACTS / "integrity" / "window_gap_classes.parquet")
    unverified = set(zip(gaps.loc[gaps["gap_class"].str.endswith("UNVERIFIED"), "d"].astype(str).str[:10],
                         gaps.loc[gaps["gap_class"].str.endswith("UNVERIFIED"), "code"]))
    all_days = sorted(d for d in table["d"].unique())
    dev_days = [d for d in all_days if DEV[0] <= d <= DEV[1]]
    retro_days = [d for d in all_days if RETRO[0] <= d <= RETRO[1]]
    results, ic = {}, {}
    # IC questions on the development period: daily score vs next full session return and vs the 15-18 window return
    full_ret = pd.DataFrame({c: f.set_index("start_utc")["ret"].reindex(didx) for c, f in dfr.items()})
    win_ret = table.assign(wr=table["exit"] / table["entry"] - 1).pivot_table(index="d", columns="code", values="wr")
    for arm in ("C0", "C1", "C2"):
        if arm not in S:
            continue
        sc = S[arm].where(pit_d)
        icf, icw = [], []
        for d in dev_days:
            prior = didx[didx.tz_localize(None) < d]
            if not len(prior):
                continue
            s = sc.loc[prior[-1]]
            nxt = didx[didx.tz_localize(None) >= d]
            if len(nxt):
                j = pd.concat([s, full_ret.loc[nxt[0]]], axis=1).dropna()
                if len(j) >= 5:
                    icf.append(j.iloc[:, 0].rank().corr(j.iloc[:, 1].rank()))
            if d in win_ret.index:
                j = pd.concat([s, win_ret.loc[d]], axis=1).dropna()
                if len(j) >= 5:
                    icw.append(j.iloc[:, 0].rank().corr(j.iloc[:, 1].rank()))
        f = lambda v: {"mean": float(np.nanmean(v)) if v else None, "n": len(v),
                       "t": float(np.nanmean(v) / np.nanstd(v) * np.sqrt(len(v))) if len(v) > 3 and np.nanstd(v) > 0 else None}
        ic[arm] = {"next_full_session": f(icf), "window_15_18": f(icw)}
    for arm in ("C0", "C1", "C2", "C3"):
        base = "C1" if arm == "C3" else arm
        if base not in S:
            results[arm] = {"state": "NOT_RUN", "reason": "score unavailable"}
            continue
        per_filter = {}
        for filt in ("none", "F1", "F1F2"):
            sim = simulate(arm, S[base], dev_days + retro_days, table, pit_d, pit_i, products, filt, didx)
            tr = pd.DataFrame(sim["trades"])
            if tr.empty:
                per_filter[filt] = {"n_trades": 0}
                continue
            tr["unverified_day"] = [(d, c) in unverified for d, c in zip(tr["d"], tr["code"])]
            res = {"n_trades": int(len(tr)), "trades": tr}
            for key in COST_KEYS:
                for name, ds in (("dev", dev_days), ("retro", retro_days)):
                    res[f"{name}_{key}"] = pf.perf(daily_portfolio(tr[pd.to_datetime(tr["d"]).isin(ds)], ds, key), 252)
                    res[f"{name}_{key}_contract_usd"] = float(tr.loc[pd.to_datetime(tr["d"]).isin(ds), f"pnl1c_{key}"].sum())
            per_filter[filt] = res
        valid = {k: v for k, v in per_filter.items() if v.get("n_trades")}
        pick = max(valid, key=lambda k: (valid[k]["dev_C3L"].get("sharpe") or -99)) if valid else None
        results[arm] = {"filter_selected_on_dev": pick, "filters": per_filter}
    # serialise
    out = {"generated_at": now_kst_iso(), "runtime_s": round(time.time() - t0, 1), "universe": codes,
           "dev": [str(DEV[0].date()), str(DEV[1].date())], "retro": [str(RETRO[0].date()), str(RETRO[1].date())],
           "labels": {"dev": "development (filter choice); overlaps dates examined in earlier intraday research",
                      "retro": "RETROSPECTIVE (opened holdout)"},
           "ic_dev": ic, "meta": S["_meta"], "arms": {}}
    trades_all = []
    for arm, r in results.items():
        if "filters" not in r:
            out["arms"][arm] = r
            continue
        a = {"filter_selected_on_dev": r["filter_selected_on_dev"], "filters": {}}
        for filt, v in r["filters"].items():
            if not v.get("n_trades"):
                a["filters"][filt] = {"n_trades": 0}
                continue
            tr = v.pop("trades")
            a["filters"][filt] = {k: v[k] for k in v}
            a["filters"][filt]["avg_hold_min"] = float(tr["hold_min"].mean())
            a["filters"][filt]["trades_on_unverified_days"] = int(tr["unverified_day"].sum())
            a["filters"][filt]["gross_ret_mean_bp"] = float(tr["ret_C0"].mean() * 1e4)
            a["filters"][filt]["cost_C3L_mean_bp"] = float((tr["ret_C0"] - tr["ret_C3L"]).mean() * 1e4)
            if filt == r["filter_selected_on_dev"]:
                trades_all.append(tr.assign(arm=arm, filter=filt))
        sel = a["filters"].get(r["filter_selected_on_dev"], {})
        srs = [v.get("dev_C3L", {}).get("daily_sr") for v in a["filters"].values() if v.get("n_trades")]
        if sel.get("n_trades"):
            dv = sel["dev_C3L"]
            a["dsr_dev"] = deflated(dv.get("daily_sr") or 0, dv["n"], dv.get("skew") or 0, dv.get("kurt") or 3, srs)
        out["arms"][arm] = a
    if trades_all:
        tall = pd.concat(trades_all, ignore_index=True)
        write_json(OUT / "trades_selected.json", tall.to_dict(orient="records"))
    write_json(OUT / "summary.json", out)
    print(out["runtime_s"], {a: (v.get("filter_selected_on_dev"), {f: (x.get("n_trades"), round((x.get("dev_C3L") or {}).get("sharpe") or 0, 2),
          round((x.get("retro_C3L") or {}).get("sharpe") or 0, 2)) for f, x in v.get("filters", {}).items()}) for a, v in out["arms"].items()})
    print("IC", ic)


if __name__ == "__main__":
    main()
