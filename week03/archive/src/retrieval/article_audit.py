"""Bounded publisher metadata inspection; follow only allowlisted publisher links.

Publication dates are publisher assertions, not independently observed first release.
No article bodies or model input are exported. HTTP failures remain missing evidence.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urljoin, urlparse, urlunparse
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener
from urllib.error import HTTPError

from .bluesky_client import timestamp, utcnow
from .latency_metrics import distribution, seconds_between
from .probe import save_json
from .source_registry import write_csv

PUBLISHERS = {"reuters.com", "apnews.com", "afp.com", "bloomberg.com", "aljazeera.com", "politico.com",
              "bbc.com", "bbc.co.uk", "france24.com", "nytimes.com"}
SHORTENERS = {"reut.rs", "apne.ws", "bloom.bg", "aje.io", "politi.co"}


def allowed_url(url):
    try:
        p = urlparse(url)
        return (p.scheme == "https" and p.port in (None, 443) and not p.username and not p.password
                and any(p.hostname == host or (p.hostname or "").endswith("."+host)
                        for host in PUBLISHERS | SHORTENERS))
    except (TypeError, ValueError):
        return False


def clean_url(url):
    p = urlparse(url)
    return urlunparse((p.scheme, p.netloc, p.path, "", "", ""))


class MetadataParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.values, self.script, self.buffer = [], False, []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "meta" and (attrs.get("property") or attrs.get("name")) in (
                "article:published_time", "datePublished", "pubdate", "parsely-pub-date"):
            self.values.append(("meta:" + (attrs.get("property") or attrs.get("name")), attrs.get("content")))
        if tag == "script" and attrs.get("type") == "application/ld+json":
            self.script, self.buffer = True, []

    def handle_data(self, data):
        if self.script:
            self.buffer.append(data)

    def handle_endtag(self, tag):
        if tag == "script" and self.script:
            self.script = False
            try:
                self.walk(json.loads("".join(self.buffer)))
            except (ValueError, RecursionError):
                pass

    def walk(self, node):
        if isinstance(node, list):
            for x in node:
                self.walk(x)
        elif isinstance(node, dict):
            types = node.get("@type", [])
            types = [types] if isinstance(types, str) else types
            if any(t in types for t in ("NewsArticle", "Article", "ReportageNewsArticle", "LiveBlogPosting")):
                self.values.append(("JSONLD.datePublished", node.get("datePublished")))
            if "@graph" in node:
                self.walk(node["@graph"])


def publication_metadata(html):
    parser = MetadataParser()
    parser.feed(html)
    dates = {timestamp(value) for _, value in parser.values if timestamp(value)}
    return {"published_at": next(iter(dates)).isoformat() if len(dates) == 1 else None,
            "status": "PUBLISHER_METADATA_CONFIRMED" if len(dates) == 1 else
                "CONFLICTING_PUBLICATION_TIMES" if len(dates) > 1 else "NO_PRECISE_PUBLICATION_TIME",
            "fields": [{"field": k, "value": v} for k, v in parser.values]}


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def inspect_article(url):
    result = {"source_url": clean_url(url), "first_observed_at": None, "published_at": None,
              "checked_at": utcnow().isoformat(), "status": "NOT_FETCHED"}
    opener = build_opener(ProxyHandler({}), NoRedirect())
    try:
        for _ in range(5):
            if not allowed_url(url):
                raise ValueError("URL outside publisher allowlist")
            try:
                with opener.open(Request(url, headers={"User-Agent": "PECO-ReadOnly-Feasibility/1.0"}), timeout=12) as response:
                    result["first_observed_at"] = utcnow().isoformat()
                    raw = response.read(3000001)
                    if len(raw) > 3000000:
                        raise ValueError("Article exceeds 3MB inspection cap")
                    content_type = response.headers.get("Content-Type", "")
                    if "html" not in content_type:
                        raise ValueError("Non-HTML article")
                    html = raw.decode(response.headers.get_content_charset() or "utf-8", errors="replace")
                    result.update(publication_metadata(html), final_url=clean_url(url),
                                  body_sha256=hashlib.sha256(raw).hexdigest(), http_status=response.status)
                    return result
            except HTTPError as exc:
                if exc.code in (301, 302, 303, 307, 308) and exc.headers.get("Location"):
                    url = urljoin(url, exc.headers["Location"])
                    continue
                raise
        raise ValueError("Redirect limit exceeded")
    except Exception as exc:
        result.update(status="FETCH_BLOCKED_OR_FAILED", error_type=type(exc).__name__, error=str(exc)[:300])
        return result


def audit(private, out, limit=20, fetch=inspect_article):
    samples = []
    # Prioritize verified sources; the broad sample can contain unverified user opinions.
    for name in ("targeted", "broad"):
        path = Path(private)/f"{name}_review_samples.jsonl"
        if path.exists():
            samples.extend(json.loads(line) for line in path.read_text(encoding="utf-8").splitlines())
    seen, rows, cache = set(), [], {}
    for post in samples:
        if post["uri"] in seen or len(rows) >= limit:
            continue
        seen.add(post["uri"])
        trusted = post["source"] != "ANONYMOUS_PUBLIC_AUTHOR"
        # An unverified social author may link a real publisher. Inspect that
        # publisher independently, without upgrading the author's identity.
        urls = [u for u in post["links"] if allowed_url(u)]
        article = {"status": "NO_ALLOWED_ORIGINAL_LINK", "published_at": None, "first_observed_at": None}
        if urls:
            url = urls[0]
            if url not in cache:
                cache[url] = fetch(url)
            article = cache[url]
        row = {"sample_id": post["sample_id"], "experiment": post["experiment"],
               "source": post["source"], "trusted_identity": trusted,
               "post_url": "https://bsky.app/profile/" + post["did"] + "/post/" + post["uri"].rsplit("/",1)[-1] if trusted else "WITHHELD",
               "relevance_rule": post["classification"]["relevance"],
               "topics": ";".join(post["classification"]["topics"]), "post_kind": post["post_kind"],
               "post_created_at": post["post_created_at"], "local_received_at": post["local_received_at"],
               "original_news_published_at": article.get("published_at"),
               "original_news_first_observed_at": article.get("first_observed_at"),
               "original_url": article.get("final_url", article.get("source_url", "")),
               "publication_check": article["status"],
               "news_to_local_seconds": seconds_between(post["local_received_at"], article.get("published_at")),
               "manual_review": "PENDING", "new_information": "NOT_VERIFIED", "notes": ""}
        rows.append(row)
    write_csv(Path(out)/"source_quality_audit.csv", rows, list(rows[0]) if rows else ["sample_id", "manual_review"])
    save_json(Path(out)/"article_metadata.json", list(cache.values()))
    summary = {"reviewed_samples": len(rows), "publisher_timestamp_confirmed": sum(bool(r["original_news_published_at"]) for r in rows),
               "confirmation_fraction_in_audit_sample": sum(bool(r["original_news_published_at"]) for r in rows)/len(rows) if rows else None,
               "news_to_local": distribution([r["news_to_local_seconds"] for r in rows]),
               "selection": "first up to20 relevant samples; targeted first; same URI deduplicated",
               "limit": "publication metadata inspected after stream receipt; not contemporaneously available evidence; not proof of earliest release"}
    save_json(Path(out)/"original_news_summary.json", summary)
    return summary


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--private", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--limit", type=int, default=20)
    args = p.parse_args()
    if not 1 <= args.limit <= 20:
        p.error("limit must be 1..20")
    print(json.dumps(audit(args.private, args.out, args.limit), indent=2))


if __name__ == "__main__":
    main()
