"""Track 1 Phase 2 — integrity audit of the NH connected series (roll, settlement, volume, look-ahead).

  python -m futures_alpha_graph.track1.roll_audit

Ground truth for "which contract is the NH connected series on":
  G1  Massive Basic per-contract session bars (settlement_price, volume), 15 CME products, 2024-12-02 .. 2026-11-27
  G2  NH per-contract chart-daily bars of the currently listed contracts (data/daily_panel collection, 62 products):
      shows the latest roll(s) into contracts that are still listed.
A day is matched to a contract when the NH connected close equals that contract's settlement (G1) or close (G2)
within half a tick. Roll sessions are predicted from exchange rules (track1/roll_calendar.py) with an offset k learned
from G1 and validated out of sample on G2 (and leave-one-out on G1).

Outputs: reports/track1_dataset_audit/{NH_ROLL_EVENTS.csv, NH_ROLL_RULES.csv, NH_VOLUME_DEFINITION.csv}
         artifacts/track1_dataset/quality/{roll_audit.json, roll_sessions.parquet}
No NH calls, no LLM calls.
"""
from __future__ import annotations

import json
from collections import Counter

import numpy as np
import pandas as pd

from futures_alpha_graph.settings import ARTIFACTS, PKG, now_kst_iso, read_json, write_json
from futures_alpha_graph.track1 import roll_calendar as rc

T1 = ARTIFACTS / "track1_dataset"
RAWC = T1 / "raw" / "nh_connected" / "overseas"
MC = T1 / "raw" / "external" / "massive_contracts"
REP = PKG / "reports" / "track1_dataset_audit"
CFG2 = read_json(PKG / "configs" / "track1_phase2.json")
G1_START, G1_END = pd.Timestamp("2024-12-02"), pd.Timestamp("2026-11-27")
HIST_START, HIST_END = "2011-01-03", "2026-11-27"


def catalog() -> pd.DataFrame:
    c = pd.read_parquet(T1 / "contract_master" / "nh_product_catalog.parquet")
    return c[c.market == "overseas"].set_index("code")


def nh_series(code: str) -> pd.DataFrame:
    f = RAWC / f"{code}.parquet"
    if not f.exists():
        return pd.DataFrame()
    d = pd.read_parquet(f)
    d["date"] = pd.to_datetime(d["date"]).dt.normalize()
    return d[d.date <= G1_END].set_index("date").sort_index()


def label(prod: str, month_code: str, year: int) -> str:
    return f"{prod}{month_code}{str(year)[-2:]}"


def massive_frames(prod: str) -> dict[str, pd.DataFrame]:
    out = {}
    for f in sorted(MC.glob(f"{prod}*.json")):
        d = json.loads(f.read_text(encoding="utf-8"))
        t = d.get("ticker", "")
        if not t.startswith(prod) or len(t) != len(prod) + 2 or not d.get("results"):
            continue
        r = pd.DataFrame(d["results"])
        r["date"] = pd.to_datetime(r["session_end_date"])
        out[label(prod, t[-2], 2020 + int(t[-1]))] = r.set_index("date").sort_index()
    return out


def nh_contract_frames(prod: str) -> dict[str, pd.DataFrame]:
    from futures_alpha_graph.data import daily_panel as dp
    from futures_alpha_graph.data import nh_bars
    meta = read_json(dp.DATA / "daily_all_meta.json", {}).get("contracts", {})
    out = {}
    for s, m in meta.items():
        if m.get("product") != prod or not m.get("rows"):
            continue
        b = nh_bars.load_bars("daily_all", s)
        if b is None or b.empty or len(s) != len(prod) + 3:
            continue
        b["date"] = pd.to_datetime(b["date"]).dt.normalize()
        out[s] = b.set_index("date").sort_index()
    return out


def scale_factor(nh_close: pd.Series, other: pd.DataFrame) -> float:
    """Power-of-ten factor that puts the other source on the NH price scale (e.g. 6J 0.0065 vs 65.0)."""
    r = other.reindex(nh_close.index).rdiv(nh_close, axis=0).replace([np.inf, -np.inf], np.nan).stack().dropna()
    if r.empty:
        return 1.0
    return float(10 ** np.round(np.log10(r.median())))


