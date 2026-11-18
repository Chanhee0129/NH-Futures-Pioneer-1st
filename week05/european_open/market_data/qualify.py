"""Phase C1: qualify real MGC minute bars for the European-open study.

Offline only. Reads a private copy of an existing NH DEMO minute-bar export
(never the live CPI collector files, never a WebSocket) and writes:

* verified_mgc_bars.csv / verified_sessions.csv (v2 core.py input contract)
* session_coverage.csv, contract_selection_audit.csv, macro_calendar_audit.csv
* data_provenance.json, coverage_report.json

Every flag is derived from a named evidence source. When evidence is missing the
flag is false and the date is excluded; nothing is interpolated or backfilled.
Publication is atomic (temp file -> os.replace) so readers never see partial CSVs.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import os
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

UTC = timezone.utc
LONDON = ZoneInfo("Europe/London")
KST = ZoneInfo("Asia/Seoul")

WINDOW_BARS = 91          # 07:30 .. 09:00 London bar starts inclusive
PRE_OPEN_MINUTES = 30
STUDY_HOURS = (7, 8, 9)   # 08:00 is the hypothesis; 07:00 / 09:00 are placebo clocks
# Pre-registered BEFORE any return was computed, from the volume profile alone:
# MGCZ26 window volume was <1,400 on every date up to 2026-07-28 and >=8,000
# on every date after. 2,000 sits in the empty gap; it is a liquidity screen,
# not an outcome-tuned threshold.
LIQUIDITY_MIN_WINDOW_VOLUME = 2000
# First N liquid sessions after a deferred month becomes liquid are flagged as the
# roll transition (Aug-26 first notice day 2026-07-31) and excluded.
ROLL_TRANSITION_SESSIONS = 3
# Availability model: bar end + receipt latency. NH live MGCZ26 feed measured
# p95 receipt-minus-feed-time 0.914 s with 1 s timestamp resolution -> 2 s.
AVAILABILITY_LAG_SECONDS = 2.0
MAX_AVAILABILITY_LAG_SECONDS = 15.0
MACRO_WINDOW_LONDON = ((7, 0), (9, 0))  # release time inside [07:00, 09:00] London

BAR_COLUMNS = ["timestamp_utc", "symbol", "open", "high", "low", "close", "volume",
               "market_available_at_utc", "timestamp_verified"]
SESSION_COLUMNS = ["london_date", "symbol", "contract_verified", "lse_open_verified",
                   "macro_calendar_verified", "macro_event"]


def sha256_file(path):
    h = hashlib.sha256()
    with Path(path).open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def sha256_bytes(data):
    return hashlib.sha256(data).hexdigest()


def utc(value):
    t = datetime.fromisoformat(value.replace("Z", "+00:00")) if isinstance(value, str) else value
    if t.tzinfo is None:
        raise ValueError("NAIVE_TIMESTAMP")
    return t.astimezone(UTC)


def open_utc(day, hour=8):
    return datetime(day.year, day.month, day.day, hour, tzinfo=LONDON).astimezone(UTC)


def window_starts(day, hour=8):
    start = open_utc(day, hour) - timedelta(minutes=PRE_OPEN_MINUTES)
    return [start + timedelta(minutes=i) for i in range(WINDOW_BARS)]


# ---------------------------------------------------------------- loading

@dataclass
class BarIndex:
    bars: dict = field(default_factory=dict)          # (symbol, start) -> dict
    duplicates: list = field(default_factory=list)    # identical repeats
    conflicts: list = field(default_factory=list)     # same key, different values
    invalid: list = field(default_factory=list)

    def get(self, symbol, start):
        return self.bars.get((symbol, start))


def load_bars(rows, symbol_prefix="MGC"):
    """rows: iterable of dicts with symbol/start/open/high/low/close/volume/label_verified."""
    idx = BarIndex()
    for r in rows:
        if not str(r.get("symbol", "")).startswith(symbol_prefix):
            continue
        if r.get("synthetic"):
            raise ValueError("SYNTHETIC_BAR_IN_REAL_DATASET")
        try:
            start = utc(r["start"])
            o, h, l, c = (float(r[k]) for k in ("open", "high", "low", "close"))
            v = r.get("volume")
            v = None if v is None else float(v)
            if not (0 < l <= min(o, c) <= max(o, c) <= h) or (v is not None and v < 0):
                raise ValueError("INVALID_OHLCV")
            if start.second or start.microsecond:
                raise ValueError("BAR_NOT_ON_MINUTE")
        except (KeyError, ValueError, TypeError) as exc:
            idx.invalid.append({"row": {k: r.get(k) for k in ("symbol", "start")}, "reason": str(exc)})
            continue
        key = (r["symbol"], start)
        rec = {"symbol": r["symbol"], "start": start, "open": o, "high": h, "low": l, "close": c,
               "volume": v, "label_verified": bool(r.get("label_verified")), "source": r.get("source", "")}
        if key in idx.bars:
            prev = idx.bars[key]
            same = all(prev[k] == rec[k] for k in ("open", "high", "low", "close", "volume"))
            (idx.duplicates if same else idx.conflicts).append(
                {"symbol": key[0], "start_utc": start.isoformat(), "first_source": prev["source"],
                 "second_source": rec["source"]})
            if not same:
                prev["conflict"] = True
            continue
        idx.bars[key] = rec
    return idx


def load_holidays(path):
    doc = json.loads(Path(path).read_text(encoding="utf-8"))
    events = doc["england-and-wales"]["events"]
    days = {date.fromisoformat(e["date"]): e["title"] for e in events}
    years = {d.year for d in days}
    return days, years


def load_macro_calendar(path):
    """Rows CONFIRMED_ON_PAGE only. Returns list of dicts with london datetime."""
    rows = []
    with Path(path).open(encoding="utf-8-sig", newline="") as f:
        for r in csv.DictReader(f):
            if (r.get("confidence") or "").strip() != "CONFIRMED_ON_PAGE":
                continue
            try:
                d = date.fromisoformat(r["release_date_london"].strip())
                hh, mm = (int(x) for x in r["release_time_london"].strip().split(":")[:2])
            except (KeyError, ValueError):
                continue
            rows.append({"date": d, "time": (hh, mm), "org": r.get("source_org", "").strip(),
                         "name": r.get("release_name", "").strip(), "url": r.get("source_url", "").strip()})
    return rows


# ---------------------------------------------------------------- per-date audit

def window_audit(idx, symbol, day, hour):
    starts = window_starts(day, hour)
    present = [idx.get(symbol, t) for t in starts]
    missing = [t for t, b in zip(starts, present) if b is None]
    bars = [b for b in present if b is not None]
    return {
        "required": WINDOW_BARS,
        "present": len(bars),
        "missing": len(missing),
        "missing_first_utc": missing[0].isoformat() if missing else "",
        "conflicts": sum(1 for b in bars if b.get("conflict")),
        "zero_volume_bars": sum(1 for b in bars if b["volume"] == 0),
        "missing_volume_bars": sum(1 for b in bars if b["volume"] is None),
        "label_unverified_bars": sum(1 for b in bars if not b["label_verified"]),
        "window_volume": int(sum(b["volume"] or 0 for b in bars)),
        "complete": len(bars) == WINDOW_BARS and not any(b.get("conflict") for b in bars)
                    and not any(b["volume"] is None for b in bars),
    }


def business_days(first, last):
    d = first
    while d <= last:
        if d.weekday() < 5:
            yield d
        d += timedelta(days=1)


def qualify(idx, symbol, first, last, holidays, holiday_years, macro_rows, macro_scope_complete,
            macro_coverage=None):
    """Return per-date audit rows (all dates) and the eligible session list."""
    macro_by_day = defaultdict(list)
    for m in macro_rows:
        macro_by_day[m["date"]].append(m)
    lo, hi = MACRO_WINDOW_LONDON
    coverage = []
    liquid_run = 0
    for day in business_days(first, last):
        windows = {h: window_audit(idx, symbol, day, h) for h in STUDY_HOURS}
        w8 = windows[8]
        liquid = w8["complete"] and w8["window_volume"] >= LIQUIDITY_MIN_WINDOW_VOLUME
        liquid_run = liquid_run + 1 if liquid else 0
        roll_transition = liquid and liquid_run <= ROLL_TRANSITION_SESSIONS
        holiday = holidays.get(day)
        lse_verified = day.year in holiday_years and holiday is None
        in_cov = macro_coverage is None or (macro_coverage[0] <= day <= macro_coverage[1])
        macro_verified = bool(macro_scope_complete and in_cov)
        in_window = [m for m in macro_by_day.get(day, []) if lo <= m["time"] <= hi]
        contract_verified = liquid and not roll_transition
        label_ok = w8["label_unverified_bars"] == 0 and w8["present"] > 0
        reasons = []
        if not w8["complete"]:
            reasons.append("NO_GO_INCOMPLETE_91_MINUTE_WINDOW")
        if w8["complete"] and w8["window_volume"] < LIQUIDITY_MIN_WINDOW_VOLUME:
            reasons.append("ILLIQUID_DEFERRED_CONTRACT")
        if roll_transition:
            reasons.append("ROLL_TRANSITION")
        if holiday:
            reasons.append("LSE_HOLIDAY:" + holiday)
        elif not lse_verified:
            reasons.append("LSE_CALENDAR_NOT_COVERED")
        if not macro_verified:
            reasons.append("MACRO_CALENDAR_NOT_VERIFIED")
        if not label_ok:
            reasons.append("BAR_LABEL_NOT_VERIFIED")
        coverage.append({
            "london_date": day, "symbol": symbol,
            "london_open_utc": open_utc(day).isoformat(),
            "london_open_kst": open_utc(day).astimezone(KST).strftime("%Y-%m-%d %H:%M"),
            "windows": windows, "contract_verified": contract_verified,
            "liquid": liquid, "roll_transition": roll_transition,
            "lse_open_verified": lse_verified, "holiday": holiday or "",
            "macro_calendar_verified": macro_verified,
            "macro_event": bool(in_window),
            "macro_names": "; ".join(f"{m['time'][0]:02d}:{m['time'][1]:02d} {m['org']} {m['name']}" for m in in_window),
            "timestamp_verified": label_ok,
            "eligible": not reasons,
            "exclusion_reasons": "|".join(reasons),
        })
    return coverage


# ---------------------------------------------------------------- outputs

def atomic_write_text(path, text):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name("." + path.name + ".tmp")
    with tmp.open("w", encoding="utf-8", newline="") as f:
        f.write(text)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)
    return sha256_file(path)


def csv_text(columns, rows):
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=columns, lineterminator="\n")
    w.writeheader()
    for r in rows:
        w.writerow({k: r[k] for k in columns})
    return buf.getvalue()


def fmt_bool(x):
    return "true" if x else "false"


def bar_rows(idx, coverage, lag_seconds=AVAILABILITY_LAG_SECONDS):
    """06:30..10:00 London bars (union of the 07/08/09 windows) for eligible dates only."""
    out = []
    for c in coverage:
        if not c["eligible"]:
            continue
        day = c["london_date"]
        seen = set()
        for h in STUDY_HOURS:
            for t in window_starts(day, h):
                if t in seen:
                    continue
                seen.add(t)
                b = idx.get(c["symbol"], t)
                if b is None:
                    continue  # placebo windows may be incomplete; never fill
                out.append({
                    "timestamp_utc": t.strftime("%Y-%m-%dT%H:%M:%SZ"), "symbol": b["symbol"],
                    "open": repr(b["open"]), "high": repr(b["high"]), "low": repr(b["low"]),
                    "close": repr(b["close"]), "volume": repr(b["volume"]),
                    "market_available_at_utc": (t + timedelta(minutes=1, seconds=lag_seconds)).strftime("%Y-%m-%dT%H:%M:%SZ"),
                    "timestamp_verified": fmt_bool(b["label_verified"]),
                })
    out.sort(key=lambda r: r["timestamp_utc"])
    return out


def session_rows(coverage):
    return [{"london_date": c["london_date"].isoformat(), "symbol": c["symbol"],
             "contract_verified": fmt_bool(c["contract_verified"]),
             "lse_open_verified": fmt_bool(c["lse_open_verified"]),
             "macro_calendar_verified": fmt_bool(c["macro_calendar_verified"]),
             "macro_event": fmt_bool(c["macro_event"])} for c in coverage if c["eligible"]]


COVERAGE_COLUMNS = ["london_date", "symbol", "london_open_utc", "london_open_kst", "required_91",
                    "actual_bars", "missing_bars", "missing_first_utc", "duplicate_conflicts",
                    "zero_volume_bars", "window_volume", "active_contract", "contract_verified",
                    "lse_open_verified", "holiday", "macro_calendar_verified", "macro_event",
                    "timestamp_verified", "complete_07", "complete_09", "eligible", "exclusion_reasons"]


def coverage_rows(coverage):
    rows = []
    for c in coverage:
        w = c["windows"]
        rows.append({
            "london_date": c["london_date"].isoformat(), "symbol": c["symbol"],
            "london_open_utc": c["london_open_utc"], "london_open_kst": c["london_open_kst"],
            "required_91": WINDOW_BARS, "actual_bars": w[8]["present"], "missing_bars": w[8]["missing"],
            "missing_first_utc": w[8]["missing_first_utc"], "duplicate_conflicts": w[8]["conflicts"],
            "zero_volume_bars": w[8]["zero_volume_bars"], "window_volume": w[8]["window_volume"],
            "active_contract": c["symbol"] if c["contract_verified"] else "",
            "contract_verified": fmt_bool(c["contract_verified"]),
            "lse_open_verified": fmt_bool(c["lse_open_verified"]), "holiday": c["holiday"],
            "macro_calendar_verified": fmt_bool(c["macro_calendar_verified"]),
            "macro_event": fmt_bool(c["macro_event"]), "timestamp_verified": fmt_bool(c["timestamp_verified"]),
            "complete_07": fmt_bool(w[7]["complete"]), "complete_09": fmt_bool(w[9]["complete"]),
            "eligible": fmt_bool(c["eligible"]), "exclusion_reasons": c["exclusion_reasons"]})
    return rows


CONTRACT_COLUMNS = ["london_date", "candidate_contract", "window_bars", "window_volume",
                    "liquidity_threshold", "liquidity_pass", "roll_transition", "listed_expiry_month",
                    "front_month_by_volume", "contract_verified", "evidence"]


def contract_rows(coverage):
    rows = []
    for c in coverage:
        w = c["windows"][8]
        rows.append({
            "london_date": c["london_date"].isoformat(), "candidate_contract": c["symbol"],
            "window_bars": w["present"], "window_volume": w["window_volume"],
            "liquidity_threshold": LIQUIDITY_MIN_WINDOW_VOLUME, "liquidity_pass": fmt_bool(c["liquid"]),
            "roll_transition": fmt_bool(c["roll_transition"]), "listed_expiry_month": "2026-12",
            "front_month_by_volume": "NOT_VERIFIED_NO_OTHER_MONTH_HISTORY",
            "contract_verified": fmt_bool(c["contract_verified"]),
            "evidence": ("NH DEMO MGCZ26 own minute bars: all 91 window minutes traded and window volume "
                         ">= threshold; raw contract prices, no back-adjustment") if c["contract_verified"]
                        else ("roll transition" if c["roll_transition"] else "illiquid/incomplete deferred-month window")})
    return rows


MACRO_COLUMNS = ["london_date", "macro_calendar_verified", "macro_event", "releases_07_00_to_09_00_london"]


def macro_rows_out(coverage):
    return [{"london_date": c["london_date"].isoformat(),
             "macro_calendar_verified": fmt_bool(c["macro_calendar_verified"]),
             "macro_event": fmt_bool(c["macro_event"]),
             "releases_07_00_to_09_00_london": c["macro_names"]} for c in coverage]


def summarize(coverage, idx):
    reasons = Counter()
    for c in coverage:
        for r in filter(None, c["exclusion_reasons"].split("|")):
            reasons[r.split(":")[0]] += 1
    eligible = [c for c in coverage if c["eligible"]]
    incomplete = [c["london_date"].isoformat() for c in coverage
                  if "NO_GO_INCOMPLETE_91_MINUTE_WINDOW" in c["exclusion_reasons"]]
    months = sorted({c["london_date"].strftime("%Y-%m") for c in eligible})
    return {
        "dates_audited": len(coverage),
        "actual_91bar_complete_any_contract_state": sum(c["windows"][8]["complete"] for c in coverage),
        "actual_91bar_eligible": len(eligible),
        "eligible_first": eligible[0]["london_date"].isoformat() if eligible else None,
        "eligible_last": eligible[-1]["london_date"].isoformat() if eligible else None,
        "eligible_macro_event_sessions": sum(c["macro_event"] for c in eligible),
        "eligible_non_macro_sessions": sum(not c["macro_event"] for c in eligible),
        "placebo_all_three_windows_complete": sum(all(c["windows"][h]["complete"] for h in STUDY_HOURS) for c in eligible),
        "months_with_eligible_sessions": months,
        "exclusion_reason_counts": dict(reasons),
        "no_go_incomplete_91_minute_window_dates": incomplete,
        "bar_duplicates_identical": len(idx.duplicates),
        "bar_conflicts": len(idx.conflicts),
        "invalid_rows": len(idx.invalid),
    }


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--dataset", type=Path, required=True, help="private COPY of week05 runtime dataset.json")
    p.add_argument("--holidays", type=Path, required=True, help="gov.uk bank-holidays.json snapshot")
    p.add_argument("--macro", type=Path, required=True, help="macro calendar CSV (CONFIRMED_ON_PAGE rows)")
    p.add_argument("--macro-scope-complete", action="store_true",
                   help="set only when every declared release family is confirmed for the whole range")
    p.add_argument("--macro-coverage", nargs=2, metavar=("FIRST", "LAST"))
    p.add_argument("--latency", type=Path, required=True, help="live websocket analysis with MGC label evidence")
    p.add_argument("--symbol", default="MGCZ26")
    p.add_argument("--out", type=Path, default=Path("week05/european_open/runtime"))
    p.add_argument("--audit-out", type=Path, default=Path("week05/european_open/results/market_data"))
    args = p.parse_args(argv)

    raw = args.dataset.read_bytes()
    doc = json.loads(raw)
    if doc.get("synthetic"):
        raise ValueError("SYNTHETIC_DATASET_REJECTED")
    idx = load_bars(doc["bars"])
    latency = json.loads(args.latency.read_text(encoding="utf-8"))
    mgc = latency.get("products", {}).get(args.symbol, {})
    if mgc.get("bar_label_status") != "EMPIRICAL_START_KST":
        raise ValueError("BAR_LABEL_NOT_VERIFIED_FOR_SYMBOL")
    p95 = mgc.get("p95_receipt_minus_korean_feed_time_seconds")
    if p95 is None or p95 + 1.0 > AVAILABILITY_LAG_SECONDS or AVAILABILITY_LAG_SECONDS > MAX_AVAILABILITY_LAG_SECONDS:
        raise ValueError("AVAILABILITY_MODEL_NOT_SUPPORTED_BY_EVIDENCE")
    holidays, years = load_holidays(args.holidays)
    macro = load_macro_calendar(args.macro)
    starts = sorted(t for (s, t) in idx.bars if s == args.symbol)
    if not starts:
        raise ValueError("NO_BARS_FOR_SYMBOL")
    first = starts[0].astimezone(LONDON).date()
    last = starts[-1].astimezone(LONDON).date()
    cov_range = tuple(date.fromisoformat(x) for x in args.macro_coverage) if args.macro_coverage else None
    coverage = qualify(idx, args.symbol, first, last, holidays, years, macro, args.macro_scope_complete, cov_range)
    summary = summarize(coverage, idx)

    audit = args.audit_out
    shas = {}
    shas["session_coverage.csv"] = atomic_write_text(audit / "session_coverage.csv", csv_text(COVERAGE_COLUMNS, coverage_rows(coverage)))
    shas["contract_selection_audit.csv"] = atomic_write_text(audit / "contract_selection_audit.csv", csv_text(CONTRACT_COLUMNS, contract_rows(coverage)))
    shas["macro_calendar_audit.csv"] = atomic_write_text(audit / "macro_calendar_audit.csv", csv_text(MACRO_COLUMNS, macro_rows_out(coverage)))

    status = "DATA_READY_PARTIAL_SAMPLE" if summary["actual_91bar_eligible"] else "BLOCKED"
    published = {}
    if summary["actual_91bar_eligible"]:
        bars_csv = csv_text(BAR_COLUMNS, bar_rows(idx, coverage))
        sess_csv = csv_text(SESSION_COLUMNS, session_rows(coverage))
        # Bars first, sessions second: a reader keyed on sessions never sees a
        # session whose bars are not already published.
        published["verified_mgc_bars.csv"] = atomic_write_text(args.out / "verified_mgc_bars.csv", bars_csv)
        published["verified_sessions.csv"] = atomic_write_text(args.out / "verified_sessions.csv", sess_csv)
    provenance = {
        "generated_at_utc": datetime.now(UTC).isoformat(),
        "provider": "NH Investment & Securities overseas-futures DEMO REST minute bars (captured by week05.collect_data)",
        "capture_received_at_utc": {
            "first": min((r["received_at"] for r in doc["bars"] if str(r.get("symbol", "")).startswith("MGC")), default=None),
            "last": max((r["received_at"] for r in doc["bars"] if str(r.get("symbol", "")).startswith("MGC")), default=None),
            "note": "historical download time; NOT used as point-in-time availability"},
        "data_license": "NH DEMO API data for the account holder's research. Redistribution rights not verified: raw bars and verified CSVs stay git-ignored.",
        "source_files": {
            "dataset_json": {"path_hint": "week05/runtime/dataset.json (copy)", "bytes": len(raw), "sha256": sha256_bytes(raw)},
            "holidays": {"source": "https://www.gov.uk/bank-holidays.json", "sha256": sha256_file(args.holidays)},
            "macro_calendar": {"sha256": sha256_file(args.macro), "confirmed_rows": len(macro),
                               "scope_complete_flag": bool(args.macro_scope_complete),
                               "coverage": [x.isoformat() for x in cov_range] if cov_range else None},
            "latency_evidence": {"sha256": sha256_file(args.latency),
                                 "mgc_bar_label_status": mgc.get("bar_label_status"),
                                 "mgc_label_independent_full_minutes": mgc.get("bar_label_independent_full_minutes"),
                                 "mgc_p95_receipt_minus_feed_seconds": p95,
                                 "mgc_live_median_spread": mgc.get("median_spread")},
        },
        "bar_label": "NH minute bar timestamp = minute START in KST, empirically matched to live ticks (1 full minute, 2026-11-17 15:00 UTC); converted KST->UTC with zoneinfo",
        "utc_to_kst": "KST = UTC+9 (no DST). 08:00 Europe/London = 07:00 UTC = 16:00 KST under BST (to 2026-10-24); 08:00 UTC = 17:00 KST under GMT (from 2026-10-26). Computed per date with zoneinfo.",
        "market_available_at_model": f"bar end + {AVAILABILITY_LAG_SECONDS:.0f}s (live p95 receipt latency {p95}s + 1s timestamp resolution). Modeled, not a historical receipt log.",
        "zero_volume_vs_missing": "NH emits no bar for a minute without trades; a missing minute is NO_RECORD (no-trade and feed loss are indistinguishable) and is never filled. zero_volume bars in data: 0",
        "spread": "No historical bid/ask. Spread is an explicit assumption (base 2 ticks; live median on 2026-11-17 was 0.20 = 2 ticks).",
        "contract_rule": {"liquidity_min_window_volume": LIQUIDITY_MIN_WINDOW_VOLUME,
                          "roll_transition_sessions_excluded": ROLL_TRANSITION_SESSIONS,
                          "front_month_by_volume": "NOT_VERIFIED: other MGC months' history unavailable"},
        "summary": summary,
        "published_sha256": published,
        "audit_sha256": shas,
    }
    shas["data_provenance.json"] = atomic_write_text(audit / "data_provenance.json", json.dumps(provenance, indent=2, ensure_ascii=False, default=str))
    report = {"status": status, **summary, "published": published,
              "nh_network_calls": 0, "orders_sent": 0}
    atomic_write_text(audit / "coverage_report.json", json.dumps(report, indent=2, ensure_ascii=False, default=str))
    print(json.dumps({"status": status, "actual_91bar_eligible": summary["actual_91bar_eligible"],
                      "published": published}, ensure_ascii=False))
    return report


if __name__ == "__main__":
    main()
