"""Fetch ONS release vintages and audit consensus access; no paid subscriptions."""
from __future__ import annotations

import argparse
from datetime import date, datetime, timezone
import json
import os
from pathlib import Path
import re
import time
from urllib.parse import urlencode, urlparse
from zoneinfo import ZoneInfo

from bs4 import BeautifulSoup
import requests

from .common import RESULTS, csv_write, digest, dump, now

ONS = "https://www.ons.gov.uk"
FIELDS = ["event_id", "event_name", "event_type", "release_datetime_utc", "release_datetime_kst", "release_datetime_london",
          "reference_period", "actual_value", "unit", "consensus_before_release", "consensus_status", "previous_value_at_release",
          "source_url", "calendar_url", "source_published_at", "source_modified_at", "captured_at", "data_revision_status",
          "actual_status", "first_release_value_verified", "simultaneous_release", "simultaneous_names", "source_evidence_file", "metadata_warning"]


class PublicSources:
    def __init__(self, out, budget=100):
        self.out, self.budget = Path(out), budget
        old = self.out / "event_source_probe.json"
        self.log = json.loads(old.read_text(encoding="utf-8")) if old.exists() else []
        self.initial_count = len(self.log)
        self.blocked_hosts = set()
        self.session = requests.Session()
        self.last = 0.0

    def get(self, url, label, *, headers=None, private=False):
        cached = next((r for r in reversed(self.log) if r["url"] == url and r.get("http_status") == 200 and r.get("evidence_file")), None)
        if cached and (self.out / cached["evidence_file"]).exists():
            return (self.out / cached["evidence_file"]).read_text(encoding="utf-8"), cached
        if urlparse(url).netloc in self.blocked_hosts:
            return "", {"http_status": None, "captured_at": now(), "status": "SKIPPED_AFTER_RATE_LIMIT"}
        if len(self.log) - self.initial_count >= self.budget:
            raise RuntimeError("PUBLIC_REQUEST_BUDGET_EXHAUSTED")
        time.sleep(max(0, 4.0 - (time.monotonic() - self.last)))
        self.last = time.monotonic()
        rec = {"url": url, "label": label, "captured_at": now()}
        text = ""
        try:
            r = self.session.get(url, timeout=(6, 15), headers=headers)
            rec.update(http_status=r.status_code, final_url=r.url, content_type=r.headers.get("Content-Type"),
                       bytes=len(r.content), sha256=digest(r.text), retry_after=r.headers.get("Retry-After"))
            if r.status_code == 429:
                self.blocked_hosts.add(urlparse(url).netloc)
            text = r.text
            if private:
                # Never persist headers, credentials or raw licensed provider data.
                rec["response_summary"] = "JSON" if "json" in r.headers.get("Content-Type", "") else "non-JSON"
            elif url.startswith(ONS):
                # ONS Crown copyright / Open Government Licence. Store exact fetched evidence.
                p = self.out / "ons_evidence" / (label + ".html")
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text(text, encoding="utf-8")
                rec["evidence_file"] = str(p.relative_to(self.out)).replace("\\", "/")
        except requests.RequestException as e:
            rec.update(http_status=None, error_type=type(e).__name__)
        rec["elapsed_ms"] = round((time.monotonic() - self.last) * 1000, 2)
        self.log.append(rec)
        dump(self.out / "event_source_probe.json", self.log)
        print(label, rec["http_status"], flush=True)
        return text, rec


def calendar_entries(html):
    soup = BeautifulSoup(html, "html.parser")
    rows = []
    for a in soup.select("a[data-gtm-release-date][data-gtm-release-time]"):
        day, tm = a["data-gtm-release-date"], a["data-gtm-release-time"]
        try:
            london = datetime.strptime(day + tm, "%Y%m%d%H:%M").replace(tzinfo=ZoneInfo("Europe/London"))
        except ValueError:
            continue
        rows.append({"title": a.get_text(" ", strip=True), "url": ONS + a["href"], "london": london.isoformat(),
                     "utc": london.astimezone(timezone.utc).isoformat(), "kst": london.astimezone(ZoneInfo("Asia/Seoul")).isoformat()})
    return rows


