"""Track 1 — matrices, charts and the summary numbers used by the Track 1 reports.

  python -m futures_alpha_graph.track1.report
Reads only Track 1 artifacts written by nh_probe / nh_collect / external_samples / dataset / quality / paper_spec.
"""
from __future__ import annotations

import csv
import hashlib
import json

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

from futures_alpha_graph.research import llm
from futures_alpha_graph.settings import ARTIFACTS, CONFIGS, PKG, now_kst_iso, read_json

T1 = ARTIFACTS / "track1_dataset"
REP = PKG / "reports" / "track1_dataset_audit"
FIG = REP / "charts"
plt.rcParams.update({"font.family": ["Malgun Gothic", "DejaVu Sans"], "axes.unicode_minus": False, "figure.dpi": 110})


def wcsv(name, rows):
    with (REP / name).open("w", newline="", encoding="utf-8") as fh:
        keys = []
        for r in rows:
            keys += [k for k in r if k not in keys]
        w = csv.DictWriter(fh, fieldnames=keys)
        w.writeheader()
        w.writerows(rows)


# ------------------------------------------------------------------------------------------------ field audit
def field_audit():
    rows = [
        {"market": "overseas", "api": "chart-daily", "mode": "listed contract (cidx_yn=0)", "fields": "ref_dt, open, high, low, close, rt, diff_rt, cum_trd_qty",
         "open_interest": "NO", "amount": "NO", "settlement": "close == settlement (verified vs Massive for continuous rows)", "currency_in_row": "NO (master)",
         "history": "from contract listing; expired contracts rejected (HTTP 400 ETR029 / EMG_001)", "pagination": "nxt_key, req_qty <= 9999",
         "date_range": "inq_strt_dt / inq_ed_dt", "evidence": "nh_probe + 618 cached responses"},
        {"market": "overseas", "api": "chart-daily", "mode": "connected (cidx_yn=1)", "fields": "same as listed",
         "open_interest": "NO", "amount": "NO", "settlement": "close == then-front contract settlement, unadjusted (2024-12..2025-03 checked)",
         "currency_in_row": "NO", "history": "CME products from 1997-2003; Eurex/HKEX/SGX/ICE products mostly from 2021-08; 119 of 146 overseas products returned data",
         "pagination": "single page (<= 9999 rows)", "date_range": "yes", "evidence": "nh_collect (all products)",
         "caveat": "OHLC degenerate before ~2021-10 (open == high or low on every row, close outside high-low on ~50%); closes before ~2011 smoothly distorted vs spot; contract id per row not given"},
        {"market": "overseas", "api": "chart-minute", "mode": "listed contract", "fields": "ref_dt, glb_biz_dt, exch_tm, OHLC, cum_trd_qty, cum_trd_amt",
         "open_interest": "NO", "amount": "cum_trd_amt present (minute only)", "settlement": "NO", "currency_in_row": "NO",
         "history": "recent months only (bars since 2026-07 collected)", "pagination": "nxt_key, 495 rows/page", "date_range": "yes", "evidence": "4,482 cached pages"},
        {"market": "domestic", "api": "chart-daily", "mode": "connected (cidx_yn=1, fut_cidx_exp_mod 0/1)", "fields": "ref_dt, OHLC, cum_trd_qty, opint, diff_rt",
         "open_interest": "YES (opint)", "amount": "NO", "settlement": "close (KRX); settlement price field not separate", "currency_in_row": "NO (KRW)",
         "history": "2021-12-27 .. today for all 313 domestic products (fixed start)", "pagination": "nxt_key", "date_range": "yes",
         "evidence": "nh_collect", "caveat": "exp_mod=1 changes values only up to 2022-12; single-stock series carry stale prices with zero volume from ~2025-12 until the next roll"},
        {"market": "domestic", "api": "chart-daily", "mode": "listed contract (cidx_yn=0)", "fields": "same", "open_interest": "YES", "amount": "NO",
         "settlement": "-", "currency_in_row": "NO", "history": "listed contract from listing; expired contracts return 0 rows (KOSPI200 2024-12, 2025-03, 2025-12, 2026-09)",
         "pagination": "nxt_key", "date_range": "yes", "evidence": "nh_probe"},
        {"market": "domestic", "api": "price-all-futures", "mode": "snapshot", "fields": "last, OHLC, opint, spt_pric, fact_bas, theo_bas, theo_pric, lst_trd_dt, exp_mon",
         "open_interest": "YES", "amount": "NO", "settlement": "-", "currency_in_row": "NO",
         "history": "current snapshot only (spot and basis NOT historical)", "pagination": "-", "date_range": "no", "evidence": "22 cached responses"},
        {"market": "both", "api": "product-detail / market-operations / master file", "mode": "reference", "fields": "multiplier, tick size/value, margin, currency, trading hours, settlement time",
         "open_interest": "-", "amount": "-", "settlement": "settlement time text", "currency_in_row": "YES", "history": "current only", "pagination": "-",
         "date_range": "-", "evidence": "universe build"},
    ]
    wcsv("NH_API_FIELD_AUDIT.csv", rows)


