"""Event-to-Alpha v2 (e2a-protocol-2.0): common predictor interface, A/B/C x relaxed/strict, daily delayed-entry and
minute (09:06 -> 15:30) experiments, paired comparisons.

python -m event_to_alpha.research.v2 events     # v1 prompt event records for the minute-window days (GKG headlines)
python -m event_to_alpha.research.v2 run        # experiments + C screening (LLM, cached) -> outputs/v2/*
"""
from __future__ import annotations

import json
import math
import sys
from dataclasses import asdict, dataclass

import numpy as np
import pandas as pd

from event_to_alpha import config as C
from event_to_alpha.events import llm, news
from event_to_alpha.events import screen as S

OUT = C.OUT / "v2"
LOC = C.DATA / "v2"
ALPHA = 10.0
MODEL_VERSION = "ridge-v2.0"
A_FEATS = ["us_spx_ret", "us_ndx_ret", "us_dy2_bp", "us_dy10_bp", "us_dvix", "us_dx_ret", "gap_ret", "prev_oc_ret", "mom5_prev"]
NEWS_FEATS = ["ev_inflation", "ev_growth", "ev_fomc", "ev_inflation_x_dy2", "ev_growth_x_spx", "ev_fomc_x_dy2", "infl_change_sign",
              "growth_change_sign", "llm_infl_dir", "llm_growth_dir", "llm_policy_dir", "llm_risk_off"]
B_FEATS = A_FEATS + NEWS_FEATS
M_A_FEATS = ["us_spx_ret", "us_ndx_ret", "us_dy2_bp", "us_dy10_bp", "us_dvix", "us_dx_ret", "ov_to_0905", "early_0845_0905", "prev_day_ret"]
M_B_FEATS = M_A_FEATS + NEWS_FEATS
Z_MIN, Q90 = 1.5, 1.2816


# ----------------------------------------------------------------------------- predictor interface
@dataclass
class Prediction:
    asset: str
    expected_gross_return_bp: float | None
    horizon_start: str
    horizon_end: str
    uncertainty_bp: float | None
    unavailable_reason: str | None
    model_version: str
    train_end: str | None


def ridge_fit(X: np.ndarray, y: np.ndarray, alpha: float = ALPHA) -> dict | None:
    n, k = X.shape
    if n < max(20, k + 5):
        return None
    mu, sd = X.mean(0), X.std(0, ddof=1)
    sd[sd == 0] = 1
    Z = (X - mu) / sd
    Zc = Z - Z.mean(0)
    A = np.linalg.inv(Zc.T @ Zc + alpha * np.eye(k))
    b = A @ Zc.T @ (y - y.mean())
    resid = y - (y.mean() + Zc @ b)
    s2 = float(resid @ resid / max(n - k - 1, 1))
    return {"mu": mu, "sd": sd, "zbar": Z.mean(0), "ybar": float(y.mean()), "b": b, "A": A, "ZtZ": Zc.T @ Zc, "s2": s2, "n": n}


def ridge_predict(m: dict, x: np.ndarray) -> tuple[float, float]:
    z = (x - m["mu"]) / m["sd"] - m["zbar"]
    pred = m["ybar"] + float(z @ m["b"])
    var = m["s2"] / m["n"] + m["s2"] * float(z @ m["A"] @ m["ZtZ"] @ m["A"] @ z)   # sandwich variance of the predicted mean
    return pred, math.sqrt(max(var, 0.0))


def roundtrip_cost(open_px: float, tick: float, ticks_per_side: float) -> float:
    return 2 * (C.COMMISSION_RATE + ticks_per_side * tick / open_px)


# ----------------------------------------------------------------------------- data
def events_all() -> dict:
    ev = {}
    for p in [C.DATA / "events.jsonl", LOC / "events_v2.jsonl"]:
        if p.exists():
            for line in p.read_text(encoding="utf-8").splitlines():
                r = json.loads(line)
                ev[r["kr_date"]] = r
    return ev


