"""Track 1 low-cost universe — product cost matrix and point-in-time cost universes (no returns used here).

  python -m futures_alpha_graph.track1.lowcost_matrix

Cost inputs (per side, as a fraction of notional):
  commission  NH official online (HTS) futures rates, read 2026-11-30 on nhsec.com 매매수수료 page:
              index futures (KOSPI200 / KOSDAQ150 / mini KOSPI200 / Euro Stoxx50 / KRX300 / KOSDAQ Global) 0.0097974%,
              single-stock futures 0.0095216%, V-KOSPI 0.014%, sector / Korea Value-up index futures 0.010%.
              KTB, currency, gold and ETF futures are not in the online table -> UNKNOWN; the index rate is used and flagged.
              Whether the rate includes KRX/related-agency fees is not stated for futures -> not added again.
  tick        smallest step between distinct TRADED prices of the product in the month (settlement excluded, see
              trade_ticks); KOSPI200 0.05 and mini 0.02 match broker product pages.
  spread C5   NH price-all-futures snapshot (22 product groups, collected 2026-11-29 01:55 KST = end of the 11-27 session):
              half the quoted spread; a single post-session snapshot, not opening-auction cost -> UNVERIFIED
Models: C0 0 | C1 commission | C2 C1 + 0.5 tick | C3 C1 + 1 tick | C4 C1 + 2 ticks | C5 C1 + half snapshot spread |
        PAPER_OW 2.5bp per side | PAPER_RT 2.5bp per round trip = 1.25bp per side
Universes (configs/track1_lowcost.json) use only information before t: trailing close (t-1), static specs, trailing
20-session median traded value. Family de-duplication: one series per economic underlying per day (largest trailing
traded value), e.g. KOSPI200 and mini KOSPI200 count once.
Outputs: reports/track1_lowcost/KR_PRODUCT_COST_MATRIX.csv, LOW_COST_UNIVERSE_COUNTS.csv,
         artifacts/track1_dataset/lowcost/{cost_daily.parquet, universe_masks.parquet} (git-ignored), matrix.json
"""
from __future__ import annotations

import glob
import json

import numpy as np
import pandas as pd

from futures_alpha_graph.settings import ARTIFACTS, PKG, now_kst_iso, read_json, write_json

KR = ARTIFACTS / "track1_dataset" / "kr"
OUT = ARTIFACTS / "track1_dataset" / "lowcost"
REP = PKG / "reports" / "track1_lowcost"
CFG = read_json(PKG / "configs" / "track1_lowcost.json")
NH_RATE = {"INDEX_MAJOR": 0.000097974, "SINGLE_STOCK": 0.000095216, "VOLATILITY": 0.00014, "SECTOR_VALUEUP": 0.0001}
MAJOR_INDEX = {"코스피200", "미니코스피200", "코스닥150", "유로스톡스50", "KRX300", "코스닥 글로벌"}
FAMILY = {"미니코스피200": "코스피200"}


def commission(product: str, cls: str) -> tuple[float, str]:
    if cls == "SINGLE_STOCK":
        return NH_RATE["SINGLE_STOCK"], "NH_OFFICIAL"
    if cls == "VOLATILITY":
        return NH_RATE["VOLATILITY"], "NH_OFFICIAL"
    if cls == "EQUITY_INDEX":
        if product.replace(" ", "") in {p.replace(" ", "") for p in MAJOR_INDEX}:
            return NH_RATE["INDEX_MAJOR"], "NH_OFFICIAL"
        return NH_RATE["SECTOR_VALUEUP"], "NH_OFFICIAL (sector/value-up row)"
    return NH_RATE["INDEX_MAJOR"], "ASSUMED (not in NH online table)"


def min_trade_step(prices) -> float | None:
    """Smallest positive gap between distinct traded prices; None with fewer than 3 distinct prices."""
    u = np.unique(np.round(np.asarray(prices, float), 6))
    d = np.diff(u)
    d = d[d > 1e-9]
    return float(np.round(d.min(), 6)) if len(u) >= 3 and len(d) else None