# ------------------------------------------------------------------------------------------------ providers
def providers():
    ext = read_json(T1 / "quality" / "external_samples.json", {})
    fr = ext.get("fred", {})
    ok = sorted(k for k, v in fr.items() if v.get("status") == "OK")
    rows = [
        {"provider": "NH REST (DEMO, read-only)", "type": "broker API", "nh_mapping": "native", "asset_classes": "all NH products",
         "n_underlyings": "119 overseas + 313 domestic connected series", "expired_contracts": "NO (overseas 400 ETR029; domestic 0 rows)",
         "leading_secondary": "leading only (connected); no historical secondary", "first_date": "1997 (CME, distorted before ~2011; OHLC valid from ~2021-10); domestic 2021-12-27",
         "ohlcv": "YES", "amount": "NO daily (minute cum_trd_amt only)", "spot": "domestic snapshot only", "settlement": "overseas close == settlement",
         "open_interest": "domestic only", "access": "REST API", "free": "YES (account holder)", "cost": "$0", "licence": "NH data; not redistributed",
         "sample_validated": "YES (all products collected; ES/ZN/CL/GC/6E/NG reconciled)"},
        {"provider": "FRED (St. Louis Fed)", "type": "public", "nh_mapping": "spot/reference for FX, WTI, Brent, Henry Hub, NASDAQ-100, S&P 500 (10y), Treasury yields",
         "asset_classes": "FX, energy spot, equity index levels, rates", "n_underlyings": f"{len(ok)} series downloaded", "expired_contracts": "n/a",
         "leading_secondary": "n/a", "first_date": "1971-1999 (series dependent); SP500 only last 10y", "ohlcv": "NO (single daily value)",
         "amount": "NO", "spot": "YES (subset)", "settlement": "NO", "open_interest": "NO", "access": "fredgraph CSV (no key) / API key",
         "free": "YES", "cost": "$0", "licence": "public domain for Fed/EIA/Treasury series; third-party series (S&P, NASDAQ) keep owner copyright; LBMA gold removed (404)",
         "sample_validated": f"YES ({', '.join(ok)})"},
        {"provider": "EIA", "type": "public (US gov)", "nh_mapping": "WTI, Brent, Henry Hub, products spot", "asset_classes": "energy",
         "n_underlyings": "energy spot series", "expired_contracts": "EIA also publishes NYMEX front-month settlement series (contract 1-4)", "leading_secondary": "contract 1-4 settlement (energy only)",
         "first_date": "1983-1997", "ohlcv": "NO", "amount": "NO", "spot": "YES", "settlement": "contract 1-4 settle (energy)", "open_interest": "NO",
         "access": "XLS download / API (key)", "free": "YES", "cost": "$0", "licence": "public domain", "sample_validated": "download reachable (HTTP 200, RWTCd.xls); FRED mirror used"},
        {"provider": "ECB / US Treasury", "type": "public", "nh_mapping": "EUR reference rates; Treasury yield curve (for rates futures carry)",
         "asset_classes": "FX, rates", "n_underlyings": "-", "expired_contracts": "n/a", "leading_secondary": "n/a", "first_date": "1999 / 1990",
         "ohlcv": "NO", "amount": "NO", "spot": "reference only", "settlement": "NO", "open_interest": "NO", "access": "CSV API", "free": "YES",
         "cost": "$0", "licence": "public", "sample_validated": "reachable (HTTP 200)"},
        {"provider": "Massive Futures Basic (user's existing $0 key)", "type": "commercial, free tier", "nh_mapping": "CME group contracts by ticker",
         "asset_classes": "CME, CBOT, NYMEX, COMEX futures", "n_underlyings": "CME group products", "expired_contracts": "YES but only back to 2024-12-02 on this plan",
         "leading_secondary": "all listed contracts -> both can be built (2y)", "first_date": "2024-12-02 (2-year window)", "ohlcv": "YES (1session)",
         "amount": "YES (dollar_volume)", "spot": "NO", "settlement": "YES (settlement_price)", "open_interest": "not in session aggs",
         "access": "REST, 5 requests/min", "free": "YES (Basic)", "cost": "$0 (paid tiers for longer history: price not captured from static pricing page)",
         "licence": "individual / personal use; no redistribution", "sample_validated": "YES (ESH5, ZNH5, CLF5, CLG5, GCG5, 6EH5, NGF5)"},
        {"provider": "Databento (GLBX.MDP3 etc.)", "type": "commercial, usage-based", "nh_mapping": "CME, ICE, Eurex venues by raw symbol",
         "asset_classes": "CME group; other venues by dataset", "n_underlyings": "all CME futures", "expired_contracts": "YES (dataset history)",
         "leading_secondary": "all contracts; continuous symbology by volume/OI/calendar", "first_date": "dataset dependent (not verified here)",
         "ohlcv": "YES (ohlcv-1d)", "amount": "derivable from trades", "spot": "NO", "settlement": "statistics schema (not verified here)",
         "open_interest": "statistics schema (not verified here)", "access": "API (key required)", "free": "$125 free credit for new users (dataset page, fetched 2026-11-29)",
         "cost": "UNKNOWN until metadata.get_cost with an account (pricing page is rendered client-side)", "licence": "per-licence terms; research use, redistribution restricted",
         "sample_validated": "NO (no account; not created per rules)"},
        {"provider": "Nasdaq Data Link (CHRIS continuous futures)", "type": "commercial / legacy free", "nh_mapping": "CME/ICE continuous",
         "asset_classes": "-", "n_underlyings": "-", "expired_contracts": "-", "leading_secondary": "legacy CHRIS had front/second continuous",
         "first_date": "-", "ohlcv": "-", "amount": "-", "spot": "-", "settlement": "-", "open_interest": "-", "access": "API",
         "free": "NO (HTTP 403 without key; CHRIS discontinued)", "cost": "UNKNOWN", "licence": "-", "sample_validated": "FAILED (HTTP 403)"},
        {"provider": "KRX Data / KRX Open API", "type": "exchange (KR)", "nh_mapping": "KOSPI200/KOSDAQ150 index spot, KTB, stock futures, historical contracts",
         "asset_classes": "domestic", "n_underlyings": "-", "expired_contracts": "YES on the KRX site (by contract)", "leading_secondary": "by contract",
         "first_date": "decades", "ohlcv": "YES", "amount": "YES (거래대금)", "spot": "YES (index levels)", "settlement": "YES", "open_interest": "YES",
         "access": "web download (OTP form) / Open API with registration key", "free": "YES (registration)", "cost": "$0",
         "licence": "KRX terms: non-commercial use, redistribution restricted", "sample_validated": "NOT ATTEMPTED (needs user registration / key)"},
        {"provider": "CME DataMine, ICE Data, Eurex, JPX, HKEX, SGX historical", "type": "exchange (paid)", "nh_mapping": "native venues",
         "asset_classes": "own venue", "n_underlyings": "-", "expired_contracts": "YES", "leading_secondary": "by contract", "first_date": "decades",
         "ohlcv": "YES", "amount": "venue dependent", "spot": "NO", "settlement": "YES", "open_interest": "YES", "access": "paid download",
         "free": "NO", "cost": "UNKNOWN (quotes on request)", "licence": "restricted", "sample_validated": "NO"},
        {"provider": "Bloomberg / LSEG / Wind / Barchart", "type": "terminal / vendor (paid)", "nh_mapping": "all", "asset_classes": "all",
         "n_underlyings": "all", "expired_contracts": "YES", "leading_secondary": "YES (Wind is the paper's source)", "first_date": "decades",
         "ohlcv": "YES", "amount": "YES", "spot": "YES", "settlement": "YES", "open_interest": "YES", "access": "terminal / API",
         "free": "NO (university terminal access not confirmed)", "cost": "UNKNOWN (subscription)", "licence": "restricted", "sample_validated": "NO (no confirmed access)"},
    ]
    wcsv("DATA_PROVIDER_COMPARISON.csv", rows)
    wcsv("EXTERNAL_DATA_PROVIDER_MATRIX.csv", rows)
    return ok