def build_window_events(since: str = "2026-09-14") -> dict:
    """Event records for every KR day in the minute window (GKG headlines; frozen v1 prompt event-intel-1.0)."""
    from event_to_alpha.graph import cross_market as G
    us = pd.read_parquet(C.DATA / "us_aligned.parquet")
    off = pd.read_parquet(C.DATA / "official_events.parquet")
    off["kr_date"] = pd.to_datetime(off.kr_date)
    have = events_all()
    LOC.mkdir(parents=True, exist_ok=True)
    out, n = [], 0
    for t in us.index[us.index >= since]:
        d = str(t.date())
        if d in have and have[d].get("analysis_status") == "OK":
            continue
        raw = news.load_day(d)
        if raw is None:
            continue
        sel = news.select_headlines(raw)
        if len(sel) < 5:
            continue
        evd = [{"evidence_id": r.evidence_id, "text": r.link_text} for r in sel.itertuples()] + news.market_facts(us.loc[t]) + \
            news.official_facts(off[off.kr_date == t])
        rec = llm.extract(d, evd)
        o = rec["output"] or {}
        shocks = [s for s in o.get("shocks", []) if s.get("evidence_ids")]
        active = sorted({s["shock_type"] for s in shocks if s.get("direction") in ("UP", "DOWN", "MIXED")})
        out.append({"event_id": f"E2A-{t:%Y%m%d}", "kr_date": d, "shocks": shocks, "primary_shock": o.get("primary_shock"),
                    "risk_sentiment": o.get("risk_sentiment"), "analysis_status": o.get("analysis_status", "NOT_RUN"), "evidence": evd,
                    "affected_asset_candidates": G.candidates_for_shocks(active), "news_source": str(raw.news_source.iloc[0]) if "news_source" in raw else None,
                    "validation": rec["validation"], "llm_features": llm.features(o)})
        n += 1
        print(n, d, len(sel), o.get("analysis_status"), flush=True)
    with (LOC / "events_v2.jsonl").open("w", encoding="utf-8") as f:
        for r in out:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    return {"new_records": n}


def day_llm_features(ev: dict) -> pd.DataFrame:
    rows = []
    for d, r in ev.items():
        if r.get("analysis_status") != "OK":
            continue
        f = r.get("llm_features") or llm.features({"analysis_status": "OK", "shocks": r.get("shocks", []), "risk_sentiment": r.get("risk_sentiment"),
                                                    "contradicting_evidence": r.get("contradicting_evidence", []), "uncertainty": r.get("uncertainty")})
        rows.append({"date": pd.Timestamp(d), **{k: f.get(k, 0.0) for k in ("llm_infl_dir", "llm_growth_dir", "llm_policy_dir", "llm_risk_off")}})
    return pd.DataFrame(rows)


# ----------------------------------------------------------------------------- selection
def select(day_preds: list[dict], rule: str, prior: dict, arm: str) -> dict | None:
    """day_preds: per asset {asset, pred, se, cost, stress, ...}. Returns the chosen candidate or None."""
    cands = []
    for p in day_preds:
        if p["pred"] is None:
            continue
        net = abs(p["pred"]) - p["cost"]
        if rule == "relaxed":
            ok = net > 0
            why = "net>0" if ok else "net<=0"
        else:
            if p["se"] is None or p["se"] <= 0:
                p["strict_status"] = "HOLD_NO_UNCERTAINTY"
                continue
            z = p["pred"] / p["se"]
            hist = prior.get((arm, p["asset"]), [])
            if len(hist) < 20:
                p["strict_status"] = "HOLD_NO_VALIDATION_HISTORY"
                continue
            f = np.array([h[0] for h in hist])
            y = np.array([h[1] for h in hist])
            corr = float(np.corrcoef(f, y)[0, 1]) if f.std() > 0 and y.std() > 0 else 0.0
            dr = np.sign(f) * y
            lb = dr.mean() - Q90 * dr.std(ddof=1) / math.sqrt(len(dr))
            ok = abs(z) >= Z_MIN and corr > 0 and lb > p["cost"] and abs(p["pred"]) > p["stress"]
            why = f"|Z|={abs(z):.2f} corr={corr:.3f} lb90={lb * 1e4:.2f}bp cost={p['cost'] * 1e4:.2f}bp"
            p["strict_status"] = "PASS" if ok else "FAIL"
        if ok:
            cands.append({**p, "net": net, "direction": "LONG" if p["pred"] > 0 else "SHORT", "why": why})
    cands.sort(key=lambda c: -c["net"])
    return cands