def match_days(nh: pd.DataFrame, px: pd.DataFrame, tol: float, sched: pd.DataFrame, persist: int = 3) -> pd.Series:
    """Per NH date, the contract whose price equals the NH close within `tol`.

    Candidates are the 3 nearest contracts of the NH front cycle whose anchor is no more than 20 days in the past
    (a deferred month can coincidentally print the same price). Ties keep yesterday's contract, else the nearest.
    A switch to another contract counts only if that contract keeps matching for `persist` matched sessions."""
    anc = sched.set_index("contract")["anchor"]
    cols = [c for c in px.columns if c in anc.index]
    raw = {}
    for d, c in nh["close"].items():
        if d not in px.index:
            raw[d] = None
            continue
        nearest = anc[anc >= d - pd.Timedelta(days=20)].sort_values().index[:3]
        cand = [k for k in nearest if k in set(cols)]
        row = px.loc[d]
        raw[d] = [k for k in cand if pd.notna(row[k]) and abs(row[k] - c) <= tol]
    days = list(raw)
    out, cur = {}, None
    for i, d in enumerate(days):
        hits = raw[d]
        if not hits:
            out[d] = None
            continue
        if cur in hits:
            out[d] = cur
            continue
        new = hits[0]
        ahead = [raw[x] for x in days[i:i + persist * 2] if raw[x]]
        if cur is None or sum(new in h for h in ahead[:persist]) >= min(persist, len(ahead)):
            cur = new
            out[d] = cur
        else:
            out[d] = None
    return pd.Series(out, dtype=object)


def events_from_matches(m: pd.Series, px: pd.DataFrame, source: str, prod: str) -> list[dict]:
    """A roll event is the first session on a new contract. For G2 an entry into the first observed contract also
    counts when that contract already had prices the session before (so the previous contract was another one)."""
    ev, last, last_date = [], None, None
    s = m.dropna()
    for d, c in s.items():
        if c != last:
            if last is not None:
                ev.append({"product": prod, "source": source, "from": last, "to": c, "roll_session": d,
                           "last_session_on_from": last_date})
            elif source == "G2_NH_PER_CONTRACT":
                prev_days = px.index[px.index < d]
                if len(prev_days) and pd.notna(px[c].reindex([prev_days[-1]]).iloc[0]) and m.index.get_loc(d) > 0:
                    ev.append({"product": prod, "source": source, "from": None, "to": c, "roll_session": d,
                               "last_session_on_from": m.index[m.index.get_loc(d) - 1]})
            last = c
        last_date = d
    return ev


def k_of(event: dict, sched: pd.DataFrame, sessions: pd.DatetimeIndex) -> int | None:
    """Sessions between the roll session and the expiring contract's anchor (anchor index - roll index)."""
    to = event["to"]
    i = sched.index[sched.contract == to]
    if not len(i):
        return None
    j = sched.index.get_loc(i[0])
    if j == 0:
        return None
    a = sched.iloc[j - 1].anchor
    cal = rc._cal(sessions, pd.Timestamp(HIST_END))
    return int(cal.searchsorted(a) - cal.searchsorted(event["roll_session"]))