# ------------------------------------------------------------------------------------------------ schema / variables
def schema_and_coverage(panel: pd.DataFrame, elig_rows: pd.DataFrame):
    def share(col):
        return round(float(elig_rows[col].notna().mean()), 3) if col in elig_rows else 0.0
    sp_fams = sorted(elig_rows.loc[elig_rows.spot_price.notna(), "underlying_id"].unique())
    rows = [
        ("futuresname", "EXACT", "EXACT", "EXACT", "NH product code", 1.0),
        ("date", "EXACT", "EXACT", "EXACT", "exchange business date", 1.0),
        ("open", "EXACT (from ~2021-10 overseas; 2021-12-27 domestic)", "same", "EXACT (contract level)", "degenerate before ~2021-10 overseas", share("open")),
        ("high", "EXACT (same regime)", "same", "EXACT", "", share("high")),
        ("low", "EXACT (same regime)", "same", "EXACT", "", share("low")),
        ("close", "EXACT (settlement; raw from ~2011)", "same", "EXACT", "overseas close == settlement", share("close")),
        ("volume", "EXACT (product level; CL/NG ~1.5x single contract)", "same", "EXACT (contract level)", "", share("volume")),
        ("amount", "UNAVAILABLE (proxy only)", "UNAVAILABLE (proxy only)", "DERIVED (Massive dollar_volume 2y / trades)", "proxy = volume x close x multiplier x FX", 0.0),
        ("return", "DERIVED (roll-day contamination UNKNOWN)", "same", "DERIVED (contract-level, roll known)", "", share("return")),
        ("spot_price", "UNAVAILABLE (domestic snapshot only)", f"PARTIAL ({len(sp_fams)} families: {', '.join(sp_fams)})", "PARTIAL (needs licensed metal/ag spot)", "", share("spot_price")),
        ("basis", "UNAVAILABLE", "PARTIAL (DERIVED where spot; Wind definition unverified)", "PARTIAL", "candidate Spot - Futures", share("basis")),
        ("futures_premium_discount", "UNAVAILABLE", "PARTIAL (DERIVED where spot)", "PARTIAL", "candidate (F - S)/S", share("futures_premium_discount")),
        ("open_interest (integrity)", "PARTIAL (domestic only)", "same", "EXACT (statistics schema)", "", share("open_interest")),
        ("settlement_price (integrity)", "EXACT overseas / UNKNOWN domestic", "same", "EXACT", "", share("settlement_price")),
        ("contract_id / expiry (integrity)", "UNAVAILABLE for connected rows", "same", "EXACT", "", 0.0),
        ("secondary contract (term structure)", "UNAVAILABLE historically (only currently listed months)", "same", "EXACT (all months)", "", 0.0),
    ]
    out = [{"paper_variable": a, "D1_NH_only": b, "D2_NH_plus_free": c, "D3_NH_plus_professional": d, "note": e,
            "coverage_share_eligible_rows_D2": f, "paper_has_it": "YES" if a.split(" ")[0] in
            ("futuresname", "date", "open", "high", "low", "close", "volume", "amount", "return", "spot_price", "basis", "futures_premium_discount") else "NO (integrity column)"}
           for a, b, c, d, e, f in rows]
    wcsv("PAPER_SCHEMA_MAPPING.csv", out)
    wcsv("VARIABLE_COVERAGE_MATRIX.csv", out)
    return out, sp_fams


