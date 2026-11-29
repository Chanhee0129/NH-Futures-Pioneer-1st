"""Track 1 Phase 1 — the paper's dataset and factor dependencies, read from the arXiv v1 HTML (Table A1, Table B1).

  python -m futures_alpha_graph.track1.paper_spec

Writes reports/track1_dataset_audit/PAPER_UNIVERSE_REFERENCE.csv and PAPER_FACTOR_DEPENDENCIES.csv.
The downloaded HTML is cached under artifacts/track1_dataset/raw/paper/ (git-ignored; not redistributed).
"""
from __future__ import annotations

import csv
import html
import re

import requests

from futures_alpha_graph.settings import ARTIFACTS, PKG, read_json

URL = "https://arxiv.org/html/2509.23609v1"
RAW = ARTIFACTS / "track1_dataset" / "raw" / "paper"
REP = PKG / "reports" / "track1_dataset_audit"

# Asset-class labels for the 52 Table A1 products (our classification; the paper gives names and codes only).
CLASS = {"CFE": "EQUITY_INDEX"}
NAME_CLASS = {
    "Apple": "AGRICULTURE", "Cotton": "AGRICULTURE", "Red Date": "AGRICULTURE", "Cotton Yarn": "AGRICULTURE",
    "Glass": "INDUSTRIAL_MATERIALS", "Methanol": "ENERGY_CHEMICALS", "Vegetable Oil": "AGRICULTURE",
    "Staple Fiber": "ENERGY_CHEMICALS", "Peanut": "AGRICULTURE", "Rapeseed Meal": "AGRICULTURE",
    "White Sugar": "AGRICULTURE", "PTA": "ENERGY_CHEMICALS", "Urea": "ENERGY_CHEMICALS", "Bean One": "AGRICULTURE",
    "Bean Two": "AGRICULTURE", "Cornstarch": "AGRICULTURE", "Corn": "AGRICULTURE", "Styrene": "ENERGY_CHEMICALS",
    "Ethylene Glycol": "ENERGY_CHEMICALS", "Iron Ore": "FERROUS", "Egg": "LIVESTOCK", "Coking Coal": "FERROUS",
    "Coke": "FERROUS", "Pig": "LIVESTOCK", "Plastic": "ENERGY_CHEMICALS", "Soybean Meal": "AGRICULTURE",
    "LPG": "ENERGY_CHEMICALS", "Polypropylene": "ENERGY_CHEMICALS", "Palm Oil": "AGRICULTURE", "PVC": "ENERGY_CHEMICALS",
    "Soybean Oil": "AGRICULTURE", "Asphalt": "ENERGY_CHEMICALS", "Hot Roll": "FERROUS", "Low-sulfur Fuel": "ENERGY",
    "No. 20 Rubber": "AGRICULTURE", "Rebar": "FERROUS", "Rubber": "AGRICULTURE", "Crude oil": "ENERGY",
    "Pulp": "INDUSTRIAL_MATERIALS", "Stainless Steel": "FERROUS", "Shanghai Sliver": "PRECIOUS_METALS",
    "Shanghai Aluminum": "INDUSTRIAL_METALS", "Shanghai Gold": "PRECIOUS_METALS", "Shanghai Copper": "INDUSTRIAL_METALS",
    "Shanghai Nickel": "INDUSTRIAL_METALS", "Shanghai Lead": "INDUSTRIAL_METALS", "Shanghai Tin": "INDUSTRIAL_METALS",
    "Shanghai Zinc": "INDUSTRIAL_METALS"}
PAPER_START, PAPER_END_IS, PAPER_END_OOS = "2010-01-04", "2023-04-07", "2024-10-31"


def fetch() -> str:
    RAW.mkdir(parents=True, exist_ok=True)
    f = RAW / "arxiv_2509.23609v1.html"
    if not f.exists():
        r = requests.get(URL, timeout=60, headers={"User-Agent": "research-audit (academic, single request)"})
        r.raise_for_status()
        f.write_text(r.text, encoding="utf-8")
    return f.read_text(encoding="utf-8")


def text_of(h: str) -> str:
    t = re.sub(r"<script.*?</script>|<style.*?</style>", "", h, flags=re.S)
    t = re.sub(r"<(td|th)[^>]*>", " | ", t)
    t = re.sub(r"</tr>", "\n", t)
    return re.sub(r"[ \t]+", " ", html.unescape(re.sub(r"<[^>]+>", "", t)))