def audit_product(prod: str, cat: pd.DataFrame) -> dict:
    nh = nh_series(prod)
    rec = {"product": prod, "rule": rc.RULES.get(prod, (None,))[0], "events": [], "volume": None, "settlement": None}
    if nh.empty or prod not in rc.RULES:
        rec["status"] = "NO_RULE" if prod not in rc.RULES else "NO_NH_DATA"
        return rec
    tick = float(cat.loc[prod, "tick_size"]) if prod in cat.index and pd.notna(cat.loc[prod, "tick_size"]) else np.nan
    sched = rc.contract_schedule(prod, nh.index, HIST_START, HIST_END)
    # ---- G1 Massive
    mf = massive_frames(prod)
    if mf:
        w = nh[(nh.index >= G1_START) & (nh.index <= G1_END)]
        S = pd.DataFrame({k: v["settlement_price"] for k, v in mf.items()})
        V = pd.DataFrame({k: v["volume"] for k, v in mf.items()})
        sc = scale_factor(w["close"], S)
        S = S * sc
        tol = (tick if np.isfinite(tick) else w["close"].median() * 1e-4) * 0.51
        m = match_days(w, S, tol, sched)
        ev = events_from_matches(m, S, "G1_MASSIVE", prod)
        roll_days = {e["roll_session"] for e in ev}
        no_ref = [d for d in w.index if d not in S.index or not S.loc[d].notna().any()]
        nonroll = [d for d in w.index if d not in roll_days and d not in set(no_ref)]
        matched = m.reindex(nonroll).notna()
        rec["settlement"] = {"overlap_days": int(len(w)), "non_roll_days": int(len(nonroll)),
                             "nh_rows_without_massive_session": int(len(no_ref)),
                             "no_reference_dates": [str(d.date()) for d in no_ref][:12],
                             "matched_share_non_roll": round(float(matched.mean()), 4),
                             "tolerance": tol, "scale_applied": sc,
                             "unmatched_dates": [str(d.date()) for d in matched.index[~matched]][:15]}
        # last session of each contract in Massive data = last trade date (contract expired inside the window)
        for e in ev:
            f = mf.get(e["from"])
            e["from_last_trade_massive"] = str(f.index.max().date()) if f is not None and f.index.max() < G1_END else None
            if f is not None and e["from_last_trade_massive"]:
                e["sessions_before_last_trade"] = int(((f.index > e["roll_session"]) | (f.index == e["roll_session"])).sum())
            fv, tv = V.get(e["from"]), V.get(e["to"])
            if fv is not None and tv is not None:
                cross = (tv > fv).reindex(w.index).astype("boolean").fillna(False).astype(bool)
                cross = cross[cross.index >= e["roll_session"] - pd.Timedelta(days=40)]
                first = cross[cross].index.min() if cross.any() else None
                e["volume_cross_session"] = str(first.date()) if first is not None and pd.notna(first) else None
                if first is not None and pd.notna(first):
                    e["roll_minus_cross_sessions"] = int(w.index.get_loc(e["roll_session"]) - w.index.get_loc(first))
            # contamination: NH log return on the roll session vs the new contract's own settlement return
            prev = w.index[w.index.get_loc(e["roll_session"]) - 1]
            nh_r = np.log(w.loc[e["roll_session"], "close"] / w.loc[prev, "close"])
            to_r = np.log(S.loc[e["roll_session"], e["to"]] / S.loc[prev, e["to"]]) if prev in S.index else np.nan
            e["nh_logret_roll_day"], e["to_contract_logret"], e["roll_jump"] = float(nh_r), float(to_r), float(nh_r - to_r)
        rec["events"] += ev
        # volume definition on matched non-roll days
        rows = []
        for d in nonroll:
            c = m.get(d)
            if c is None or d not in V.index or not V.loc[d].notna().any():
                continue
            order = sorted([k for k in V.columns if pd.notna(V.loc[d, k])], key=lambda k: sched.set_index("contract").anchor.get(k, pd.Timestamp.max))
            nxt = order[order.index(c) + 1] if c in order and order.index(c) + 1 < len(order) else None
            rows.append({"nh": w.loc[d, "volume"], "front": V.loc[d, c], "front_next": V.loc[d, c] + (V.loc[d, nxt] if nxt else 0),
                         "all_fetched": V.loc[d].sum()})
        if rows:
            r = pd.DataFrame(rows)
            r = r[r.front > 0]
            q = {k: float((r.nh / r[k]).median()) for k in ("front", "front_next", "all_fetched")}
            iqr = {k: [float((r.nh / r[k]).quantile(.25)), float((r.nh / r[k]).quantile(.75))] for k in ("front", "front_next", "all_fetched")}
            best = min(q, key=lambda k: abs(np.log(q[k])))
            rec["volume"] = {"days": int(len(r)), "median_ratio": q, "iqr_ratio": iqr,
                             "closest": best, "classification": (
                                 "FRONT_CONTRACT" if abs(q["front"] - 1) <= 0.02 else
                                 "FRONT_PLUS_NEXT" if abs(q["front_next"] - 1) <= 0.02 else
                                 "ALL_MONTHS" if abs(q["all_fetched"] - 1) <= 0.03 else "OTHER")}
    # ---- G2 NH per-contract
    cf = nh_contract_frames(prod)
    if cf:
        C = pd.DataFrame({k: v["close"] for k, v in cf.items()})
        w2 = nh[nh.index >= C.index.min()]
        tol2 = (tick if np.isfinite(tick) else w2["close"].median() * 1e-4) * 0.51
        # Only the contract the series is on at the end can be identified reliably (the contracts it was on before
        # have expired and are not served). Walk back from the last session while the connected close equals that
        # contract's close; the run ends at 3 consecutive misses. The run start is the roll into the contract.
        anc = sched.set_index("contract")["anchor"]
        last_d = w2.index[-1]
        nearest = [k for k in anc[anc >= last_d - pd.Timedelta(days=20)].sort_values().index[:3] if k in C.columns]
        on = [k for k in nearest if pd.notna(C.loc[last_d, k]) and abs(C.loc[last_d, k] - w2.loc[last_d, "close"]) <= tol2] if last_d in C.index else []
        if on:
            cur = on[0]
            eq = (C[cur].reindex(w2.index) - w2["close"]).abs() <= tol2
            days, misses, start = list(w2.index), 0, None
            for d in reversed(days):
                if eq.get(d, False):
                    start, misses = d, 0
                else:
                    misses += 1
                    if misses >= 3:
                        break
            run = eq[(eq.index >= start)]
            prev_days = C.index[C.index < start]
            had_price_before = bool(len(prev_days) and pd.notna(C[cur].reindex([prev_days[-1]]).iloc[0]))
            if had_price_before and start != days[0]:
                i = days.index(start)
                rec["events"].append({"product": prod, "source": "G2_NH_PER_CONTRACT", "from": None, "to": cur,
                                      "roll_session": start, "last_session_on_from": days[i - 1]})
            rec["cross_endpoint"] = {"contract": cur, "run_start": str(start.date()), "run_days": int(len(run)),
                                     "matched_share": round(float(run.mean()), 4),
                                     "roll_into_contract_observed": had_price_before and start != days[0]}
    for e in rec["events"]:
        e["k"] = k_of(e, sched, nh.index)
    rec["status"] = "OK"
    return rec


