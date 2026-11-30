"""China replication — China -> US commodity product mapping and US data feasibility facts (no backtest; Stage 2 is gated).

  python -m futures_alpha_graph.research.china_replication.us_mapping

Economic correspondence only (quality, delivery location and market structure differ; nothing is called 'the same product').
NH availability is read from the existing read-only catalog reports/track1_dataset_audit/NH_UNIVERSE_CATALOG.parquet
(2026-11-29; no new NH call) and the verified-roll / OHLC-validity audit NH_HISTORY_COVERAGE.csv.
Output: reports/china_replication/CHINA_US_PRODUCT_MAPPING.csv, artifacts/china_replication/us_feasibility.json
"""
from __future__ import annotations

import pandas as pd

from futures_alpha_graph.research.china_replication.panel import A1
from futures_alpha_graph.settings import ARTIFACTS, PKG, now_kst_iso, write_json

REP = PKG / "reports" / "china_replication"
AUD = PKG / "reports" / "track1_dataset_audit"

# variety -> (relation, US codes, note). relation: CLOSE = same commodity, different grade / delivery;
# PROXY = related commodity; NONE = no US listed counterpart on NH.
MAP = {
    "SC": ("CLOSE", "CL;MCL;QM", "Shanghai medium-sour crude (INE) vs WTI light-sweet (Cushing)"),
    "AU": ("CLOSE", "GC;MGC", "SHFE gold (CNY/g, 99.95%) vs COMEX gold (USD/oz)"),
    "AG": ("CLOSE", "SI;MSI", "SHFE silver vs COMEX silver"),
    "CU": ("CLOSE", "HG;MHG", "SHFE copper cathode vs COMEX copper"),
    "C": ("CLOSE", "ZC", "DCE yellow corn (northeast China) vs CBOT corn"),
    "A": ("CLOSE", "ZS", "DCE No.1 soybean (non-GMO, domestic) vs CBOT soybeans"),
    "B": ("CLOSE", "ZS", "DCE No.2 soybean (imported, GMO) vs CBOT soybeans"),
    "M": ("CLOSE", "ZM", "DCE soybean meal vs CBOT soybean meal"),
    "Y": ("CLOSE", "ZL", "DCE soybean oil vs CBOT soybean oil"),
    "LH": ("CLOSE", "HE", "DCE live hog vs CME lean hog"),
    "OI": ("PROXY", "ZL", "CZCE rapeseed oil; nearest NH product soybean oil"),
    "RM": ("PROXY", "ZM", "CZCE rapeseed meal; nearest NH product soybean meal"),
    "CS": ("PROXY", "ZC", "DCE corn starch; corn input"),
    "P": ("PROXY", "ZL", "DCE palm oil; Bursa palm oil is not on NH"),
    "LU": ("PROXY", "HO", "INE low-sulphur fuel oil; nearest NH product heating oil"),
    "BU": ("PROXY", "CL", "SHFE bitumen; crude-linked"),
    "AL": ("NONE", "", "LME aluminium listed on NH but order quantity not readable via API; CME aluminium not on NH"),
    "NI": ("NONE", "", "LME nickel: NH order quantity not readable via API"),
    "PB": ("NONE", "", "LME lead: NH order quantity not readable via API"),
    "SN": ("NONE", "", "LME tin: NH order quantity not readable via API"),
    "ZN": ("NONE", "", "LME zinc: NH order quantity not readable via API"),
    "CF": ("NONE", "", "ICE cotton No.2 not in the NH overseas catalog"),
    "SR": ("NONE", "", "ICE sugar No.11 not in the NH overseas catalog"),
    "I": ("NONE", "", "SGX / CME iron ore not in the NH catalog"),
    "HC": ("NONE", "", "CME HRC steel not in the NH catalog"),
}
for v in ("IF", "IC", "IH", "IM"):
    MAP[v] = ("NONE", "", "Chinese equity index; outside the commodity transfer scope")
US_ONLY = {"NG": "natural gas", "RB": "RBOB gasoline", "HO": "heating oil", "PL": "platinum", "PA": "palladium", "ZW": "SRW wheat",
           "KW": "HRW wheat", "ZO": "oats", "ZR": "rough rice", "LE": "live cattle", "GF": "feeder cattle"}


