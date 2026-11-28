"""Import the REST accessibility audit (read-only probe of all 472 products, produced by the companion
"데이터셋 및 UI" session) and build the per-product status ladder shown on the website.

  python -m futures_alpha_graph.universe.import_audit [--src DIR]

Status ladder (each level implies the previous ones):
  MASTER_ONLY         listed in NH master files, no REST data response
  CHART_ACCESSIBLE    daily or 5-minute chart returned bars
  API_VERIFIED        daily AND 5-minute AND (order book OR orderable-quantity) responded
  RESEARCH_ELIGIBLE   passes this project's 5-minute data-quality rules (dev period only)
  ORDERABLE_QTY_READ  DEMO orderable-quantity read returned >= 1 contract
  EXECUTION_VERIFIED  always false here: no order has been sent; Tradable is therefore NOT confirmed (null)
A weekend empty order book is recorded as OFF_HOURS_UNVERIFIED, never as permanently untradable.
Only data files are copied; the audit's code is not imported.
"""
from __future__ import annotations

import argparse
import shutil
from pathlib import Path

from futures_alpha_graph.settings import ARTIFACTS, local_settings, now_kst_iso, read_json, write_json

# sibling worktree of the companion audit session (override with FAG_UNIVERSE_AUDIT_DIR)
DEFAULT_SRC = Path(__file__).resolve().parents[3] / "clever-wright-1e43e5" / "universe_audit"
DEST = ARTIFACTS / "universe" / "audit"
FILES = ["rest_probe.json", "scope_explain.json", "universe_status.json", "minute_history_audit.csv",
         "universe_access_by_product.csv", "universe_provenance.json"]
LEVELS = ["MASTER_ONLY", "CHART_ACCESSIBLE", "API_VERIFIED", "RESEARCH_ELIGIBLE", "ORDERABLE_QTY_READ",
          "EXECUTION_VERIFIED"]


def ladder(probe_products: dict, split: dict) -> list[dict]:
    research = {r["product_id"]: r for r in split.get("products", [])}
    out = []
    for pid, p in probe_products.items():
        d, m, q, o = (p.get(k) or {} for k in ("daily", "minute", "quote", "orderable"))
        chart = bool(d.get("ok") or m.get("ok"))
        api = bool(d.get("ok") and m.get("ok") and (q.get("ok") or o.get("ok")))
        r = research.get(pid, {})
        oqty = (o.get("buy") or 0) >= 1 if o.get("ok") else False
        level = "MASTER_ONLY"
        if chart:
            level = "CHART_ACCESSIBLE"
        if api:
            level = "API_VERIFIED"
        if api and r.get("research"):
            level = "RESEARCH_ELIGIBLE"
        if level == "RESEARCH_ELIGIBLE" and oqty:
            level = "ORDERABLE_QTY_READ"
        errors = {k: (p.get(k) or {}).get("error") for k in ("daily", "minute", "quote", "orderable")
                  if (p.get(k) or {}).get("error")}
        quote_state = "OK" if q.get("ok") else ("OFF_HOURS_UNVERIFIED" if not q.get("error") else "ERROR")
        out.append({"product_id": pid, "code": p.get("code"), "market": p.get("market"),
                    "asset_class": p.get("asset_class"), "probed_contract": p.get("symbol"), "level": level,
                    "daily_ok": bool(d.get("ok")), "minute_ok": bool(m.get("ok")), "quote_state": quote_state,
                    "orderable_qty_buy": o.get("buy"), "errors": errors, "execution_verified": False,
                    "tradable": None, "research_reasons": r.get("research_reasons", []),
                    "last_daily": d.get("last_date"), "last_5m_bar_kst": m.get("last_bar_kst")})
    return out


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--src", default=local_settings().get("FAG_UNIVERSE_AUDIT_DIR") or str(DEFAULT_SRC))
    a = ap.parse_args(argv)
    src = Path(a.src)
    DEST.mkdir(parents=True, exist_ok=True)
    copied = []
    for name in FILES:
        if (src / name).exists():
            shutil.copy2(src / name, DEST / name)
            copied.append(name)
    probe = read_json(DEST / "rest_probe.json", {})
    split = read_json(ARTIFACTS / "universe" / "universe_split.json", {})
    rows = ladder(probe.get("products", {}), split)
    status = read_json(DEST / "universe_status.json", {})
    if status.get("products"):
        # the full audit (pre-holdout eligibility, history audit) supersedes the derived ladder levels
        st = {s["product_id"]: s for s in status["products"]}
        for r in rows:
            s = st.get(r["product_id"])
            if not s:
                continue
            r["level"] = s.get("status", r["level"])
            r["intraday_15_18_eligible"] = s.get("intraday_15_18_eligible")
            r["daily_track_eligible"] = s.get("daily_track_eligible")
            r["exposure_family"] = s.get("exposure_family")
            r["exclusion_reasons"] = s.get("exclusion_reasons")
            r["hist_first_bar_utc"] = s.get("hist_first_bar_utc")
            r["hist_missing_rate"] = s.get("hist_missing_rate_vs_expected")
            r["errors"] = s.get("errors") or r["errors"]
    counts = {lv: sum(1 for r in rows if LEVELS.index(r["level"]) >= LEVELS.index(lv)) for lv in LEVELS
              if all(r["level"] in LEVELS for r in rows)} or status.get("meta", {}).get("counts", {})
    if status.get("meta"):
        counts = {"MASTER_ONLY": len(rows), "CHART_ACCESSIBLE": status["meta"]["counts"]["chart_accessible"],
                  "API_VERIFIED": status["meta"]["counts"]["api_spec_verified"],
                  "RESEARCH_ELIGIBLE": status["meta"]["counts"]["research_eligible"],
                  "ORDERABLE_QTY_READ": status["meta"]["counts"]["orderable_qty_read"],
                  "EXECUTION_VERIFIED": status["meta"]["counts"]["execution_verified"]}
    write_json(DEST / "status_ladder.json", {"imported_at": now_kst_iso(), "source_dir": "/".join(src.parts[-2:]), "copied": copied,
                                             "probe_started": probe.get("started"), "probe_note": probe.get("note"),
                                             "levels": LEVELS, "cumulative_counts": counts, "products": rows,
                                             "uses_universe_status_json": "universe_status.json" in copied})
    print(copied, counts)


if __name__ == "__main__":
    main()