def event_type(title):
    t = re.sub(r"\s+", " ", title).lower()
    t = re.sub(r"\s+([,;:])", r"\1", t)
    if "time series" in t:
        return None
    if t.startswith("consumer price inflation, uk:"):
        return "CPI"
    if re.match(r"retail sales\s*[,;]\s*great britain", t):
        return "RETAIL_SALES"
    return None


def period(title):
    m = re.search(r"(January|February|March|April|May|June|July|August|September|October|November|December)\s+(\d{4})", title, re.I)
    return datetime.strptime(m.group(0).title(), "%B %Y").strftime("%Y-%m") if m else ""


def actual_from_bulletin(html, kind, reference):
    soup = BeautifulSoup(html, "html.parser")
    text = re.sub(r"\s+", " ", soup.get_text(" ", strip=True))
    published, modified = "", ""
    for s in soup.find_all("script", type="application/ld+json"):
        try:
            obj = json.loads(s.get_text())
            if isinstance(obj, dict):
                published, modified = obj.get("datePublished", ""), obj.get("dateModified", "")
        except ValueError:
            pass
    actual, previous = None, None
    if kind == "CPI":
        # Annual headline CPI, explicitly exclude CPIH and core CPI.
        matches = re.finditer(r"(?:The )?Consumer Prices Index \(CPI\) rose by (\d+(?:\.\d+)?)% in the 12 months to ([A-Za-z]+ \d{4})([^.]*\.)", text)
        for m in matches:
            if period(m.group(2)) == reference:
                actual = float(m.group(1))
                prev = re.search(r"(?:from|was) (\d+(?:\.\d+)?)%", m.group(3))
                if prev:
                    previous = float(prev.group(1))
                break
    else:
        # Monthly seasonally adjusted total volumes including automotive fuel.
        # Do not mix quarterly growth or value with the monthly volume release.
        month = datetime.strptime(reference, "%Y-%m").strftime("%B %Y")
        patterns = [
            rf"Retail sales volumes(?: \(quantity bought\))?\s+(?:are estimated to have\s+|were estimated to have\s+)?(fallen|risen|fell|rose|increased|decreased)\s+by\s+(\d+(?:\.\d+)?)%\s+(?:over the month\s+)?in\s+{month}",
            rf"(?:Total )?sales volumes \(including automotive fuel\)\s+(fell|rose|increased|decreased)\s+by\s+(\d+(?:\.\d+)?)%\s+over the month to\s+{month}",
        ]
        for pattern in patterns:
            m = re.search(pattern, text, re.I)
            if m:
                actual = float(m.group(2)) * (-1 if m.group(1).lower() in ("fallen", "fell", "decreased") else 1)
                break
        # Previous at release only from this vintage; never pull today's revised series.
        if actual is not None:
            m = re.search(r"This follows (?:an? )?(rise|fall) of (\d+(?:\.\d+)?)% in", text, re.I)
            if m:
                previous = float(m.group(2)) * (-1 if m.group(1).lower() == "fall" else 1)
    correction = bool(re.search(r"\b(?:correction notice|correction|corrected)\b", text[:6000], re.I))
    return {"actual_value": actual, "previous_value_at_release": previous, "source_published_at": published,
            "source_modified_at": modified, "actual_status": "PASS" if actual is not None else "PARSER_NOT_VERIFIED",
            "data_revision_status": "CORRECTION_REQUIRES_REVIEW" if correction else "DATED_BULLETIN_CURRENT_COPY",
            "first_release_value_verified": False,
            "metadata_warning": "datePublished can be midnight; release calendar supplies actual scheduled time. Current copy is not an immutable first-publication snapshot."}