def spot_mapping(panel):
    from futures_alpha_graph.track1.dataset import SPOT
    reg = read_json(T1 / "quality" / "nh_regimes.json")
    rows = []
    for p in reg["products"]:
        fam = p["underlying_id"]
        if fam in SPOT:
            sid, tr, meaning = SPOT[fam]
            rows.append({"market": p["market"], "code": p["code"], "underlying_id": fam, "spot_series": sid, "spot_meaning": meaning,
                         "status": p.get("spot_status"), "orientation": p.get("spot_orientation"), "price_scale": p.get("price_scale_vs_spot"),
                         "close_raw_from_year": p.get("close_raw_from_year"),
                         "economic_match": "same underlying; timing differs (spot assessment vs futures settlement)" if fam in ("WTI", "NATGAS", "BRENT") else
                         ("H.10 noon NY rate vs CME 2pm CT settlement; published next day" if len(fam) == 3 or fam == "USDKRW" else "index close vs futures settlement"),
                         "available_at": "business date + 1 day"})
    for fam, why in [("GOLD", "LBMA gold price removed from FRED (HTTP 404); LBMA data is licensed"), ("SILVER", "LBMA silver licensed"),
                     ("COPPER", "only monthly IMF series free (PCOPPUSDM); LME cash licensed"), ("ZC/ZS/ZW", "USDA cash bids weekly/regional; no single daily spot"),
                     ("RATES (ZN, ZB, FGBL...)", "no single deliverable spot price; cheapest-to-deliver bond needed"),
                     ("KOSPI200 / KOSDAQ150", "index levels on KRX Data (registration); NH gives only a snapshot spt_pric"),
                     ("Equity indices ex-US", "index levels licensed by index providers")]:
        rows.append({"underlying_id": fam, "status": "UNAVAILABLE_FREE", "spot_meaning": why})
    wcsv("SPOT_FUTURES_MAPPING.csv", rows)


