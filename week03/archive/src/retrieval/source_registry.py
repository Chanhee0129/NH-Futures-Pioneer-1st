"""Public identity/activity checks. A self-written biography isn't verification."""
from __future__ import annotations

import csv
import json
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import build_opener, ProxyHandler, Request

from .bluesky_client import utcnow, timestamp

APPVIEW = "https://public.api.bsky.app/xrpc/"


def get_json(url):
    with build_opener(ProxyHandler({})).open(Request(url, headers={
            "User-Agent": "PECO-ReadOnly-Feasibility/1.0"}), timeout=15) as response:
        return json.loads(response.read(2000000))


def verify_source(source, fetch=get_json):
    now = utcnow()
    row = dict(source, did="", status="UNVERIFIED_ACCOUNT", verified_at=now.isoformat(),
               identity_method="", profile_url="", latest_post_at="", sampled_posts=0,
               sampled_posts_last_24h=0, sample_limit=30, error="")
    handle = source["handle"]
    try:
        identity = fetch("https://bsky.social/xrpc/com.atproto.identity.resolveHandle?" + urlencode({"handle": handle}))
        did = identity["did"]
        profile = fetch(APPVIEW + "app.bsky.actor.getProfile?" + urlencode({"actor": did}))
        row.update(did=did, profile_url="https://bsky.app/profile/" + handle,
                   display_name=profile.get("displayName", ""), posts_count=profile.get("postsCount"),
                   profile_handle=profile.get("handle"))
        if not did.startswith("did:plc:"):
            raise ValueError("DID method unsupported by this minimal verifier")
        document = fetch("https://plc.directory/" + did)
        owned = handle == source["official_domain"] or handle.endswith("." + source["official_domain"])
        bidirectional = (document.get("id") == did and "at://" + handle in document.get("alsoKnownAs", [])
                         and profile.get("handle") == handle and profile.get("did") == did)
        if owned and bidirectional:
            row.update(status="VERIFIED_DOMAIN_IDENTITY", identity_method="official_domain_resolveHandle_plus_DID_backlink",
                       did_document_url="https://plc.directory/" + did)
        feed = fetch(APPVIEW + "app.bsky.feed.getAuthorFeed?" + urlencode({"actor": did, "limit": 30}))
        times = [timestamp(x.get("post", {}).get("record", {}).get("createdAt")) for x in feed.get("feed", [])
                 if x.get("post", {}).get("author", {}).get("did") == did and not x.get("reason")]
        times = [t for t in times if t and t <= now]
        row.update(sampled_posts=len(times), sampled_posts_last_24h=sum(t >= now-timedelta(days=1) for t in times),
                   latest_post_at=max(times).isoformat() if times else "")
    except Exception as exc:
        row["error"] = f"{type(exc).__name__}: {str(exc)[:200]}"
    return row


def write_csv(path, rows, fields=None):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fields = fields or list(dict.fromkeys(k for row in rows for k in row))
    with path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def build_registry(config, destination):
    import yaml
    sources = yaml.safe_load(Path(config).read_text(encoding="utf-8"))["sources"]
    with ThreadPoolExecutor(max_workers=4) as pool:
        rows = list(pool.map(verify_source, sources))
    write_csv(destination, rows)
    return rows
