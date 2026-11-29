"""Track 1 — targeted NH REST probes (read-only market data; no order paths exist in the client).

Questions not answered by the earlier ~5,000 cached calls:
  1. Overseas chart-daily with cidx_yn=1 ("연결선물", documented for daily only): does NH serve a long continuous series?
  2. Expired overseas contracts (2025 / 2024 / <=2020 expiries) with cidx_yn=0.
  3. Domestic expired contracts (same KRX short-code rule as the listed A016C000 = KOSPI200 2026-12) and the
     connected series with fut_cidx_exp_mod 0 vs 1.
Every request and its outcome (rows, first/last date, error code text) is written to
artifacts/track1_dataset/raw/nh_probe/probe_results.json (git-ignored raw area) and a redacted summary CSV.

  python -m futures_alpha_graph.track1.nh_probe
"""
from __future__ import annotations

import csv
import json

from futures_alpha_graph.connectors.nh_readonly import NHError, NHReadOnly
from futures_alpha_graph.settings import ARTIFACTS, PKG, now_kst_iso

OUT = ARTIFACTS / "track1_dataset" / "raw" / "nh_probe"
REP = PKG / "reports" / "track1_dataset_audit"

# (label, exch, sym, kind) — symbols follow the CME/ICE month-code form NH uses (e.g. CLF27 listed today).
OV_CONNECTED = [("CL", "FCME", "CLF27"), ("NG", "FCME", "NGF27"), ("GC", "FCME", "GCZ26"), ("SI", "FCME", "SIH27"),
                ("HG", "FCME", "HGH27"), ("ZC", "FCME", "ZCH27"), ("ES", "FCME", "ESZ26"), ("NQ", "FCME", "NQZ26"),
                ("ZN", "FCME", "ZNH27"), ("6E", "FCME", "6EZ26")]
# Expired contracts that certainly existed on CME (quarterly / monthly cycles); year = expiry year.
OV_EXPIRED = [("CL", "FCME", "CLZ26", 2026, "expired 2026-11"), ("CL", "FCME", "CLZ25", 2025, "expired 2025-11"),
              ("CL", "FCME", "CLZ24", 2024, "expired 2024-11"), ("CL", "FCME", "CLZ19", 2019, "expired 2019-11"),
              ("GC", "FCME", "GCZ25", 2025, "expired 2025-12"), ("GC", "FCME", "GCZ24", 2024, "expired 2024-12"),
              ("ES", "FCME", "ESU26", 2026, "expired 2026-09"), ("ES", "FCME", "ESH25", 2025, "expired 2025-03"),
              ("ES", "FCME", "ESH20", 2020, "expired 2020-03"), ("6E", "FCME", "6EZ24", 2024, "expired 2024-12"),
              ("6E", "FCME", "6EZ19", 2019, "expired 2019-12"), ("ZN", "FCME", "ZNZ24", 2024, "expired 2024-12"),
              ("ZC", "FCME", "ZCZ24", 2024, "expired 2024-12")]
# KRX short code: A + product(2) + year digit + month(1-9, A, B, C) + 000; listed today: A016C000 = KOSPI200 2026-12.
# The year digit repeats every 10 years, so 2019 vs 2029 cannot be told apart from the code alone (recorded).
KR_EXPIRED = [("KOSPI200", "A0169000", 2026, "2026-09 (expired)"), ("KOSPI200", "A016C000", 2026, "2026-12 (listed, control)"),
              ("KOSPI200", "A015C000", 2025, "2025-12 (expired)"), ("KOSPI200", "A0153000", 2025, "2025-03 (expired)"),
              ("KOSPI200", "A014C000", 2024, "2024-12 (expired)"), ("KOSPI200", "A019C000", 2019, "2019-12 or 2029-12 (ambiguous)"),
              ("KTB3", "A655C000", 2025, "2025-12 (expired)"), ("USD", "A7569000", 2026, "2026-09 (expired)")]