def factor_recovery(sp_fams):
    deps = list(csv.DictReader(open(REP / "PAPER_FACTOR_DEPENDENCIES.csv", encoding="utf-8")))
    pilot = pd.read_csv(T1 / "quality" / "factor_pilot.csv")
    pil = {r.factor_id.split("-")[2] if r.factor_id.startswith("B1-") else r.factor_id: r for r in pilot.itertuples()}
    rows = []
    for d in deps:
        cls, prev = d["recovery_class"], d["previous_status"]
        pr = pil.get(d["abbr"])
        computed = pr is not None and pr.pilot_status == "COMPUTED"
        if cls == "ALREADY_COMPUTABLE":
            d1 = d2 = "COMPUTABLE (" + ("exact" if prev == "REPRODUCED" else "assumed details") + ")"
            d3 = d1
        elif cls == "NEEDS_MEASURED_AMOUNT":
            d1 = d2 = "PROXY (amount = volume x close x multiplier)"
            d3 = "COMPUTABLE with measured amount (Massive dollar_volume 2y / trades)"
        elif cls == "RESTORABLE_WITH_SPOT_BASIS":
            d1 = "VARIANT (spot/basis part removed)" if prev == "VARIANT" else "NOT COMPUTABLE (needs spot/basis)"
            d2 = f"PARTIAL: full formula only on {len(sp_fams)} families with free spot"
            d3 = "PARTIAL: more families only with licensed spot (metals, ags, rates have no single spot)"
            if "amount" in d["required_columns"]:
                d2 += "; amount still proxy"
        elif cls == "SPOT_NEEDED_AND_FORMULA_UNSPECIFIED":
            d1 = d2 = d3 = "NOT REPRODUCIBLE (formula not stated; spot also needed)"
        else:
            d1 = d2 = d3 = "NOT REPRODUCIBLE (formula not stated)"
        rows.append({"row_in_table_b1": d["row_in_table_b1"], "abbr": d["abbr"], "previous_status": prev, "recovery_class": cls,
                     "D1_NH_only": d1, "D2_NH_plus_free": d2, "D3_NH_plus_professional": d3,
                     "pilot_computed_on_track1_panel": bool(computed),
                     "pilot_finite_share": getattr(pr, "finite_share_of_present_rows", None) if computed else None,
                     "pilot_lookahead_test": getattr(pr, "lookahead_prefix_test", None) if computed else None,
                     "max_lookback_stated": d["max_lookback_days_stated"]})
    wcsv("FACTOR_RECOVERY_MATRIX.csv", rows)
    return rows


def research_execution(panel, counts):
    st = {s["code"]: s for s in read_json(ARTIFACTS / "universe" / "audit" / "universe_status.json")["products"]}
    cat = pd.read_parquet(T1 / "contract_master" / "nh_product_catalog.parquet")
    last = panel[(panel.date == panel.date.max())]
    lv = panel[panel.date >= panel.date.max() - pd.Timedelta(days=95)].groupby("instrument_id").volume.median()
    rows = []
    for _, c in cat[(cat.nh_connected_status == "OK") & (cat.asset_class != "SINGLE_STOCK")].iterrows():
        iid = f"{c.market}:{c.code}"
        s = st.get(c.code, {})
        research = iid in set(last.instrument_id) and lv.get(iid, 0) >= 100
        execut = bool(s.get("orderable_ok")) and bool(c.front_contract) and pd.notna(c.multiplier)
        rows.append({"instrument_id": iid, "underlying_id": c.underlying_id, "asset_class": c.asset_class, "size_class": c.size_class,
                     "research_universe_now": research, "median_volume_last_3m": float(lv.get(iid, 0) or 0),
                     "nh_orderable_qty_read": bool(s.get("orderable_ok")), "nh_execution_verified": False,
                     "nh_executable_universe": execut, "both": research and execut,
                     "note": "executable = orderable quantity read OK + front contract + multiplier known; no DEMO fill verified (EXECUTION_VERIFIED 0)"})
    wcsv("RESEARCH_EXECUTION_MAPPING.csv", rows)
    df = pd.DataFrame(rows)
    return {"research_series": int(df.research_universe_now.sum()), "research_underlyings": int(df[df.research_universe_now].underlying_id.nunique()),
            "executable_series": int(df.nh_executable_universe.sum()), "both_series": int(df.both.sum()),
            "both_underlyings": int(df[df.both].underlying_id.nunique())}