def trade_ticks() -> pd.DataFrame:
    """Smallest step between distinct TRADED prices (open/high/low/close) of a product in a month. Settlement prices are
    excluded: they can sit off the trading grid (mini KOSPI200 settles on 0.01 although it trades on 0.02), which made
    the earlier kr_exec_audit ticks too small for some products."""
    from futures_alpha_graph.track1 import kr_dataset as kd
    rows = kd.load_rows()
    r = rows[rows.trqu > 0]
    px = pd.concat([r[["product", "date", c]].rename(columns={c: "p"}) for c in ("mkp", "hipr", "lopr", "clpr")])
    px = px[px.p > 0]
    px["ym"] = px.date.dt.to_period("M").astype(str)
    out = []
    for (prod, ym), g in px.groupby(["product", "ym"]):
        tick = min_trade_step(g.p.to_numpy())
        if tick is not None:
            out.append({"product": prod, "ym": ym, "tick": tick})
    t = pd.DataFrame(out)
    old = pd.read_parquet(KR / "kr_ticks.parquet")
    j = t.merge(old[["product", "ym", "tick"]], on=["product", "ym"], suffixes=("", "_old"))
    changed = j[(j.tick - j.tick_old).abs() > 1e-9]
    write_json(OUT / "tick_correction.json", {"product_months_compared": int(len(j)), "changed": int(len(changed)),
                                              "changed_products": sorted(changed["product"].unique())[:60],
                                              "median_ratio_new_over_old_changed": float((changed.tick / changed.tick_old).median()) if len(changed) else None})
    return t


def snapshot_spreads() -> pd.DataFrame:
    rows = []
    for f in glob.glob(str(ARTIFACTS / "raw" / "nh" / "domestic" / "price-all-futures" / "*.json")):
        d = json.loads(open(f, encoding="utf-8").read())
        for r in (d.get("response") or {}).get("Occurs1") or []:
            try:
                b, a, last = float(r["occurs1_bid_pric"]), float(r["occurs1_ask_pric"]), float(r["occurs1_last_pric"])
            except (KeyError, ValueError):
                continue
            if b > 0 and a > b:
                rows.append({"srtnCd": r["occurs1_sym_exch"], "nh_name": r.get("occurs1_sym_nm"), "bid": b, "ask": a, "last": last,
                             "spread": a - b, "opint": float(r.get("occurs1_opint") or 0), "collected_at": d.get("collected_at")})
    return pd.DataFrame(rows)


def status_reason(row, last_day: str) -> str:
    """Why a product is (not) usable on the last panel session. Rule-based on the panel and the NH catalogue only."""
    if str(row.last_date) < last_day:
        if pd.isna(row.volume_median_60d):
            return f"NOT_LISTED: no trade in the last ~60 sessions (last trade {row.last_date}); product delisted or no series listed"
        return f"NOT_TRADED_LAST_SESSION: last trade {row.last_date}; 60-session median volume {row.volume_median_60d:g} contracts"
    if not row.in_U0_last_session and row.base_eligible_last_session:
        return f"FAMILY_DEDUPED: eligible, but counted once through the larger member of family {row.family}"
    if not row.in_U0_last_session:
        return "LISTED_ILLIQUID: traded on the last session but fails the U0 PIT rule (60-session median volume >= 100 or < 60 prior sessions)"
    if row.nh_orderable_qty_read is False or row.nh_orderable_qty_read == False:  # noqa: E712
        return "LISTED_U0_NH_NO_QTY: NH orderable-quantity read returned no quantity"
    if pd.isna(row.nh_orderable_qty_read):
        return "LISTED_U0_NH_UNMAPPED: no NH code mapped to this product in the read-only catalogue"
    return "TRADABLE: listed, in U0 on the last session, NH orderable-quantity read OK"