def pnl(c: dict | None, y: float, open_px: float, tick: float, mult: float) -> float:
    if not c:
        return 0.0
    s = 1 if c["direction"] == "LONG" else -1
    return (s * y - c["cost"]) * open_px * mult   # KRW for one contract


def paired(a: pd.Series, b: pd.Series, n_boot=2000, block=5, seed=7) -> dict:
    d = (a - b).dropna()
    n = len(d)
    res = {"n_days": n, "mean_diff_krw": float(d.mean()) if n else None, "nonzero_days": int((d != 0).sum())}
    if n < 30 or (d != 0).sum() < 10:
        res["verdict"] = "INSUFFICIENT_EVIDENCE"
        return res
    rng = np.random.default_rng(seed)
    x = d.values
    bs = []
    for _ in range(n_boot):
        idx, i = [], rng.integers(n)
        for t in range(n):
            if t and rng.random() < 1 / block:
                i = rng.integers(n)
            idx.append(i)
            i = (i + 1) % n
        bs.append(x[idx].mean())
    res.update({"ci90": [float(np.quantile(bs, 0.05)), float(np.quantile(bs, 0.95))],
                "verdict": "POSITIVE" if np.quantile(bs, 0.05) > 0 else ("NEGATIVE" if np.quantile(bs, 0.95) < 0 else "NOT_SIGNIFICANT")})
    return res


# ----------------------------------------------------------------------------- experiment 1: daily delayed entry
def daily_rows(ev: dict) -> pd.DataFrame:
    d = pd.read_parquet(C.DATA / "design.parquet")
    lf = day_llm_features(ev)
    d = d.drop(columns=[c for c in ("llm_infl_dir", "llm_growth_dir", "llm_policy_dir", "llm_risk_off") if c in d]).merge(lf, on="date", how="left")
    news_days = set(lf.date)
    d = d.sort_values(["asset", "date"])
    d["next_date"] = d.groupby("asset").date.shift(-1)
    for c in ("oc_ret", "open", "close", "valid_oc"):
        d[f"next_{c}"] = d.groupby("asset")[c].shift(-1)
    d = d[d.date.isin(news_days) & d.next_oc_ret.notna() & (d.next_valid_oc == True)]  # noqa: E712
    for c in B_FEATS:
        d[c] = d[c].fillna(0.0)
    return d.reset_index(drop=True)