# ------------------------------------------------------------------------------------------------ charts
def charts(cc: pd.DataFrame, panel: pd.DataFrame, cov, rec_rows, ok_fred):
    FIG.mkdir(parents=True, exist_ok=True)
    # 1 period vs paper
    fig, ax = plt.subplots(figsize=(9, 3.2))
    bars = [("원 논문 (Wind, 중국)", "2010-01-04", "2024-10-31", "#8b96a8"), ("NH 해외 종가·거래량 (raw 정산가)", "2011-01-03", "2026-11-27", "#6ea8fe"),
            ("NH 해외 OHLCV 완전", "2021-10-06", "2026-11-27", "#4fbf8b"), ("NH 국내 연결 (OI 포함)", "2021-12-27", "2026-11-27", "#e3b55a"),
            ("Massive Basic 만기 월물", "2024-12-02", "2026-11-27", "#b48ead")]
    for i, (n, a, b, c) in enumerate(bars):
        ax.barh(i, (pd.Timestamp(b) - pd.Timestamp(a)).days / 365.25, left=pd.Timestamp(a).year + pd.Timestamp(a).dayofyear / 365.25, color=c)
        ax.text(pd.Timestamp(a).year + 0.1, i, f"{n}  {a[:4]}–{b[:4]}", va="center", fontsize=8)
    ax.set_yticks([]); ax.set_xlim(2009, 2027.5); ax.set_xticks(range(2010, 2028, 2)); ax.set_title("데이터 기간: 원 논문 대비")
    fig.tight_layout(); fig.savefig(FIG / "01_data_period_vs_paper.png"); plt.close(fig)
    # 2 yearly underlyings
    y = cc.assign(year=pd.to_datetime(cc.date).dt.year).groupby(["variant", "year"]).n_underlyings_eligible.median().unstack(0)
    fig, ax = plt.subplots(figsize=(9, 3.6))
    for v, c in [("PAPER_LISTING_UPPER_BOUND", "#8b96a8"), ("D1_OV_CLOSE", "#6ea8fe"), ("D1_OV_FULL", "#4fbf8b"), ("D1_OVKR_FULL", "#e3b55a")]:
        if v in y:
            yy = y[v][y[v] > 0]                       # years with no eligible day (warm-up) are omitted
            ax.plot(yy.index, yy, marker="o", label=v, color=c)
    ax.axhline(40, ls="--", color="#e5697b", lw=1); ax.text(2010.2, 41, "최소 목표 40", color="#e5697b", fontsize=8)
    ax.set_title("연도별 일별 독립 기초자산 수 (중앙값, 시점별 편입)"); ax.legend(fontsize=7); ax.set_xlim(2009.5, 2026.5)
    fig.tight_layout(); fig.savefig(FIG / "02_yearly_underlyings.png"); plt.close(fig)
    # 3 variable coverage
    fig, ax = plt.subplots(figsize=(8, 3.6))
    lab = [r["paper_variable"].split(" ")[0] for r in cov][:12]
    vals = [r["coverage_share_eligible_rows_D2"] for r in cov][:12]
    ax.barh(lab, vals, color=["#4fbf8b" if v > 0.9 else "#e3b55a" if v > 0 else "#e5697b" for v in vals])
    ax.set_xlim(0, 1); ax.set_title("원 논문 변수 확보율 (D2, 편입 행 기준)"); ax.invert_yaxis()
    fig.tight_layout(); fig.savefig(FIG / "03_variable_coverage.png"); plt.close(fig)
    # 4 heatmap
    nonstk = panel[panel.asset_class != "SINGLE_STOCK"]
    h = nonstk.assign(year=nonstk.date.dt.year, ok=(nonstk.quality_status == "OK") & (nonstk.volume > 0)).groupby(["instrument_id", "year"]).ok.sum().unstack(fill_value=0)
    h = h.loc[h.sum(axis=1).sort_values(ascending=False).index[:90]].clip(upper=252) / 252
    fig, ax = plt.subplots(figsize=(10, 9))
    ax.imshow(h.to_numpy(), aspect="auto", cmap="viridis", vmin=0, vmax=1)
    ax.set_yticks(range(len(h))); ax.set_yticklabels([i.split(":")[1] for i in h.index], fontsize=5)
    ax.set_xticks(range(len(h.columns))); ax.set_xticklabels(h.columns, fontsize=6, rotation=90)
    ax.set_title("상품별 연간 유효 일수 (NH 연결 일봉, 상위 90개; 2011 이전은 왜곡 구간)")
    fig.tight_layout(); fig.savefig(FIG / "04_product_period_heatmap.png"); plt.close(fig)
    # 5 leading/secondary
    fig, ax = plt.subplots(figsize=(7, 3))
    ax.bar(["원 논문 주력", "원 논문 차주력", "NH 주력(연결)", "NH 차주력(과거)", "Massive 2년 (주력+차주력)"],
           [52, 52, int(cc[cc.variant == "D1_OVKR_FULL"].n_underlyings_eligible.max()), 0, 7],
           color=["#8b96a8", "#8b96a8", "#4fbf8b", "#e5697b", "#b48ead"])
    ax.set_title("주력·차주력 구성 가능 상품 수 (Massive는 표본 검증한 7개 계약군)"); ax.tick_params(axis="x", labelsize=7)
    fig.tight_layout(); fig.savefig(FIG / "05_leading_secondary.png"); plt.close(fig)
    # 6 supplement effect
    rr = pd.DataFrame(rec_rows)
    comp = lambda col: int(rr[col].str.startswith("COMPUTABLE").sum())
    part = lambda col: int(rr[col].str.startswith(("PARTIAL", "PROXY", "VARIANT")).sum())
    fig, ax = plt.subplots(figsize=(7, 3.2))
    xs = ["D1 NH-only", "D2 NH+무료", "D3 NH+전문"]
    c1 = [comp("D1_NH_only"), comp("D2_NH_plus_free"), comp("D3_NH_plus_professional")]
    c2 = [part("D1_NH_only"), part("D2_NH_plus_free"), part("D3_NH_plus_professional")]
    ax.bar(xs, c1, color="#4fbf8b", label="계산 가능"); ax.bar(xs, c2, bottom=c1, color="#e3b55a", label="부분/대리/변형")
    ax.set_ylim(0, 40); ax.set_title("공급원별 논문 팩터 40개 복원 효과"); ax.legend(fontsize=8)
    fig.tight_layout(); fig.savefig(FIG / "06_source_supplement_effect.png"); plt.close(fig)
    # 7 factor recovery
    fig, ax = plt.subplots(figsize=(10, 3.4))
    cats = rr["recovery_class"].value_counts()
    ax.bar(cats.index, cats.values, color="#6ea8fe"); ax.set_title("Table B1 40개 팩터 복원 분류"); ax.tick_params(axis="x", labelsize=7, rotation=15)
    fig.tight_layout(); fig.savefig(FIG / "07_factor_recovery.png"); plt.close(fig)
    # 8 cost vs suitability
    fig, ax = plt.subplots(figsize=(7, 4))
    pts = [("NH-only", 0, 2), ("FRED/EIA 보완", 0, 2.5), ("Massive Basic", 0, 3), ("KRX Data", 0, 3), ("Databento", 150, 4.2),
           ("거래소 공식 역사", 400, 4.5), ("Bloomberg/LSEG/Wind", 1000, 5)]
    for n, x, s in pts:
        ax.scatter(x, s, s=60); ax.annotate(n, (x, s), fontsize=8, xytext=(4, 4), textcoords="offset points")
    ax.set_xlabel("확보 비용 (상대 척도; 0 = 무료, 정확한 금액은 대부분 UNKNOWN)"); ax.set_ylabel("논문 데이터 적합도 (정성, 1–5)")
    ax.set_title("데이터 확보 비용 대비 연구 적합성 (정성 평가)")
    fig.tight_layout(); fig.savefig(FIG / "08_cost_vs_suitability.png"); plt.close(fig)