def collect_ons(fetch, start, as_of):
    entries = {}
    for query, maxpages in (("consumer price inflation", 3), ("retail sales", 2), ("public sector finances", 2)):
        for page in range(1, maxpages + 1):
            url = ONS + "/releasecalendar?" + urlencode({"keywords": query, "release-type": "type-published", "limit": 100,
                                                        "page": page, "sort": "date-newest"})
            html, rec = fetch.get(url, query.replace(" ", "_") + f"_{page}")
            rows = calendar_entries(html)
            for row in rows:
                row.update(calendar_url=url, captured_at=rec["captured_at"])
                entries[row["url"]] = row
            if not rows or min(r["london"][:10] for r in rows) < start.isoformat():
                break
    for day in (date(2026, 11, 18), date(2026, 11, 20)):
        params = {"release-type": "type-upcoming", "limit": 100,
                  "after-day": day.day, "after-month": day.month, "after-year": day.year,
                  "before-day": day.day, "before-month": day.month, "before-year": day.year}
        url = ONS + "/releasecalendar?" + urlencode(params)
        html, rec = fetch.get(url, "upcoming_" + day.isoformat())
        for row in calendar_entries(html):
            if row["london"][:10] == day.isoformat():
                row.update(calendar_url=url, captured_at=rec["captured_at"])
                entries[row["url"]] = row
    dump(fetch.out / "ons_calendar_entries.json", list(entries.values()))
    events = []
    for entry in sorted(entries.values(), key=lambda r: r["utc"]):
        kind = event_type(entry["title"])
        day = date.fromisoformat(entry["london"][:10])
        if day < start or (not kind and day <= as_of):
            continue
        if day > as_of and day not in (date(2026, 11, 18), date(2026, 11, 20)):
            continue
        if not kind and "time series" in entry["title"].lower():
            continue
        ref = period(entry["title"])
        concurrent = sorted({e["title"] for e in entries.values() if e["utc"] == entry["utc"] and e["url"] != entry["url"] and "time series" not in e["title"].lower()})
        row = {"event_id": entry["url"].split("/")[-1], "event_name": entry["title"], "event_type": kind or "CO_RELEASE",
               "release_datetime_utc": entry["utc"], "release_datetime_kst": entry["kst"], "release_datetime_london": entry["london"],
               "reference_period": ref, "unit": "%_YoY_CPI_NSA" if kind == "CPI" else "%_MoM_total_volume_SA" if kind == "RETAIL_SALES" else "",
               "consensus_before_release": None, "consensus_status": "CONSENSUS_NOT_AVAILABLE", "source_url": entry["url"],
               "calendar_url": entry["calendar_url"], "captured_at": entry["captured_at"], "actual_status": "PENDING_RELEASE",
               "data_revision_status": "NOT_RELEASED", "simultaneous_release": "SIMULTANEOUS_RELEASE" if concurrent else "NOT_EXHAUSTIVELY_CHECKED",
               "simultaneous_names": " | ".join(concurrent)}
        if day <= as_of and kind and ref:
            suffix = datetime.strptime(ref, "%Y-%m").strftime("%B%Y").lower()
            uri = "/economy/inflationandpriceindices/bulletins/consumerpriceinflation/" if kind == "CPI" else "/businessindustryandtrade/retailindustry/bulletins/retailsales/"
            url = ONS + uri + suffix
            html, rec = fetch.get(url, f"{kind.lower()}_{ref}")
            row.update(source_url=url, captured_at=rec["captured_at"], source_evidence_file=rec.get("evidence_file", ""))
            if rec["http_status"] == 200:
                row.update(actual_from_bulletin(html, kind, ref))
            else:
                row.update(actual_status=rec.get("status", "HTTP_FAILED"), data_revision_status="NOT_VERIFIED")
        events.append(row)
        csv_write(fetch.out / "economic_events.csv", events, FIELDS)
    return events