def run_daily(ev: dict, min_train=60) -> dict:
    d = daily_rows(ev)
    days = sorted(d.date.unique())
    log, prior, recs = [], {}, []
    screens = []
    for i, t in enumerate(days):
        today = d[d.date == t]
        train = d[d.next_date < t]
        if train.date.nunique() < min_train:
            continue
        preds = {"A": [], "B": []}
        for arm, feats in (("A", A_FEATS), ("B", B_FEATS)):
            for _, r in today.iterrows():
                tr = train[train.asset == r.asset]
                m = ridge_fit(tr[feats].values.astype(float), tr.next_oc_ret.values.astype(float))
                cost = roundtrip_cost(r.next_open, r.tick, 1.0)
                stress = roundtrip_cost(r.next_open, r.tick, 2.0)
                if m is None:
                    pr = Prediction(r.asset, None, f"{r.next_date.date()} open", f"{r.next_date.date()} close", None, "training rows < 20", MODEL_VERSION, None)
                    preds[arm].append({"asset": r.asset, "pred": None, "se": None, "cost": cost, "stress": stress, "row": r, "prediction": asdict(pr)})
                    continue
                p, se = ridge_predict(m, r[feats].values.astype(float))
                pr = Prediction(r.asset, p * 1e4, f"{r.next_date.date()} open", f"{r.next_date.date()} close", se * 1e4, None, MODEL_VERSION,
                                str(train.next_date.max().date()))
                preds[arm].append({"asset": r.asset, "pred": p, "se": se, "cost": cost, "stress": stress, "row": r, "prediction": asdict(pr)})
        out_day = {"date": t}
        view = {k_: [h for h in v if h[2] < t] for k_, v in prior.items()}   # only predictions realised before this decision
        for rule in ("relaxed", "strict"):
            ca = select(preds["A"], rule, view, "A")
            cb = select(preds["B"], rule, view, "B")
            # C: B's candidates, screened by the LLM; choose by B's score among SUPPORTED
            cc = None
            evd = ev.get(str(pd.Timestamp(t).date()), {}).get("evidence", [])
            for c in cb:
                sc = S.screen(str(pd.Timestamp(t).date()), evd, c["asset"], c["direction"]) if evd else {"supported": False, "error": "no evidence"}
                screens.append({"date": str(pd.Timestamp(t).date()), "rule": rule, "asset": c["asset"], "direction": c["direction"],
                                "supported": sc["supported"], "implied": sc.get("implied_direction"), "verdict": (sc.get("llm") or {}).get("verdict"),
                                "shock": (sc.get("llm") or {}).get("shock_type"), "path": (sc.get("path") or {}).get("nodes"),
                                "evidence_ids": sc.get("valid_evidence_ids"), "counter": (sc.get("llm") or {}).get("counter_explanation")})
                if sc["supported"] and cc is None:
                    cc = c
            for arm, ch in (("A", ca[0] if ca else None), ("B", cb[0] if cb else None), ("C", cc)):
                r = None if ch is None else ch["row"]
                v = pnl(ch, r.next_oc_ret, r.next_open, r.tick, r.multiplier) if ch else 0.0
                out_day[f"{arm}_{rule}_asset"] = ch["asset"] if ch else None
                out_day[f"{arm}_{rule}_dir"] = ch["direction"] if ch else None
                out_day[f"{arm}_{rule}_pnl_krw"] = v
            out_day[f"B_{rule}_n_candidates"] = len(cb)
        # prior OOS history (realised before the NEXT decision: next_date < next t is enforced at use time)
        for arm in ("A", "B"):
            for p in preds[arm]:
                if p["pred"] is not None:
                    prior.setdefault((arm, p["asset"]), []).append((p["pred"], p["row"].next_oc_ret, p["row"].next_date))
        log.append(out_day)
        recs += [p["prediction"] | {"arm": arm, "date": str(pd.Timestamp(t).date())} for arm in ("A", "B") for p in preds[arm]]
    L = pd.DataFrame(log)
    return {"daily": L, "screens": pd.DataFrame(screens), "predictions": pd.DataFrame(recs)}


# ----------------------------------------------------------------------------- experiment 2: minute bars (proxy prices)
def minute_rows(ev: dict) -> pd.DataFrame:
    col = pd.read_csv(C.OUT / "NH_MINUTE_COLLECTION.csv", dtype={"date": str})
    col = col[col.was_main_contract & (col.rows >= 300)]
    d = pd.read_parquet(C.DATA / "design.parquet")
    lf = day_llm_features(ev)
    rows = []
    for asset, g in col.groupby("asset"):
        prev_last, prev_ret = None, None
        for _, c in g.sort_values("date").iterrows():
            b = pd.read_parquet(C.DATA / "nh_minute" / "bars" / asset / f"{c.date}.parquet").sort_values("time")
            pre = b[b.time <= "090400"]
            ent = b[b.time >= "090600"]
            dd = pd.Timestamp(c.date)
            panel = d[(d.asset == asset) & (d.date == dd)]
            exit_t = "153000"
            ex = b[b.time >= exit_t]
            if pre.empty or ent.empty or ex.empty:
                prev_last = b.close.iloc[-1] if len(b) else prev_last
                continue
            p0905, p_open = pre.close.iloc[-1], b.open.iloc[0]
            entry, exitp = ent.open.iloc[0], ex.open.iloc[0]
            row = {"asset": asset, "date": dd, "entry_time": ent.time.iloc[0], "exit_time": ex.time.iloc[0], "entry": entry, "exit": exitp,
                   "y": exitp / entry - 1, "ov_to_0905": (p0905 / prev_last - 1) if prev_last else np.nan, "early_0845_0905": p0905 / p_open - 1,
                   "prev_day_ret": prev_ret if prev_ret is not None else np.nan, "tick": C.UNIVERSE[asset]["tick"], "multiplier": C.UNIVERSE[asset]["multiplier"]}
            if not panel.empty:
                for k in ["us_spx_ret", "us_ndx_ret", "us_dy2_bp", "us_dy10_bp", "us_dvix", "us_dx_ret", "ev_inflation", "ev_growth", "ev_fomc",
                          "ev_inflation_x_dy2", "ev_growth_x_spx", "ev_fomc_x_dy2", "infl_change_sign", "growth_change_sign"]:
                    row[k] = panel[k].iloc[0]
            rows.append(row)
            prev_last, prev_ret = b.close.iloc[-1], row["y"]
    m = pd.DataFrame(rows)
    if m.empty:
        return m
    m = m.merge(lf, on="date", how="left")
    m = m[m.us_spx_ret.notna()] if "us_spx_ret" in m else m.iloc[0:0]
    for c in M_B_FEATS:
        if c not in m:
            m[c] = 0.0
        m[c] = m[c].fillna(0.0)
    return m.reset_index(drop=True)