def main():
    REP.mkdir(parents=True, exist_ok=True)
    panel = pd.read_parquet(T1 / "panel" / "track1_panel_nh_d1d2.parquet")
    cc = pd.read_csv(REP / "DAILY_CROSS_SECTION_COUNTS.csv")
    field_audit()
    ok_fred = providers()
    elig_rows = panel[(panel.asset_class != "SINGLE_STOCK") & ((panel.market == "domestic") | (panel.ohlc_regime == "FULL"))
                      & (panel.quality_status == "OK") & (panel.volume > 0)]
    cov, sp_fams = schema_and_coverage(panel, elig_rows)
    spot_mapping(panel)
    rec = factor_recovery(sp_fams)
    rx = research_execution(panel, cc)
    charts(cc, panel, cov, rec, ok_fred)
    # continuous / spot folders (git-ignored data)
    nonstk = panel[panel.asset_class != "SINGLE_STOCK"]
    nonstk.pivot_table(index="date", columns="instrument_id", values="close").to_parquet(T1 / "continuous" / "nh_leading_unadjusted_close.parquet")
    nonstk.pivot_table(index="date", columns="instrument_id", values="volume").to_parquet(T1 / "continuous" / "nh_leading_volume.parquet")
    panel.loc[panel.spot_price.notna(), ["instrument_id", "underlying_id", "date", "spot_price", "spot_available_at", "close", "basis",
                                         "futures_premium_discount"]].to_parquet(T1 / "spot" / "spot_basis_panel.parquet", index=False)
    v = cc[cc.variant != "PAPER_LISTING_UPPER_BOUND"]
    summ = {}
    for name, g in cc.groupby("variant"):
        g = g[g.n_underlyings_eligible > 0]
        summ[name] = {"first_date_with_any": str(g.date.min()) if len(g) else None, "days": int(len(g)),
                      "median_underlyings": float(g.n_underlyings_eligible.median()) if len(g) else 0,
                      "median_series": float(g.n_series_eligible.median()) if len(g) else 0,
                      "p10_underlyings": float(g.n_underlyings_eligible.quantile(0.1)) if len(g) else 0,
                      "max_underlyings": int(g.n_underlyings_eligible.max()) if len(g) else 0,
                      "total_valid_obs": int(g.n_series_eligible.sum())}
    out = {"generated_at": now_kst_iso(), "variants": summ, "research_execution": rx, "spot_families": sp_fams,
           "factor_recovery_counts": {k: pd.DataFrame(rec)[k].map(lambda s: s.split(" ")[0].split(":")[0]).value_counts().to_dict()
                                      for k in ("D1_NH_only", "D2_NH_plus_free", "D3_NH_plus_professional")},
           "llm_spent_usd": round(llm.spent_usd(), 4), "llm_new_calls_track1": 0, "nh_orders": 0, "payments": 0}
    (T1 / "quality" / "track1_summary.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    man = {"generated_at": now_kst_iso(), "version": "track1-v1", "config_sha256": hashlib.sha256((CONFIGS / "track1_dataset.json").read_bytes()).hexdigest(),
           "committed": [], "not_committed_data": []}
    for f in sorted(T1.rglob("*")):
        if f.is_file():
            rec_ = {"path": f.relative_to(PKG).as_posix(), "bytes": f.stat().st_size, "sha256": hashlib.sha256(f.read_bytes()).hexdigest()}
            man["not_committed_data"].append(rec_)
    for f in sorted(REP.rglob("*")):
        if f.is_file() and f.name != "DATASET_MANIFEST.json":
            man["committed"].append({"path": f.relative_to(PKG).as_posix(), "bytes": f.stat().st_size,
                                     "sha256": hashlib.sha256(f.read_bytes()).hexdigest()})
    man["recollect"] = ["python -m futures_alpha_graph.track1.nh_probe", "python -m futures_alpha_graph.track1.nh_collect",
                        "python -m futures_alpha_graph.track1.external_samples", "python -m futures_alpha_graph.track1.paper_spec",
                        "python -m futures_alpha_graph.track1.dataset", "python -m futures_alpha_graph.track1.quality",
                        "python -m futures_alpha_graph.track1.report"]
    man["schema"] = list(panel.columns)
    (REP / "DATASET_MANIFEST.json").write_text(json.dumps(man, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(out, ensure_ascii=False, indent=1)[:3000])


if __name__ == "__main__":
    main()