def main():
    panel = pd.read_parquet(KR / "kr_panel.parquet")
    elig = pd.read_parquet(KR / "kr_pit_eligibility.parquet")
    OUT.mkdir(parents=True, exist_ok=True)
    tt = trade_ticks()
    tt.to_parquet(OUT / "ticks_trade.parquet", index=False)
    ticks = tt.set_index(["product", "ym"]).tick
    cat = pd.read_parquet(ARTIFACTS / "track1_dataset" / "contract_master" / "nh_product_catalog.parquet")
    audit = read_json(KR / "kr_audit.json", {})
    nh_map = audit.get("nh_mapping", {})                         # NH code -> data.go.kr product
    dom = cat[cat.market == "domestic"].set_index("code")
    nh_tradable = {prod: bool(dom.loc[code, "orderable_qty_read"]) for code, prod in nh_map.items() if code in dom.index}
    nh_connected = {prod: dom.loc[code, "nh_connected_status"] == "OK" for code, prod in nh_map.items() if code in dom.index}
    p = panel[panel.quality_status == "OK"].copy()
    p["ym"] = p.date.dt.to_period("M").astype(str)
    p["tick"] = [ticks.get((a, b), np.nan) for a, b in zip(p["product"], p.ym)]
    p = p.sort_values(["futuresname", "date"])
    p["prev_close"] = p.groupby("futuresname").close.shift(1)
    com = {pr: commission(pr, c) for pr, c in p.groupby("product").asset_class.first().items()}
    p["commission"] = p["product"].map(lambda x: com[x][0])
    p["commission_source"] = p["product"].map(lambda x: com[x][1])
    p["tick_bp"] = p.tick / p.prev_close * 1e4                   # information before t
    p["tick_value_krw"] = p.tick * p.contract_multiplier_est
    p["notional_krw"] = p.close * p.contract_multiplier_est
    for k, n in (("C1", 0), ("C2", 0.5), ("C3", 1), ("C4", 2)):
        p[f"cost_{k}_bp"] = p.commission * 1e4 + n * p.tick_bp
    snap = snapshot_spreads()
    p = p.merge(snap[["srtnCd", "spread"]].rename(columns={"srtnCd": "contract_id", "spread": "snap_spread"}), on="contract_id", how="left")
    last_day = p.date.max()
    p.loc[p.date != last_day, "snap_spread"] = np.nan              # snapshot belongs to the last session only
    p["cost_C5_bp"] = p.commission * 1e4 + 0.5 * p.snap_spread / p.close * 1e4
    p["family"] = p["product"].map(lambda x: FAMILY.get(x, x))
    p["amount_med20"] = p.groupby("futuresname").amount.transform(lambda s: s.rolling(20, min_periods=10).median().shift(1))
    p["volume_med20"] = p.groupby("futuresname").volume.transform(lambda s: s.rolling(20, min_periods=10).median().shift(1))
    OUT.mkdir(parents=True, exist_ok=True)
    REP.mkdir(parents=True, exist_ok=True)
    keep = ["futuresname", "product", "family", "asset_class", "contract_role", "date", "contract_id", "close", "prev_close", "tick", "tick_bp",
            "tick_value_krw", "contract_multiplier_est", "notional_krw", "commission", "commission_source", "cost_C1_bp", "cost_C2_bp",
            "cost_C3_bp", "cost_C4_bp", "cost_C5_bp", "snap_spread", "volume", "amount", "open_interest", "amount_med20", "volume_med20"]
    p[keep].to_parquet(OUT / "cost_daily.parquet", index=False)
    # ------------------------------------------------------------- per-product matrix (MAIN series)
    m = p[p.contract_role == "MAIN"]
    recent = m[m.date > m.date.max() - pd.Timedelta(days=92)]
    g = m.groupby("product")
    gr = recent.groupby("product")
    mat = pd.DataFrame({
        "asset_class": g.asset_class.first(), "family": g.family.first(), "first_date": g.date.min().dt.date, "last_date": g.date.max().dt.date,
        "multiplier": g.contract_multiplier_est.median(), "tick_latest": g.tick.last(), "close_latest": g.close.last(),
        "tick_value_krw_latest": g.tick_value_krw.last(), "notional_krw_latest": g.notional_krw.last(),
        "tick_bp_median_all": g.tick_bp.median(), "tick_bp_median_60d": gr.tick_bp.median(),
        "commission_bp": g.commission.first() * 1e4, "commission_source": g.commission_source.first(),
        "C1_bp": g.cost_C1_bp.median(), "C2_bp_60d": gr.cost_C2_bp.median(), "C3_bp_60d": gr.cost_C3_bp.median(), "C4_bp_60d": gr.cost_C4_bp.median(),
        "C3_bp_median_all": g.cost_C3_bp.median(), "C5_bp_snapshot": g.cost_C5_bp.last(),
        "snapshot_spread_ticks": (g.snap_spread.last() / g.tick.last()),
        "volume_median_60d": gr.volume.median(), "amount_median_60d_krw": gr.amount.median(), "open_interest_latest": g.open_interest.last(),
        "margin": "NOT FOUND (KRX/NH margin table not retrieved)"})
    mat["nh_orderable_qty_read"] = mat.index.map(lambda x: nh_tradable.get(x))
    mat["nh_connected_series"] = mat.index.map(lambda x: nh_connected.get(x))
    mat["listed_now"] = mat.last_date.astype(str) >= str(m.date.max().date())
    mat = mat.sort_values("C3_bp_60d")
    # ------------------------------------------------------------- PIT universes
    E = elig.stack()
    E = E[E].index                                               # (date, futuresname) eligible under the base PIT rule
    base = p.set_index(["date", "futuresname"]).loc[lambda x: x.index.isin(E)]
    U = CFG["universes"]
    liq_min = CFG["liquidity_min_amount_med20_krw"]
    r = base.reset_index()
    pct = r.groupby("date").amount_med20.rank(pct=True)
    conds = {"U0": np.ones(len(r), bool), "U1": r.cost_C3_bp <= 2.5, "U2": r.cost_C3_bp <= 5.0, "U3": r.cost_C3_bp <= 8.7, "U4": r.cost_C3_bp <= 10.0,
             "U5": r.asset_class != "SINGLE_STOCK", "U6": r.asset_class.isin(["EQUITY_INDEX", "RATES", "FX"]), "U7": pct >= 0.7,
             "U8": (r.cost_C3_bp <= 8.7) & (r.amount_med20 >= liq_min)}
    masks = {}
    rows = []
    for u, c in conds.items():
        sub = r[np.asarray(c, bool)].copy()
        # family de-duplication per day: keep the largest trailing traded value
        sub = sub.sort_values("amount_med20", ascending=False).drop_duplicates(["date", "family"])
        masks[u] = sub[["date", "futuresname"]].assign(u=u)
        per = sub.groupby("date").size()
        last_d = r.date.max()
        rows.append({"universe": u, "rule": U[u], "products_ever": int(sub["product"].nunique()),
                     "independent_underlyings_ever": int(sub.family.nunique()),
                     "main_series_ever": int(sub[sub.contract_role == "MAIN"].futuresname.nunique()),
                     "second_series_ever": int(sub[sub.contract_role == "SECOND"].futuresname.nunique()),
                     "daily_valid_mean": float(per.mean()) if len(per) else 0.0, "daily_valid_median": float(per.median()) if len(per) else 0.0,
                     "days_with_ge_10": int((per >= 10).sum()), "days_with_ge_5": int((per >= 5).sum()),
                     "median_last_60d": float(per[per.index > last_d - pd.Timedelta(days=92)].median()) if len(per) else 0.0,
                     "median_last_1y": float(per[per.index > last_d - pd.Timedelta(days=365)].median()) if len(per) else 0.0,
                     "nh_tradable_products": int(sum(1 for x in sub["product"].unique() if nh_tradable.get(x))),
                     "nh_connected_products": int(sum(1 for x in sub["product"].unique() if nh_connected.get(x))),
                     "cost_C3_bp_mean": float(sub.cost_C3_bp.mean()), "cost_C3_bp_median": float(sub.cost_C3_bp.median()),
                     "cost_C2_bp_median": float(sub.cost_C2_bp.median()), "amount_med20_median_krw": float(sub.amount_med20.median()),
                     "by_class": sub.drop_duplicates("product").asset_class.value_counts().to_dict()})
    cnt = pd.DataFrame(rows)
    u0_last = set(masks["U0"][masks["U0"].date == last_day].futuresname.map(p.drop_duplicates("futuresname").set_index("futuresname")["product"]))
    mat["in_U0_last_session"] = mat.index.isin(u0_last)
    mat["base_eligible_last_session"] = mat.index.isin(set(r[r.date == last_day]["product"]))
    mat["status_reason"] = [status_reason(row, str(last_day.date())) for row in mat.itertuples()]
    mat.to_csv(REP / "KR_PRODUCT_COST_MATRIX.csv", encoding="utf-8")
    cnt.to_csv(REP / "LOW_COST_UNIVERSE_COUNTS.csv", index=False, encoding="utf-8")
    pd.concat(masks.values()).to_parquet(OUT / "universe_masks.parquet", index=False)
    # questions 1-3: products under 2.5bp / 8.7bp at C1..C3 on the latest 60 days (MAIN)
    L = mat[mat.listed_now]
    q = {f"{k}_le_{t}": int((L[f"{k}_bp_60d" if k != 'C1' else 'C1_bp'] <= t).sum()) for k in ("C1", "C2", "C3", "C4") for t in (2.5, 5.0, 8.7, 10.0)}
    by_cls = mat[mat.listed_now].groupby("asset_class")[["C1_bp", "C2_bp_60d", "C3_bp_60d", "tick_bp_median_60d"]].median().round(2)
    write_json(OUT / "matrix.json", {"generated_at": now_kst_iso(), "products": int(len(mat)), "listed_now": int(mat.listed_now.sum()),
                                     "counts_latest_60d_listed": q,
                                     "status_reasons": mat.status_reason.str.split(":").str[0].value_counts().to_dict(), "median_cost_by_class_listed": by_cls.to_dict(orient="index"),
                                     "snapshot": {"rows": int(len(snap)), "collected_at": snap.collected_at.max() if len(snap) else None},
                                     "nh_commission_source": "https://www.nhsec.com/WMDoc.action?viewPage=/guestGuide/business/feeBuySell.jsp (read 2026-11-30)",
                                     "llm_calls": 0, "nh_calls": 0})
    print(json.dumps(q), "\n", by_cls.to_string(), "\n", cnt[["universe", "products_ever", "independent_underlyings_ever", "daily_valid_median", "median_last_60d", "cost_C3_bp_median", "nh_tradable_products"]].to_string())


if __name__ == "__main__":
    main()
