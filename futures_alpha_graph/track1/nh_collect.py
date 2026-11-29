"""Track 1 — collect NH connected (continuous) daily series for EVERY product in the NH master (read-only).

Overseas: chart-daily cidx_yn=1 (documented "연결선물" for daily). Domestic: chart-daily cidx_yn=1 with
fut_cidx_exp_mod 0 (unadjusted) and 1 (expiry-adjusted) — both kept so the adjustment can be audited.
Output (git-ignored, NH data is not redistributed):
  artifacts/track1_dataset/raw/nh_connected/{overseas,domestic}/{CODE}[__mod1].parquet
  artifacts/track1_dataset/raw/nh_connected/collect_log.json

  python -m futures_alpha_graph.track1.nh_collect [--only CL ES]
"""
from __future__ import annotations

import argparse
import json
import time

import pandas as pd

from futures_alpha_graph.connectors.nh_readonly import NHError, NHReadOnly
from futures_alpha_graph.settings import ARTIFACTS, now_kst_iso, read_json

OUT = ARTIFACTS / "track1_dataset" / "raw" / "nh_connected"
FIELDS = {"occurs1_ref_dt": "date", "occurs1_open_pric": "open", "occurs1_high_pric": "high", "occurs1_low_pric": "low",
          "occurs1_close_pric": "close", "occurs1_cum_trd_qty": "volume", "occurs1_opint": "open_interest"}


def normalize(rows: list[dict]) -> pd.DataFrame:
    df = pd.DataFrame(rows)
    if df.empty:
        return df
    df = df.rename(columns=FIELDS)[[c for c in FIELDS.values() if c in df.rename(columns=FIELDS).columns]]
    df["date"] = pd.to_datetime(df["date"], format="%Y%m%d", errors="coerce")
    for c in df.columns:
        if c != "date":
            df[c] = pd.to_numeric(df[c], errors="coerce")
    return df.dropna(subset=["date"]).sort_values("date").drop_duplicates("date", keep="last").reset_index(drop=True)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", nargs="*")
    a = ap.parse_args(argv)
    prods = [p for p in read_json(ARTIFACTS / "universe" / "products.json") if p.get("front_contract")]
    if a.only:
        prods = [p for p in prods if p["code"] in a.only]
    ov, kr = NHReadOnly("overseas"), NHReadOnly("domestic")
    log, t0 = [], time.time()
    for p in prods:
        mk, code, sym = p["market"], p["code"], p["front_contract"]
        variants = [("", {"cidx_yn": "1"})] if mk == "overseas" else [("", {"cidx_yn": "1", "fut_cidx_exp_mod": "0"}),
                                                                     ("__mod1", {"cidx_yn": "1", "fut_cidx_exp_mod": "1"})]
        for suffix, extra in variants:
            body = ({"exch_cd": p["nh_exch_cd"], "sym": sym} if mk == "overseas" else {"nght_tp": "1", "sym": sym})
            body |= {"inq_strt_dt": "00000000", "inq_ed_dt": "99999999", "req_qty": "9999", **extra}
            rec = {"market": mk, "code": code, "sym": sym, "variant": suffix or "base", "asset_class": p["asset_class"]}
            try:
                df = normalize((ov if mk == "overseas" else kr).paged("chart-daily", body, max_pages=40))
                if not df.empty:
                    f = OUT / mk / f"{code}{suffix}.parquet"
                    f.parent.mkdir(parents=True, exist_ok=True)
                    df.to_parquet(f, index=False)
                rec |= {"status": "OK" if len(df) else "EMPTY", "rows": int(len(df)),
                        "first": str(df["date"].min().date()) if len(df) else None,
                        "last": str(df["date"].max().date()) if len(df) else None}
            except NHError as e:
                rec |= {"status": "ERROR", "rows": 0, "error": str(e)[:140]}
            log.append(rec)
    out = {"generated_at": now_kst_iso(), "runtime_s": round(time.time() - t0, 1), "n_requests_products": len(log),
           "calls": {"overseas": ov.call_summary()["live_calls"], "domestic": kr.call_summary()["live_calls"]},
           "results": log, "orders": 0, "llm_calls": 0}
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "collect_log.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    ok = [r for r in log if r["status"] == "OK" and r["variant"] == "base"]
    print("products", len(prods), "ok", len(ok), "runtime", out["runtime_s"], "calls", out["calls"])


if __name__ == "__main__":
    main()
