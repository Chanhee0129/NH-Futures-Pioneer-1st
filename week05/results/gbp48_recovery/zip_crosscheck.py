"""Independent cross-check of the GBP48 audit against the supplied Week05 ZIP.

Second-pass verifier written separately from ``audit.py``. It:

1. proves what the supplied ZIP is (file-by-file SHA-1 against git blobs),
2. re-parses the original NH chart-minute captures with its own parser and
   recounts complete bars for every event x observed symbol x window contract,
3. compares those counts with the committed ``event_window_coverage.csv``,
4. derives the nearest unexpired CME quarterly contract from the expiry rule
   (2nd business day before the 3rd Wednesday) and flags events where the
   locally observed Z26 contract is the front contract by rule.

It never contacts a network or broker, never fills missing minutes and never
changes the canonical 95-bar eligibility decision.  Raw inputs are read-only.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import subprocess
import sys
import zipfile
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
KST = timezone(timedelta(hours=9))

WINDOWS = {
    "W05_DESCRIPTION_64_V1": (-30, 34),
    "W05_FEASIBILITY_90_V1": (-30, 60),
    "GBP48_EXECUTION_95_V1": (-30, 65),
    # Found in the supplied ZIP: week05/live_cpi/history.py lines 43-47 (agent A).
    "A_LIVE_CPI_HISTORY_60_V1": (-30, 30),
}
CANONICAL = "GBP48_EXECUTION_95_V1"
OBSERVED_SYMBOLS = ("6BZ26", "M6BZ26")

DEFAULT_CAPTURES = (
    r"D:\PycharmProjects\nh-week05-macro-event\week05\runtime\inherited\nh_api_probe.json",
    r"D:\PycharmProjects\nh-week05-macro-event\week05\runtime\fresh\nh_api_probe.json",
)
DEFAULT_ZIP = r"D:\hyunj\Documents\NH-Futures-Pioneer-1st-feat-week05-uk-cpi-20261118-live.zip"
ZIP_REF = "origin/feat/week05-uk-cpi-20261118-live"

# CME Globex holidays that are not trading days and could fall in an expiry
# lookback (only dates relevant to Mar/Jun/Sep/Dec 2024-2027 expiries).
CME_HOLIDAYS = {
    date(2025, 6, 19), date(2026, 6, 19), date(2024, 12, 25), date(2025, 12, 25),
    date(2026, 12, 25), date(2025, 9, 1), date(2026, 9, 7),
}
MONTH_CODES = {3: "H", 6: "M", 9: "U", 12: "Z"}


# --------------------------------------------------------------- utilities
def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def parse_utc(text: str) -> datetime:
    return datetime.fromisoformat(text.replace("Z", "+00:00")).astimezone(timezone.utc)


def bar_start_utc(ref_dt: str, exch_tm: str) -> datetime:
    """NH chart-minute label: ref_dt (YYYYMMDD) + exch_tm (HHMMSS) in KST."""
    local = datetime.strptime(ref_dt + exch_tm, "%Y%m%d%H%M%S").replace(tzinfo=KST)
    return local.astimezone(timezone.utc)


# ------------------------------------------------------------ CME expiries
def third_wednesday(year: int, month: int) -> date:
    d = date(year, month, 1)
    first_wed = d + timedelta(days=(2 - d.weekday()) % 7)
    return first_wed + timedelta(days=14)


def is_business_day(d: date) -> bool:
    return d.weekday() < 5 and d not in CME_HOLIDAYS


def last_trade_date(year: int, month: int) -> date:
    """CME 6B/M6B: second business day immediately preceding the 3rd Wednesday."""
    d = third_wednesday(year, month)
    count = 0
    while count < 2:
        d -= timedelta(days=1)
        if is_business_day(d):
            count += 1
    return d


def front_contract(at: datetime, root: str) -> tuple[str, date]:
    """Nearest quarterly contract whose last trade date is not before ``at``'s date.

    Expiry is at 09:16 CT on the last trade date; every UK 07:00 release
    (06:00/07:00 UTC) precedes that, so a same-day expiry still counts as live.
    """
    y, m = at.year, at.month
    while True:
        qm = ((m - 1) // 3 + 1) * 3
        if qm > 12:
            y, qm = y + 1, 3
        ltd = last_trade_date(y, qm)
        if ltd >= at.date():
            return f"{root}{MONTH_CODES[qm]}{str(y)[-2:]}", ltd
        m = qm + 1
        if m > 12:
            y, m = y + 1, 1


# ---------------------------------------------------------------- captures
def load_bars(capture_paths):
    """Return {symbol: {start_utc: (ohlcv tuple)}} using complete bars only."""
    versions: dict[str, dict[datetime, set]] = {}
    stats = {"calls": 0, "gbp_minute_calls": 0, "rows": 0, "incomplete_rows": 0,
             "non_positive_or_bad_ohlc_rows": 0, "files": []}
    for p in capture_paths:
        path = Path(p)
        stats["files"].append({"path": str(path), "sha256": sha256(path),
                               "bytes": path.stat().st_size})
        data = json.loads(path.read_text(encoding="utf-8"))
        for call in data["calls"]:
            stats["calls"] += 1
            if call.get("path") != "/trade/v1/overseas/chart-minute":
                continue
            sym = (call.get("request") or {}).get("sym")
            if sym not in OBSERVED_SYMBOLS:
                continue
            # dcnt is the bar interval in minutes; other intervals reuse the same
            # endpoint and would otherwise masquerade as 1-minute bars.
            if str((call.get("request") or {}).get("dcnt", "")).strip() != "1":
                stats["non_1min_calls_skipped"] = stats.get("non_1min_calls_skipped", 0) + 1
                continue
            stats["gbp_minute_calls"] += 1
            received = parse_utc(call["received_at"])
            for row in (call.get("response") or {}).get("Occurs1") or []:
                stats["rows"] += 1
                start = bar_start_utc(row["occurs1_ref_dt"], row["occurs1_exch_tm"])
                if start + timedelta(minutes=1) > received:
                    stats["incomplete_rows"] += 1
                    continue
                o, h, l, c = (float(row[f"occurs1_{k}_pric"]) for k in ("open", "high", "low", "close"))
                v = float(row["occurs1_cum_trd_qty"])
                if min(o, h, l, c) <= 0 or h < max(o, c, l) or l > min(o, c) or v <= 0:
                    stats["non_positive_or_bad_ohlc_rows"] += 1
                    continue
                versions.setdefault(sym, {}).setdefault(start, set()).add((o, h, l, c, v))
    bars, conflicts = {}, {}
    for sym, by_start in versions.items():
        bars[sym] = {k: next(iter(v)) for k, v in by_start.items() if len(v) == 1}
        conflicts[sym] = sum(1 for v in by_start.values() if len(v) > 1)
    stats["unique_complete_bars"] = {s: len(b) for s, b in bars.items()}
    stats["closed_version_conflicts"] = conflicts
    stats["range_utc"] = {s: [min(b).isoformat(), max(b).isoformat()] for s, b in bars.items() if b}
    return bars, stats


def window_coverage(bars: dict, event_time: datetime, first: int, end: int):
    expected = [event_time + timedelta(minutes=i) for i in range(first, end)]
    missing = [t for t in expected if t not in bars]
    return len(expected) - len(missing), len(expected), missing


# --------------------------------------------------------------------- ZIP
def zip_identity(zip_path: Path, repo: Path):
    res = {"path": str(zip_path), "sha256": sha256(zip_path), "compared_ref": ZIP_REF}
    ref_sha = subprocess.run(["git", "-C", str(repo), "rev-parse", ZIP_REF],
                             capture_output=True, text=True, check=True).stdout.strip()
    res["compared_ref_sha"] = ref_sha
    same = differ = missing = 0
    missing_files, differing = [], []
    raw_like = []
    with zipfile.ZipFile(zip_path) as zf:
        names = [n for n in zf.namelist() if not n.endswith("/")]
        prefix = names[0].split("/", 1)[0] + "/"
        for name in names:
            rel = name[len(prefix):]
            blob = zf.read(name)
            if rel.endswith(("nh_api_probe.json", ".jsonl", ".sqlite", ".db")) and "runtime" in rel:
                raw_like.append(rel)
            git = subprocess.run(["git", "-C", str(repo), "cat-file", "-p", f"{ZIP_REF}:{rel}"],
                                 capture_output=True)
            if git.returncode != 0:
                missing += 1
                missing_files.append(rel)
            elif git.stdout == blob:
                same += 1
            else:
                differ += 1
                differing.append(rel)
        inv = json.loads(zf.read(prefix + "week05/results/data_inventory.json"))
    res.update(files=len(names), identical=same, differing=differ, absent_in_ref=missing,
               absent_in_ref_files=missing_files, differing_files=differing,
               raw_capture_files_in_zip=raw_like,
               inventory_capture_sha256=[c["sha256"] for c in inv["captures"]])
    return res


# -------------------------------------------------------------------- main
def run(args) -> dict:
    events = list(csv.DictReader(open(HERE / "event_master.csv", encoding="utf-8-sig")))
    assert len(events) == 48, len(events)
    prior = {}
    for r in csv.DictReader(open(HERE / "event_window_coverage.csv", encoding="utf-8-sig")):
        if r["symbol"] in OBSERVED_SYMBOLS:
            prior[(r["event_id"], r["symbol"], r["window_contract_id"])] = int(r["actual_valid_complete_bars"])
    prior_map = {(r["event_id"], r["product"]): r for r in
                 csv.DictReader(open(HERE / "historical_contract_map.csv", encoding="utf-8-sig"))}

    bars, stats = load_bars(args.capture)
    rows, mismatches = [], []
    contract_rows = []
    for ev in events:
        t = parse_utc(ev["event_time"])
        for root, sym in (("6B", "6BZ26"), ("M6B", "M6BZ26")):
            front, ltd = front_contract(t, root)
            prior_cand = prior_map[(ev["event_id"], root)]["candidate_contract"]
            pre = [bars.get(sym, {}).get(t + timedelta(minutes=i)) for i in range(-30, 0)]
            pre_vol = sum(b[4] for b in pre if b)
            contract_rows.append({
                "event_id": ev["event_id"], "product": root, "event_time": t.isoformat(),
                "front_by_expiry_rule": front, "front_last_trade_date": ltd.isoformat(),
                "prior_calendar_candidate": prior_cand, "agrees_with_prior": front == prior_cand,
                "observed_local_contract": sym, "observed_is_front_by_rule": front == sym,
                "observed_pre_event_30m_volume": pre_vol,
                "status": ("FRONT_BY_EXPIRY_RULE_OBSERVED_TRADING" if front == sym and pre_vol > 0
                           else "OBSERVED_NOT_FRONT" if front != sym else "FRONT_NO_PRE_EVENT_TRADES"),
            })
            for cid, (a, b) in WINDOWS.items():
                present, required, missing = window_coverage(bars.get(sym, {}), t, a, b)
                key = (ev["event_id"], sym, cid)
                prior_val = prior.get(key)
                if prior_val is not None and prior_val != present:
                    mismatches.append({"key": list(key), "prior": prior_val, "recount": present})
                rows.append({
                    "event_id": ev["event_id"], "event_type": ev["event_type"],
                    "event_time_utc": t.isoformat(), "event_time_kst": t.astimezone(KST).isoformat(),
                    "symbol": sym, "symbol_is_front_by_rule": front == sym,
                    "window_contract_id": cid, "required_bars": required, "present_bars": present,
                    "missing_bars": required - present,
                    "missing_minutes_rel": json.dumps([int((m - t).total_seconds() // 60) for m in missing])
                    if 0 < len(missing) < required else ("[]" if not missing else "ALL"),
                    "prior_count": "" if prior_val is None else prior_val,
                    "complete": present == required,
                })

    canon = [r for r in rows if r["window_contract_id"] == CANONICAL]
    front_rows = [r for r in canon if r["symbol_is_front_by_rule"]]
    summary = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "verifier": "zip_crosscheck.py (independent second pass; separate parser from audit.py)",
        "network_connections": 0, "orders_sent": 0, "real_model_calls": 0, "new_nh_requests": 0,
        "capture_stats": stats,
        "recount_vs_prior_mismatches": mismatches,
        "recount_matches_prior": not mismatches,
        "complete_windows_by_contract": {
            cid: {s: sum(1 for r in rows if r["window_contract_id"] == cid and r["symbol"] == s and r["complete"])
                  for s in OBSERVED_SYMBOLS} for cid in WINDOWS},
        "max_present_by_contract": {
            cid: {s: max(r["present_bars"] for r in rows if r["window_contract_id"] == cid and r["symbol"] == s)
                  for s in OBSERVED_SYMBOLS} for cid in WINDOWS},
        "front_rule_events": sorted({r["event_id"] for r in front_rows}),
        "front_rule_canonical_coverage": [
            {k: r[k] for k in ("event_id", "symbol", "present_bars", "required_bars", "missing_minutes_rel")}
            for r in front_rows],
        "contract_rule_disagreements_with_prior": [
            {k: c[k] for k in ("event_id", "product", "front_by_expiry_rule", "prior_calendar_candidate")}
            for c in contract_rows if not c["agrees_with_prior"]],
        "eligible_price_events_canonical": sum(
            1 for e in {r["event_id"] for r in front_rows}
            if any(r["complete"] for r in front_rows if r["event_id"] == e)),
        "window_contract_sources": {
            "W05_DESCRIPTION_64_V1": "week05/backtest/study.py:price_response",
            "W05_FEASIBILITY_90_V1": "week05/data/feasibility/validate_event_windows.py:window_coverage",
            "GBP48_EXECUTION_95_V1": "week05/backtest/engine.py:replay (canonical)",
            "A_LIVE_CPI_HISTORY_60_V1": "ZIP week05/live_cpi/history.py:43-47 (agent A; diagnostic only)",
        },
    }
    if args.zip and Path(args.zip).exists():
        summary["zip_identity"] = zip_identity(Path(args.zip), Path(args.repo))
        summary["zip_identity"]["inventory_hashes_equal_recount_inputs"] = sorted(
            summary["zip_identity"]["inventory_capture_sha256"]) == sorted(f["sha256"] for f in stats["files"])
    if args.write:
        with open(HERE / "zip_crosscheck_coverage.csv", "w", newline="", encoding="utf-8") as fh:
            w = csv.DictWriter(fh, fieldnames=list(rows[0]))
            w.writeheader(); w.writerows(rows)
        with open(HERE / "zip_crosscheck_contracts.csv", "w", newline="", encoding="utf-8") as fh:
            w = csv.DictWriter(fh, fieldnames=list(contract_rows[0]))
            w.writeheader(); w.writerows(contract_rows)
        (HERE / "zip_crosscheck.json").write_text(json.dumps(summary, indent=2, default=str) + "\n", encoding="utf-8")
    return summary


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--capture", nargs="+", default=list(DEFAULT_CAPTURES))
    ap.add_argument("--zip", default=DEFAULT_ZIP)
    ap.add_argument("--repo", default=str(HERE.parents[2]))
    ap.add_argument("--no-write", dest="write", action="store_false")
    s = run(ap.parse_args(argv))
    print(json.dumps({k: s[k] for k in ("recount_matches_prior", "complete_windows_by_contract",
                                        "max_present_by_contract", "front_rule_events",
                                        "eligible_price_events_canonical")}, indent=1))
    return 0 if s["recount_matches_prior"] else 2


if __name__ == "__main__":
    sys.exit(main())