def table_a1(t: str) -> list[dict]:
    i = t.index("Table A1: Details of Different Futures")
    j = t.index("Notes: This table summarizes", i)
    cells = [c.strip() for c in t[i:j].split("|") if c.strip()]
    cells = cells[cells.index("Listing Date") + 1:]
    rows = []
    for k in range(0, len(cells) - 3, 4):
        name, lead, sec, dt = cells[k:k + 4]
        y, m, d = (int(x) for x in dt.split("/"))
        exch = lead.split(".")[-1]
        listed = f"{y:04d}-{m:02d}-{d:02d}"
        rows.append({"product": name, "leading_code": lead, "secondary_code": sec, "exchange": exch,
                     "listing_date": listed, "asset_class": CLASS.get(exch) or NAME_CLASS.get(name, "UNKNOWN"),
                     "listed_before_paper_start": listed <= PAPER_START,
                     "years_available_to_is_end": round(max(0.0, (pd_years(listed, PAPER_END_IS))), 2),
                     "code_note": "secondary code looks swapped with Methanol (typo in Table A1)" if name in ("Glass", "Methanol") else ""})
    return rows


def pd_years(a: str, b: str) -> float:
    from datetime import date
    da, db = date.fromisoformat(max(a, PAPER_START)), date.fromisoformat(b)
    return (db - da).days / 365.25


COLS = {"close": ["close", "closing"], "open": ["open"], "high": ["high", "range", "atr"], "low": ["low", "range", "atr"],
        "volume": ["volume"], "amount": ["amount"], "basis": ["basis"], "spot": ["spot"],
        "premium_discount": ["premium"], "futuresname": ["futuresname", "cross-sectional", "across futures"]}


def dependencies(b1: list[dict]) -> list[dict]:
    out = []
    for f in b1:
        desc = f["paper_description"]
        low = desc.lower() + " " + " ".join(f["paper_inputs"]).lower()
        need = sorted(k for k, kws in COLS.items() if any(w in low for w in kws))
        if "price (column not stated" in low and "close" not in need:
            need.append("price_unspecified")
        lbs = [int(x) for x in re.findall(r"(\d+)[- ](?:day|period|days)", desc)]
        spot_like = [c for c in ("basis", "spot", "premium_discount") if c in need]
        st = f["status"]
        unspecified = "not stated" in f["implementation_note"].lower() or "formulas not stated" in f["implementation_note"].lower() \
            or "undefined" in f["implementation_note"].lower() or "not defined" in f["implementation_note"].lower()
        if st in ("REPRODUCED", "REPRODUCED_ASSUMED") and not spot_like and "amount" not in need:
            rec = "ALREADY_COMPUTABLE"
        elif st in ("REPRODUCED", "REPRODUCED_ASSUMED") and "amount" in need:
            rec = "NEEDS_MEASURED_AMOUNT"            # currently computed with the volume x close x multiplier proxy
        elif spot_like and not unspecified:
            rec = "RESTORABLE_WITH_SPOT_BASIS"      # formula is described; missing input is spot/basis/premium
        elif spot_like and unspecified:
            rec = "SPOT_NEEDED_AND_FORMULA_UNSPECIFIED"
        elif unspecified:
            rec = "FORMULA_UNSPECIFIED"
        else:
            rec = "CHECK"
        out.append({"row_in_table_b1": f["row"], "abbr": f["abbr"], "factor_name": f["factor_name"],
                    "paper_text_number_note": "Table B1 row order != main-text factor numbers (e.g. FSI row 4 = text Factor 7)",
                    "required_columns": ";".join(need), "spot_basis_premium_needed": ";".join(spot_like),
                    "amount_needed": "amount" in need, "max_lookback_days_stated": max(lbs) if lbs else None,
                    "lookbacks_stated": ";".join(map(str, sorted(set(lbs)))),
                    "normalization": "normalize (method not stated)" if "normaliz" in desc.lower() else "",
                    "time_series_ops": ";".join(sorted(set(re.findall(r"(moving average|rolling|ema|standard deviation|correlation|atr|mean)", desc.lower())))),
                    "cross_sectional_ops": "futuresname grouping" if "futuresname" in need else "none stated",
                    "missing_value_risk": "division by volume/amount/spot/basis" if re.search(r"divid|ratio|/", desc.lower()) else "",
                    "code_published": False, "formula_published": "text description only",
                    "previous_status": st, "previous_note": f["implementation_note"], "recovery_class": rec})
    return out


def write(path, rows):
    with path.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)


def main():
    REP.mkdir(parents=True, exist_ok=True)
    t = text_of(fetch())
    a1 = table_a1(t)
    write(REP / "PAPER_UNIVERSE_REFERENCE.csv", a1)
    deps = dependencies(read_json(ARTIFACTS / "paper" / "b1_audit.json"))
    write(REP / "PAPER_FACTOR_DEPENDENCIES.csv", deps)
    from collections import Counter
    print("Table A1 products", len(a1), "series", 2 * len(a1), Counter(r["asset_class"] for r in a1))
    print("listed before 2010-01-04:", sum(r["listed_before_paper_start"] for r in a1))
    print("recovery classes", Counter(d["recovery_class"] for d in deps))


if __name__ == "__main__":
    main()