KR_CONNECTED = [("KOSPI200", "A016C000"), ("KTB3", "A656C000"), ("USD", "A756C000")]


def rows_summary(rows: list[dict]) -> dict:
    if not rows:
        return {"rows": 0}
    dates = sorted(str(r.get("occurs1_ref_dt", "")) for r in rows if r.get("occurs1_ref_dt"))
    fields = sorted(rows[0].keys())
    vol = [float(r.get("occurs1_cum_trd_qty") or 0) for r in rows]
    return {"rows": len(rows), "first": dates[0] if dates else None, "last": dates[-1] if dates else None,
            "fields": fields, "zero_volume_share": round(sum(v == 0 for v in vol) / len(vol), 3),
            "has_open_interest": any(r.get("occurs1_opint") not in (None, "", "0") for r in rows)}


def run() -> dict:
    OUT.mkdir(parents=True, exist_ok=True)
    REP.mkdir(parents=True, exist_ok=True)
    ov, kr = NHReadOnly("overseas"), NHReadOnly("domestic")
    res = []

    def probe(client, market, label, body, kind, note=""):
        try:
            rows = client.paged("chart-daily", body, max_pages=40)
            out = {"status": "OK" if rows else "EMPTY", **rows_summary(rows)}
        except NHError as e:
            out = {"status": "ERROR", "rows": 0, "error": str(e)[:160]}
        res.append({"market": market, "label": label, "kind": kind, "sym": body["sym"], "note": note,
                    "request": {k: v for k, v in body.items() if k != "nxt_key"}, **out})
        print(market, label, body["sym"], kind, out.get("status"), out.get("rows"), out.get("first"), out.get("last"),
              out.get("error", "")[:70])

    base_ov = {"inq_strt_dt": "00000000", "inq_ed_dt": "99999999", "req_qty": "9999"}
    for lab, ex, sym in OV_CONNECTED:
        probe(ov, "overseas", lab, {"exch_cd": ex, "sym": sym, **base_ov, "cidx_yn": "1"}, "connected(cidx_yn=1)")
        probe(ov, "overseas", lab, {"exch_cd": ex, "sym": sym, **base_ov, "cidx_yn": "0"}, "listed contract")
    for lab, ex, sym, yr, note in OV_EXPIRED:
        probe(ov, "overseas", lab, {"exch_cd": ex, "sym": sym, **base_ov, "cidx_yn": "0"}, f"expired {yr}", note)
    base_kr = {"nght_tp": "1", "inq_strt_dt": "00000000", "inq_ed_dt": "99999999", "req_qty": "9999"}
    for lab, sym, yr, note in KR_EXPIRED:
        probe(kr, "domestic", lab, {**base_kr, "sym": sym, "cidx_yn": "0", "fut_cidx_exp_mod": "0"}, f"contract {yr}", note)
    for lab, sym in KR_CONNECTED:
        for mod in ("0", "1"):
            probe(kr, "domestic", lab, {**base_kr, "sym": sym, "cidx_yn": "1", "fut_cidx_exp_mod": mod},
                  f"connected(cidx_yn=1, exp_mod={mod})")
    out = {"generated_at": now_kst_iso(), "calls": {"overseas": ov.call_summary(), "domestic": kr.call_summary()},
           "results": res, "orders": 0, "llm_calls": 0}
    (OUT / "probe_results.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    with (REP / "NH_EXPIRED_CONTRACT_AUDIT.csv").open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["market", "label", "kind", "sym", "note", "status", "rows", "first_date", "last_date",
                    "zero_volume_share", "has_open_interest", "error"])
        for r in res:
            w.writerow([r["market"], r["label"], r["kind"], r["sym"], r["note"], r["status"], r["rows"], r.get("first"),
                        r.get("last"), r.get("zero_volume_share"), r.get("has_open_interest"), r.get("error", "")])
    return out


if __name__ == "__main__":
    run()
