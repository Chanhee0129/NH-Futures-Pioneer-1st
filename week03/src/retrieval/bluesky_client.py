"""Official Jetstream v2 JSON client. No authentication, proxies or order APIs."""
from __future__ import annotations

import asyncio
import json
import socket
import ssl
import time
from datetime import datetime, timezone
from urllib.parse import urlencode, urlparse

ENDPOINT = "wss://jetstream.us-east.bsky.network/xrpc/network.bsky.jetstream.subscribeEvents"
OFFICIAL_HOSTS = {"jetstream.us-east.bsky.network", "jetstream.us-west.bsky.network"}
UTC = timezone.utc


def utcnow():
    return datetime.now(UTC)


def timestamp(value):
    if not isinstance(value, str):
        return None
    try:
        result = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return result.astimezone(UTC) if result.tzinfo else None
    except (ValueError, OverflowError):
        return None


def subscription_url(endpoint=ENDPOINT, dids=(), cursor=None):
    parsed = urlparse(endpoint)
    if (parsed.scheme != "wss" or parsed.hostname not in OFFICIAL_HOSTS
            or parsed.path != "/xrpc/network.bsky.jetstream.subscribeEvents"
            or parsed.query or parsed.username or parsed.port not in (None, 443)):
        raise ValueError("Only documented public Jetstream v2 endpoints allowed")
    if len(dids) > 10000 or any(not x.startswith("did:") for x in dids):
        raise ValueError("Invalid DID filter")
    params = [("collections", "app.bsky.feed.post"), ("kinds", "commit")]
    params.extend(("dids", did) for did in sorted(set(dids)))
    if cursor is not None:
        params.append(("cursor", str(cursor)))
    return endpoint + "?" + urlencode(params)


def links_from(record):
    links = []
    for facet in record.get("facets", []):
        for feature in facet.get("features", []):
            if feature.get("$type") == "app.bsky.richtext.facet#link":
                links.append(feature.get("uri", ""))
    embed = record.get("embed", {})
    for item in (embed, embed.get("media", {})):
        links.append(item.get("external", {}).get("uri", ""))
    return list(dict.fromkeys(x for x in links if isinstance(x, str)
                             and urlparse(x).scheme in ("https", "http")))


def parse_event(frame, received_at=None):
    """Return post metadata; distinguish v2 server time from client-createdAt.

    v2 does NOT supply time_us. jetstream_time_us is an explicitly derived
    normalization of payload.time, never a political-event occurrence time.
    Updates/deletes are observable but aren't new-post latency observations.
    """
    message = json.loads(frame)
    if not isinstance(message, dict):
        raise ValueError("Expected JSON object")
    event = message.get("payload")
    if not isinstance(event, dict):
        raise ValueError("Expected documented v2 payload envelope")
    kind = event.get("$type", "").rsplit("#", 1)[-1]
    if kind == "info":
        return {"control": "info", "name": event.get("name", "UNKNOWN")}
    if kind != "commit":
        return None
    collection = event.get("collection")
    if collection not in ("app.bsky.feed.post", "app.bsky.feed.repost"):
        return None
    did, rkey = event.get("did"), event.get("rkey")
    if not isinstance(did, str) or not did.startswith("did:") or not rkey:
        raise ValueError("Missing record identity")
    operation = event.get("operation")
    if operation not in ("create", "update", "delete"):
        raise ValueError("Invalid operation")
    record = event.get("record") or {}
    event_time = timestamp(event.get("time"))
    received = received_at or utcnow()
    embed_type = record.get("embed", {}).get("$type", "")
    quote = embed_type in ("app.bsky.embed.record", "app.bsky.embed.recordWithMedia")
    return {
        "uri": f"at://{did}/{collection}/{rkey}", "did": did,
        "seq": event.get("seq"), "cursor": event.get("cursor", event.get("seq")),
        "event_key": [did, collection, rkey, event.get("rev"), operation],
        "operation": operation, "collection": collection,
        "post_kind": "repost" if collection.endswith("repost") else
            "reply_quote" if quote and record.get("reply") else
            "quote" if quote else "reply" if record.get("reply") else "original",
        "text": record.get("text", ""), "links": links_from(record),
        "post_created_at": record.get("createdAt"),
        "jetstream_time": event.get("time"),
        "jetstream_witnessed_at": event.get("witnessedAt"),
        "jetstream_time_us": int(event_time.timestamp() * 1000000) if event_time else None,
        "jetstream_time_us_origin": "DERIVED_FROM_V2_PAYLOAD_TIME",
        "local_received_at": received.isoformat(),
    }


async def connection_test(endpoint=ENDPOINT):
    import websockets
    url = subscription_url(endpoint)
    host = urlparse(endpoint).hostname
    result = {"started_at": utcnow().isoformat(), "endpoint": endpoint,
              "data_type": "REAL_OBSERVATION", "stages": {}, "status": "FAIL"}
    stage = "dns"
    try:
        start = time.monotonic()
        addresses = await asyncio.to_thread(socket.getaddrinfo, host, 443, type=socket.SOCK_STREAM)
        result["stages"][stage] = {"ok": True, "addresses": sorted({x[4][0] for x in addresses}),
                                   "seconds": time.monotonic() - start}
        stage = "tls"
        def tls_check():
            with socket.create_connection((host, 443), timeout=10) as sock:
                with ssl.create_default_context().wrap_socket(sock, server_hostname=host) as tls:
                    return {"ok": True, "version": tls.version()}
        result["stages"][stage] = await asyncio.to_thread(tls_check)
        stage = "websocket"
        async with websockets.connect(url, subprotocols=["xrpc.v1.json"], proxy=None,
                                      open_timeout=15, close_timeout=3,
                                      ping_interval=20, ping_timeout=10, max_size=1048576) as ws:
            result["stages"][stage] = {"ok": True, "subprotocol": ws.subprotocol}
            stage = "event_json"
            for _ in range(30):
                frame = await asyncio.wait_for(ws.recv(), timeout=20)
                event = parse_event(frame, utcnow())
                if event and "control" not in event:
                    result["stages"][stage] = {"ok": True, "operation": event["operation"],
                        "seq": event["seq"], "jetstream_time": event["jetstream_time"],
                        "local_received_at": event["local_received_at"],
                        "post_created_at": event["post_created_at"],
                        "collection": event["collection"]}
                    result["status"] = "PASS"
                    break
            else:
                raise ValueError("No post event in 30 messages")
    except Exception as exc:
        result["stages"][stage] = {"ok": False, "error_type": type(exc).__name__, "error": str(exc)[:500]}
    result["completed_at"] = utcnow().isoformat()
    return result