def learn_and_validate(recs: list[dict]) -> tuple[pd.DataFrame, pd.DataFrame]:
    ev = pd.DataFrame([e for r in recs for e in r["events"]])
    if ev.empty:
        return ev, pd.DataFrame()
    ev["rule"] = ev["product"].map(lambda p: rc.RULES.get(p, (None,))[0])
    rows = []
    g1 = ev[(ev.source == "G1_MASSIVE") & ev.k.notna()]
    for prod, g in ev.groupby("product"):
        own_g1 = g1[g1["product"] == prod]
        fam_g1 = g1[(g1.rule == rc.RULES[prod][0]) & (g1["product"] != prod)]
        fam_any = ev[(ev.rule == rc.RULES[prod][0]) & (ev["product"] != prod) & ev.k.notna()]
        if len(own_g1):
            k = int(Counter(own_g1.k.astype(int)).most_common(1)[0][0]); basis = "own G1 events (mode)"
        elif len(fam_g1):
            k = int(Counter(fam_g1.k.astype(int)).most_common(1)[0][0]); basis = "same-rule G1 products (mode)"
        elif len(fam_any):
            k = int(Counter(fam_any.k.astype(int)).most_common(1)[0][0]); basis = "same-rule other products (mode)"
        else:
            k = int(Counter(g.k.dropna().astype(int)).most_common(1)[0][0]) if g.k.notna().any() else None
            basis = "own events only (in-sample)"
        # validation: leave-one-out on own G1; out-of-sample on G2 when k came from G1
        errs, oos = [], []
        for i, e in g.dropna(subset=["k"]).iterrows():
            if e.source == "G1_MASSIVE" and len(own_g1) > 1:
                rest = own_g1.drop(index=i, errors="ignore")
                kk = int(Counter(rest.k.astype(int)).most_common(1)[0][0])
                errs.append(int(e.k) - kk); oos.append(True)
            elif e.source == "G2_NH_PER_CONTRACT" and k is not None and basis != "own events only (in-sample)":
                errs.append(int(e.k) - k); oos.append(True)
            elif k is not None:
                errs.append(int(e.k) - k); oos.append(False)
        errs = np.array(errs)
        oos_n = int(sum(oos))
        within1 = float((np.abs(errs[np.array(oos, bool)]) <= 1).mean()) if oos_n else None
        exact = float((errs[np.array(oos, bool)] == 0).mean()) if oos_n else None
        status = ("VERIFIED" if oos_n and within1 is not None and within1 >= 0.95 else
                  "FAILED" if oos_n else "IN_SAMPLE_ONLY")
        rows.append({"product": prod, "rule": rc.RULES[prod][0], "cycle": rc.RULES[prod][1], "k": k, "k_basis": basis,
                     "events_total": int(len(g)), "events_g1": int((g.source == "G1_MASSIVE").sum()),
                     "events_g2": int((g.source == "G2_NH_PER_CONTRACT").sum()), "oos_events": oos_n,
                     "oos_exact_share": exact, "oos_within1_share": within1,
                     "k_values_seen": ",".join(str(int(x)) for x in sorted(g.k.dropna().unique())), "status": status})
    return ev, pd.DataFrame(rows)