def providers(fetch, start, as_of):
    rows = []
    key = os.getenv("TE_API_KEY")
    for category in ("inflation%20rate", "retail%20sales%20mom"):
        url = f"https://api.tradingeconomics.com/calendar/country/united%20kingdom/indicator/{category}/{start}/{as_of}?f=json"
        row = {"provider": "Trading Economics " + category, "api_exists": "DOCUMENTED", "access_status": "BLOCKED_CREDENTIALS",
               "http_status": "NOT_CALLED", "historical_range": "NOT_VERIFIED", "consensus_field": "Forecast (not TEForecast)",
               "pre_release_proof": "NOT_VERIFIED", "vintage_support": "PIT_DOCUMENTED_NOT_VERIFIED",
               "free_paid": "Subscription required; no registration/payment performed", "repeatable": "NO_CURRENT_CREDENTIALS",
               "usage_terms": "Provider subscription/licence required; research and redistribution rights NOT_VERIFIED",
               "source_url": "https://docs.tradingeconomics.com/economic_calendar/point-in-time/", "captured_at": now()}
        if key:
            text, rec = fetch.get(url, "TE_" + category.replace("%20", "_"), headers={"Authorization": key}, private=True)
            row.update(http_status=rec["http_status"], access_status="HTTP_SUCCESS_PIT_NOT_VERIFIED" if rec["http_status"] == 200 else "HTTP_FAILED")
            try:
                data = json.loads(text)
                if isinstance(data, list):
                    row["received_events"] = len(data)
                    row["forecast_nonempty"] = sum(bool(r.get("Forecast")) for r in data if isinstance(r, dict))
            except ValueError:
                pass
        rows.append(row)
    for label, url in (("TE_public_CPI", "https://tradingeconomics.com/united-kingdom/inflation-cpi"),
                       ("TE_API_terms", "https://tradingeconomics.com/terms.aspx"),
                       ("FRED_ALFRED", "https://fred.stlouisfed.org/docs/api/fred/realtime_period.html"),
                       ("Econoday", "https://www.econoday.com/")):
        html, rec = fetch.get(url, label)
        rows.append({"provider": label, "api_exists": "DOCUMENTATION_ONLY", "access_status": "PUBLIC_PAGE_ACCESS" if rec["http_status"] == 200 else "HTTP_FAILED",
                     "http_status": rec["http_status"], "historical_range": "NOT_VERIFIED", "consensus_field": "NOT_VERIFIED",
                     "pre_release_proof": "NOT_VERIFIED", "vintage_support": "ALFRED actual vintages do not supply economist consensus" if label == "FRED_ALFRED" else "NOT_VERIFIED",
                     "free_paid": "No paid service used", "repeatable": "Page access only", "usage_terms": "Automated historical consensus rights NOT_VERIFIED",
                     "source_url": url, "captured_at": rec["captured_at"]})
    rows.insert(0, {"provider": "ONS dated bulletins", "api_exists": "Legacy /data returned 404: decommissioned 2026-02-02",
                   "access_status": "PUBLIC_HTML_COLLECTED", "http_status": 200, "historical_range": str(start) + "/" + str(as_of),
                   "consensus_field": "NONE", "pre_release_proof": "NOT_APPLICABLE_ACTUAL", "vintage_support": "Dated releases; corrections need review",
                   "free_paid": "Free", "repeatable": "YES_HTML", "usage_terms": "Open Government Licence, attribution required",
                   "source_url": "https://www.ons.gov.uk/help/termsandconditions", "captured_at": now()})
    fields = list(dict.fromkeys(k for r in rows for k in r))
    csv_write(fetch.out / "provider_comparison.csv", rows, fields)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--out", type=Path, default=RESULTS)
    p.add_argument("--as-of", type=date.fromisoformat, default=date(2026, 11, 17))
    p.add_argument("--start", type=date.fromisoformat, default=date(2024, 11, 17))
    args = p.parse_args()
    fetch = PublicSources(args.out)
    events = collect_ons(fetch, args.start, args.as_of)
    providers(fetch, args.start, args.as_of)
    dump(args.out / "event_collection_summary.json", {"captured_at": now(), "events": len(events),
         "actual_values": sum(e.get("actual_value") is not None for e in events), "consensus_values": 0,
         "consensus_status": "CONSENSUS_NOT_AVAILABLE", "requests": len(fetch.log)})


if __name__ == "__main__":
    main()