def run_minute(ev: dict) -> dict:
    m = minute_rows(ev)
    res, log, screens, status = [], [], [], {}
    if m.empty:
        return {"status": {"all": "NO_DATA"}, "daily": pd.DataFrame(), "screens": pd.DataFrame()}
    days = sorted(m.date.unique())
    n = len(days)
    tr_end, va_end = days[int(n * 0.5) - 1], days[int(n * 0.75) - 1]
    models, prior = {}, {}
    for asset, g in m.groupby("asset"):
        tr, va = g[g.date <= tr_end], g[(g.date > tr_end) & (g.date <= va_end)]
        for arm, feats in (("A", M_A_FEATS), ("B", M_B_FEATS)):
            mm = ridge_fit(tr[feats].values.astype(float), tr.y.values.astype(float))
            models[(arm, asset)] = mm
            status[f"{arm}/{asset}"] = f"train {len(tr)} days" if mm else f"UNAVAILABLE (train {len(tr)} days < max(20, {len(feats)} features + 5))"
            if mm is not None:
                prior[(arm, asset)] = [(ridge_predict(mm, r[feats].values.astype(float))[0], r.y, r.date) for _, r in va.iterrows()]
    test = m[m.date > va_end]
    for t, today in test.groupby("date"):
        preds = {"A": [], "B": []}
        for arm, feats in (("A", M_A_FEATS), ("B", M_B_FEATS)):
            for _, r in today.iterrows():
                mm = models.get((arm, r.asset))
                cost, stress = roundtrip_cost(r.entry, r.tick, 1.0), roundtrip_cost(r.entry, r.tick, 2.0)
                if mm is None:
                    preds[arm].append({"asset": r.asset, "pred": None, "se": None, "cost": cost, "stress": stress, "row": r})
                    continue
                p, se = ridge_predict(mm, r[feats].values.astype(float))
                preds[arm].append({"asset": r.asset, "pred": p, "se": se, "cost": cost, "stress": stress, "row": r})
        out = {"date": t}
        for rule in ("relaxed", "strict"):
            ca, cb = select(preds["A"], rule, prior, "A"), select(preds["B"], rule, prior, "B")
            cc = None
            evd = ev.get(str(pd.Timestamp(t).date()), {}).get("evidence", [])
            for c in cb:
                sc = S.screen(str(pd.Timestamp(t).date()), evd, c["asset"], c["direction"]) if evd else {"supported": False}
                screens.append({"date": str(pd.Timestamp(t).date()), "rule": rule, "asset": c["asset"], "direction": c["direction"], "supported": sc["supported"],
                                "verdict": (sc.get("llm") or {}).get("verdict"), "path": (sc.get("path") or {}).get("nodes")})
                if sc["supported"] and cc is None:
                    cc = c
            for arm, ch in (("A", ca[0] if ca else None), ("B", cb[0] if cb else None), ("C", cc)):
                r = None if ch is None else ch["row"]
                out[f"{arm}_{rule}_asset"] = ch["asset"] if ch else None
                out[f"{arm}_{rule}_dir"] = ch["direction"] if ch else None
                out[f"{arm}_{rule}_pnl_krw"] = pnl(ch, r.y, r.entry, r.tick, r.multiplier) if ch else 0.0
        log.append(out)
    return {"status": status, "split": {"train_end": str(pd.Timestamp(tr_end).date()), "valid_end": str(pd.Timestamp(va_end).date()),
                                        "test_days": int(test.date.nunique()), "days_by_asset": m.groupby("asset").size().to_dict()},
            "daily": pd.DataFrame(log), "screens": pd.DataFrame(screens)}


