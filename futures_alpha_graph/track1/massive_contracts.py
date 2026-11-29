"""Track 1 Phase 2 — collect per-contract CME session bars from Massive Futures Basic for the NH roll audit.

  python -m futures_alpha_graph.track1.massive_contracts            (resumable; ~5 requests / minute)

Massive Basic (the user's existing $0 key, personal use) serves expired CME contracts from 2024-12-02 with
settlement_price, volume and dollar_volume. Tickers are built from the CME month cycle (e.g. CLF5 = Jan 2025);
a contract that does not exist simply returns no rows. Raw JSON stays in the git-ignored raw area.
No NH calls, no LLM calls, no payment.
"""
from __future__ import annotations

import json

from futures_alpha_graph.settings import now_kst_iso
from futures_alpha_graph.track1.external_samples import RAW, Massive, massive_key

OUT = RAW / "massive_contracts"
START, END = "2024-11-25", "2026-11-29"
YEARS = ["4", "5", "6", "7"]
# product -> CME listing months used for the front/second ranking (NH front is always one of these)
CYCLES = {
    "ES": "HMUZ", "NQ": "HMUZ", "ZN": "HMUZ", "ZB": "HMUZ", "6E": "HMUZ", "6J": "HMUZ",
    "CL": "FGHJKMNQUVXZ", "NG": "FGHJKMNQUVXZ", "GC": "GJMQVZ", "SI": "HKNUZ", "HG": "HKNUZ",
    "ZC": "HKNUZ", "ZS": "FHKNQUX", "LE": "GJMQVZ", "HE": "GJKMNQVZ",
}
MONTH = {c: i + 1 for i, c in enumerate("FGHJKMNQUVXZ")}


def tickers(prod: str) -> list[str]:
    out = []
    for y in YEARS:
        for m in CYCLES[prod]:
            yr, mo = 2020 + int(y), MONTH[m]
            if (2024, 12) <= (yr, mo) <= (2027, 3):
                out.append(f"{prod}{m}{y}")
    return out


def main():
    key = massive_key()
    if not key:
        print("BLOCKED_NO_KEY")
        return
    OUT.mkdir(parents=True, exist_ok=True)
    m = Massive(key)
    log = {"started_at": now_kst_iso(), "window": [START, END], "files": {}}
    for prod in CYCLES:
        for t in tickers(prod):
            f = OUT / f"{t}.json"
            if f.exists():
                continue
            st, body = m.get(f"/futures/v1/aggs/{t}", {"resolution": "1session", "window_start.gte": START,
                                                       "window_start.lt": END, "limit": 50000})
            rows = body.get("results") or []
            f.write_text(json.dumps({"status": st, "ticker": t, "results": rows,
                                     "error": None if st == 200 else str(body)[:200]}), encoding="utf-8")
            log["files"][t] = {"status": st, "rows": len(rows)}
            print(t, st, len(rows), flush=True)
    log["finished_at"], log["calls"] = now_kst_iso(), m.calls
    (OUT / "_collect_log.json").write_text(json.dumps(log, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
