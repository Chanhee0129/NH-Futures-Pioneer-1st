"""Asset-day design matrix for B0-B4 (protocol e2a-1.0)."""
from __future__ import annotations

import json

import numpy as np
import pandas as pd

from event_to_alpha import config as C
from event_to_alpha.graph import cross_market as G

PROTO = json.loads((C.CONFIGS / "RESEARCH_PROTOCOL.json").read_text(encoding="utf-8"))
FEAT = PROTO["features"]
B0 = [f for f in FEAT["B0"] if f != "gap_ret"]  # amendment A1: gap_ret is look-ahead for an opening-auction entry
B1 = B0 + FEAT["B1_add"]
B2 = B1 + FEAT["B2_add_to_B1"]
B3 = B1 + FEAT["B3_add_to_B1"]
ARMS = {"B0": B0, "B1": B1, "B2": B2, "B3": B3, "B4": B3}
INFL = {"CPI", "PPI", "PCE"}
GROWTH = {"NFP", "GDP", "JOBLESS_CLAIMS"}
FOMC = {"FOMC_STATEMENT", "FOMC_MINUTES"}


def official_day_features() -> pd.DataFrame:
    ev = pd.read_parquet(C.DATA / "official_events.parquet").dropna(subset=["kr_date"])
    ev["kr_date"] = pd.to_datetime(ev.kr_date)
    rows = {}
    for _, e in ev.iterrows():
        r = rows.setdefault(e.kr_date, {"ev_inflation": 0.0, "ev_growth": 0.0, "ev_fomc": 0.0, "infl_change_sign": 0.0,
                                         "growth_change_sign": 0.0, "official_ids": []})
        r["official_ids"].append(e.official_event_id)
        ch = e.get("change_vs_prev")
        if e.event_type in INFL:
            r["ev_inflation"] = 1.0
            if pd.notna(ch):
                r["infl_change_sign"] += float(np.sign(ch))
        elif e.event_type in GROWTH:
            r["ev_growth"] = 1.0
            if pd.notna(ch):
                s = float(np.sign(ch))
                r["growth_change_sign"] += -s if e.event_type == "JOBLESS_CLAIMS" else s
        elif e.event_type in FOMC:
            r["ev_fomc"] = 1.0
    df = pd.DataFrame.from_dict(rows, orient="index")
    df.index.name = "date"
    df["infl_change_sign"] = np.sign(df.infl_change_sign)
    df["growth_change_sign"] = np.sign(df.growth_change_sign)
    return df


def design() -> pd.DataFrame:
    p = pd.read_parquet(C.DATA / "MARKET_PANEL.parquet")
    p = p[p.asset.isin(C.ASSETS)].copy()
    off = official_day_features()
    p = p.merge(off.drop(columns=["official_ids"]), left_on="date", right_index=True, how="left")
    p["official_ids"] = p.date.map(off.official_ids).map(lambda x: x if isinstance(x, list) else [])
    for c in ["ev_inflation", "ev_growth", "ev_fomc", "infl_change_sign", "growth_change_sign"]:
        p[c] = p[c].fillna(0.0)
    p["ev_inflation_x_dy2"] = p.ev_inflation * p.us_dy2_bp
    p["ev_growth_x_spx"] = p.ev_growth * p.us_spx_ret
    p["ev_fomc_x_dy2"] = p.ev_fomc * p.us_dy2_bp
    dfp = C.DATA / "day_features.parquet"
    if dfp.exists():
        df = pd.read_parquet(dfp)
        p = p.merge(df, on="date", how="left")
    for c in FEAT["B2_add_to_B1"] + FEAT["B3_add_to_B1"] + ["news_ok", "llm_ok", "llm_other_dir"]:
        if c not in p:
            p[c] = np.nan
    # graph candidacy (B4): asset reachable from active LLM shocks
    ev_path = C.DATA / "events.jsonl"
    cand = {}
    if ev_path.exists():
        for line in ev_path.read_text(encoding="utf-8").splitlines():
            r = json.loads(line)
            cand[pd.Timestamp(r["kr_date"])] = {c["asset"] for c in r.get("affected_asset_candidates", [])}
    p["graph_candidate"] = [a in cand.get(d, set()) for a, d in zip(p.asset, p.date)]
    p["post_night_market"] = p.date >= pd.Timestamp(C.KRX_NIGHT_MARKET_START)
    spec = pd.DataFrame(C.UNIVERSE).T
    p["multiplier"] = p.asset.map(spec.multiplier).astype(float)
    p["tick"] = p.asset.map(spec.tick).astype(float)
    p["tick_value"] = p.asset.map(spec.tick_value).astype(float)
    return p.sort_values(["date", "asset"]).reset_index(drop=True)


def news_common_days(p: pd.DataFrame) -> pd.DatetimeIndex:
    d = p.drop_duplicates("date")
    return pd.DatetimeIndex(d[(d.news_ok == 1.0)].date)