def false_flags(prod: str, k: int, events: pd.DataFrame) -> dict:
    """Predicted roll sessions inside the G1 window that are not within +-1 session of an observed roll."""
    nh = nh_series(prod)
    if nh.empty or k is None:
        return {}
    pr = rc.predicted_rolls(prod, nh.index, k, HIST_START, HIST_END)
    w = pr[(pr.roll_session >= G1_START + pd.Timedelta(days=5)) & (pr.roll_session <= G1_END)]
    obs = pd.DatetimeIndex(events.loc[(events["product"] == prod) & (events.source == "G1_MASSIVE"), "roll_session"])
    if not len(obs):
        return {}
    cal = nh.index
    miss = 0
    for d in w.roll_session:
        i = cal.searchsorted(d)
        near = cal[max(i - 1, 0): i + 2]
        miss += int(not any(x in set(obs) for x in near))
    years = (G1_END - G1_START).days / 365.25
    return {"predicted_in_window": int(len(w)), "false_predictions": miss, "false_per_year": round(miss / years, 2)}


def main():
    cat = catalog()
    prods = [p for p in rc.RULES if (RAWC / f"{p}.parquet").exists()]
    recs = [audit_product(p, cat) for p in prods]
    ev, rules = learn_and_validate(recs)
    if not rules.empty:
        ff = {r["product"]: false_flags(r["product"], r["k"], ev) for _, r in rules.iterrows()}
        rules["false_per_year_g1"] = rules["product"].map(lambda p: ff.get(p, {}).get("false_per_year"))
        rules.loc[(rules.status == "VERIFIED") & (rules.false_per_year_g1.fillna(0) > 3), "status"] = "FAILED_FALSE_FLAGS"
    REP.mkdir(parents=True, exist_ok=True)
    evo = ev.copy()
    for c in ("roll_session", "last_session_on_from"):
        if c in evo:
            evo[c] = pd.to_datetime(evo[c]).dt.date.astype(str)
    # price-derived columns (from Massive personal-use bars) stay out of the committed CSV; medians are in roll_audit.json
    evo.drop(columns=[c for c in ("nh_logret_roll_day", "to_contract_logret", "roll_jump") if c in evo], errors="ignore")        .to_csv(REP / "NH_ROLL_EVENTS.csv", index=False, encoding="utf-8")
    rules.to_csv(REP / "NH_ROLL_RULES.csv", index=False, encoding="utf-8")
    vol = pd.DataFrame([{"product": r["product"], **{f"median_nh_over_{k}": v for k, v in r["volume"]["median_ratio"].items()},
                         "days": r["volume"]["days"], "classification": r["volume"]["classification"]}
                        for r in recs if r.get("volume")])
    vol.to_csv(REP / "NH_VOLUME_DEFINITION.csv", index=False, encoding="utf-8")
    # predicted roll sessions 2011-2026 for every product with a k (status kept with each row)
    rs = []
    for _, r in rules.iterrows():
        if r["k"] is None or pd.isna(r["k"]):
            continue
        nh = nh_series(r["product"])
        pr = rc.predicted_rolls(r["product"], nh.index, int(r["k"]), HIST_START, HIST_END)
        pr = pr[(pr.roll_session >= pd.Timestamp(HIST_START)) & (pr.roll_session <= pd.Timestamp(HIST_END))]
        rs += [{"product": r["product"], "date": d, "from": a, "to": b, "status": r["status"]}
               for d, a, b in zip(pr.roll_session, pr["from"], pr["to"])]
    pd.DataFrame(rs).to_parquet(T1 / "quality" / "roll_sessions.parquet", index=False)
    g1 = ev[ev.source == "G1_MASSIVE"] if not ev.empty else ev
    settle = {r["product"]: r["settlement"] for r in recs if r.get("settlement")}
    xend = {r["product"]: r["cross_endpoint"] for r in recs if r.get("cross_endpoint")}
    i1 = float(np.mean([v["matched_share_non_roll"] for v in settle.values()])) if settle else None
    i1_min = min((v["matched_share_non_roll"] for v in settle.values()), default=None)
    ver = rules[rules.status == "VERIFIED"] if not rules.empty else rules
    oos = rules.dropna(subset=["oos_within1_share"]) if not rules.empty else rules
    pooled = None
    if not oos.empty:
        pooled = float((oos.oos_within1_share * oos.oos_events).sum() / oos.oos_events.sum())
    i4_min = min((v["matched_share"] for v in xend.values()), default=None)
    i4_days = sum(v["run_days"] for v in xend.values())
    i4_pooled = (sum(v["matched_share"] * v["run_days"] for v in xend.values()) / i4_days) if i4_days else None
    summary = {
        "generated_at": now_kst_iso(), "products_audited": len(prods),
        "g1_products": sorted({e["product"] for r in recs for e in r["events"] if e["source"] == "G1_MASSIVE"}),
        "g1_events": int(len(g1)), "g2_events": int((ev.source == "G2_NH_PER_CONTRACT").sum()) if not ev.empty else 0,
        "I1_settlement": {"mean_matched_share_non_roll": i1, "min_matched_share_non_roll": i1_min, "by_product": settle,
                          "pass": bool(i1_min is not None and i1_min >= 0.95)},
        "I2_roll": {"verified_products": sorted(ver["product"].tolist()) if not ver.empty else [],
                    "status_counts": rules.status.value_counts().to_dict() if not rules.empty else {},
                    "pooled_oos_within1": pooled,
                    "pass_rule": CFG2["integrity"]["I2_roll_identification"]},
        "I3_volume": vol.classification.value_counts().to_dict() if not vol.empty else {},
        "I4_cross_endpoint": {"min_matched_share": i4_min, "pooled_matched_share": i4_pooled, "days": i4_days,
                              "products_below_0_99": sorted(k for k, v in xend.items() if v["matched_share"] < 0.99),
                              "by_product": xend, "pass": bool(i4_pooled is not None and i4_pooled >= 0.99),
                              "rule": "pooled over products; products below 0.99 are additionally excluded from factor re-evaluation",
                              "note": "NH per-contract and connected endpoints were both fetched on 2026-11-29; this tests endpoint consistency, not revisions over time"},
        "roll_jump_g1": {"median_abs_logret": float(g1.roll_jump.abs().median()) if len(g1) and "roll_jump" in g1 else None,
                         "by_product_median_abs": g1.groupby("product").roll_jump.apply(lambda s: float(s.abs().median())).to_dict() if len(g1) and "roll_jump" in g1 else {}},
        "roll_vs_volume_cross_g1": g1["roll_minus_cross_sessions"].describe().to_dict() if "roll_minus_cross_sessions" in g1 and g1["roll_minus_cross_sessions"].notna().any() else {},
        "llm_calls": 0, "nh_calls": 0,
    }
    write_json(T1 / "quality" / "roll_audit.json", summary)
    print(json.dumps({k: summary[k] for k in ("g1_events", "g2_events")}, default=str),
          "I1", summary["I1_settlement"]["pass"], i1_min, "I4", summary["I4_cross_endpoint"]["pass"], i4_pooled, i4_min,
          "I2", summary["I2_roll"]["status_counts"], "pooled", pooled)


if __name__ == "__main__":
    main()