def main():
    cat = pd.read_parquet(AUD / "NH_UNIVERSE_CATALOG.parquet")
    cat = cat[cat.market == "overseas"].set_index("code")
    cov = pd.read_csv(AUD / "NH_HISTORY_COVERAGE.csv")
    cov = cov[cov.market == "overseas"].set_index("code")
    rows = []
    for _, r in A1.iterrows():
        rel, codes, note = MAP.get(r.variety, ("NONE", "", "no US-listed counterpart on NH"))
        cs = [c for c in codes.split(";") if c]
        rows.append({"cn_product": r["product"], "cn_variety": r.variety, "cn_exchange": r.exch, "asset_class": r.asset_class, "relation": rel,
                     "us_codes": codes, "note": note,
                     "nh_orderable": ";".join(f"{c}:{bool(cat.loc[c, 'orderable_qty_read'])}" for c in cs if c in cat.index),
                     "nh_connected_first": ";".join(f"{c}:{cat.loc[c, 'nh_first']}" for c in cs if c in cat.index),
                     "nh_ohlc_valid_from": ";".join(f"{c}:{cov.loc[c, 'ohlc_valid_from']}" for c in cs if c in cov.index),
                     "nh_close_raw_from_year": ";".join(f"{c}:{cov.loc[c, 'close_raw_from_year']}" for c in cs if c in cov.index and cov.loc[c, "close_raw_from_year"] == cov.loc[c, "close_raw_from_year"])})
    for c, name in US_ONLY.items():
        rows.append({"cn_product": None, "cn_variety": None, "cn_exchange": None, "asset_class": cat.loc[c, "asset_class"] if c in cat.index else None,
                     "relation": "US_ONLY", "us_codes": c, "note": f"{name}: NH-tradable, no Chinese counterpart in Table A1",
                     "nh_orderable": f"{c}:{bool(cat.loc[c, 'orderable_qty_read'])}" if c in cat.index else "",
                     "nh_connected_first": f"{c}:{cat.loc[c, 'nh_first']}" if c in cat.index else "",
                     "nh_ohlc_valid_from": f"{c}:{cov.loc[c, 'ohlc_valid_from']}" if c in cov.index else "", "nh_close_raw_from_year": ""})
    df = pd.DataFrame(rows)
    REP.mkdir(parents=True, exist_ok=True)
    df.to_csv(REP / "CHINA_US_PRODUCT_MAPPING.csv", index=False, encoding="utf-8")
    fams = {"WTI", "NATGAS", "RB", "HO", "GOLD", "SILVER", "PA", "PL", "COPPER", "ZC", "ZS", "ZM", "ZL", "ZW", "KW", "ZO", "ZR", "HE", "LE", "GF"}
    summ = {"generated_at": now_kst_iso(), "cn_products": int(len(A1)), "close_counterparts": int((df.relation == "CLOSE").sum()),
            "proxy_counterparts": int((df.relation == "PROXY").sum()), "no_counterpart": int((df.relation == "NONE").sum()),
            "us_only_nh_commodities": len(US_ONLY), "nh_commodity_exposures_one_per_family": len(fams),
            "data_facts": {
                "nh_connected_daily": "cidx_yn=1 continuous per root: OHLC valid only from ~2021-10 (degenerate before), close raw from 2011 for audited roots "
                                      "(back-adjusted before), no open interest, no traded value, no contract id; roll rule verified for 41 roots",
                "nh_expired_contracts": "not queryable (only currently listed contracts)",
                "massive": "per-contract settle / volume for 15 roots 2024-12-02..2026-11-27 (existing $0 personal key)",
                "databento": "public quote 2026-11-29: GLBX.MDP3 v.0+v.1 continuous 2011-2026 for 67 NH roots $13.56; all contracts $282; NOT purchased "
                             "(needs the user's account / key and approval)",
                "spot": "free: FRED / EIA (WTI, Henry Hub), USDA cash grains are partial; no free history for metals spot",
                "traded_value": "none from free sources -> the 6 amount factors cannot be computed"},
            "gate_us_data": "DATA NO-GO under the existing Track 1 criteria (no second contract, no OI, no amount, OHLC only 2021-10+); not lifted"}
    write_json(ARTIFACTS / "china_replication" / "us_feasibility.json", summ)
    print(summ)


if __name__ == "__main__":
    main()