def summarise(L: pd.DataFrame, label: str) -> dict:
    out = {"experiment": label, "days": int(len(L))}
    if L.empty:
        return out
    for rule in ("relaxed", "strict"):
        for arm in ("A", "B", "C"):
            col = f"{arm}_{rule}_pnl_krw"
            traded = L[f"{arm}_{rule}_asset"].notna()
            out[f"{arm}_{rule}"] = {"trades": int(traded.sum()), "no_trade_days": int((~traded).sum()), "total_pnl_krw": float(L[col].sum()),
                                    "mean_pnl_per_trade_krw": float(L.loc[traded, col].mean()) if traded.any() else None,
                                    "hit_rate": float((L.loc[traded, col] > 0).mean()) if traded.any() else None,
                                    "by_asset": L.loc[traded, f"{arm}_{rule}_asset"].value_counts().to_dict()}
        cb, bb, aa = L[f"C_{rule}_pnl_krw"], L[f"B_{rule}_pnl_krw"], L[f"A_{rule}_pnl_krw"]
        out[f"C_minus_B_{rule}"] = paired(cb, bb)
        out[f"B_minus_A_{rule}"] = paired(bb, aa)
        cpick = L[f"C_{rule}_asset"].notna()
        bmatched = bb.where(cpick, 0.0)        # B's independent top pick on days C picks; 0 when C picks none
        out[f"C_vs_B_top_on_C_days_{rule}"] = {**paired(cb, bmatched), "c_days": int(cpick.sum()),
                                               "same_product_days": int((L[f"C_{rule}_asset"] == L[f"B_{rule}_asset"])[cpick].sum()),
                                               "different_selection_days": int((L[f"C_{rule}_asset"] != L[f"B_{rule}_asset"]).sum())}
    return out


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    ev = events_all()
    res = {"protocol": "e2a-protocol-2.0", "model_version": MODEL_VERSION}
    dl = run_daily(ev)
    dl["daily"].to_csv(OUT / "V2_DAILY_DELAYED_SELECTIONS.csv", index=False)
    dl["screens"].to_csv(OUT / "V2_C_SCREENS_DAILY.csv", index=False)
    dl["predictions"].to_csv(LOC / "v2_daily_predictions.csv", index=False)
    res["daily_delayed"] = {"label": "IN_SAMPLE_REUSED (daily KRX history already used in v1/Track 1); news-sample days only",
                            **summarise(dl["daily"], "daily_delayed_entry_D+1_open_to_close")}
    mn = run_minute(ev)
    if not mn["daily"].empty:
        mn["daily"].to_csv(OUT / "V2_MINUTE_SELECTIONS.csv", index=False)
        mn["screens"].to_csv(OUT / "V2_C_SCREENS_MINUTE.csv", index=False)
    res["minute"] = {"label": "MINUTE_BAR_PROXY_PRICES (NH chart-minute trade prices, not quotes); DATA_LIMITED", "model_status": mn["status"],
                     "split": mn.get("split"), **summarise(mn["daily"], "minute_0906_to_1530")}
    C.write_json(OUT / "V2_RESULTS.json", res)
    return res


if __name__ == "__main__":
    if sys.argv[1] == "events":
        print(build_window_events())
    else:
        print(json.dumps(main(), indent=1, default=str)[:5000])
