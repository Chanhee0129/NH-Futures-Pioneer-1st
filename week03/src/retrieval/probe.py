"""Bounded read-only experiments, independent of PECO trading processes.

python -m week03.src.retrieval.probe --help
"""
from __future__ import annotations

import argparse
import asyncio
import csv
import hashlib
import json
import platform
import secrets
import time
from collections import Counter
from pathlib import Path

from .bluesky_client import ENDPOINT, connection_test, parse_event, subscription_url, timestamp, utcnow
from .event_filter import classify
from .latency_metrics import seconds_between, summarize
from .source_registry import build_registry, write_csv

ROW_FIELDS = ["sample_id", "experiment", "data_type", "source", "trusted", "post_kind",
              "post_created_at", "jetstream_time", "jetstream_witnessed_at", "jetstream_time_us", "jetstream_time_us_origin",
              "local_received_at", "post_latency_seconds", "jetstream_latency_seconds",
              "backlog_or_preconnection", "clock_warning", "link_count", "relevance", "topics"]


def save_json(path, data):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


async def stream_probe(name, registry, out, private, seconds=600, endpoint=ENDPOINT,
                       max_reconnects=2, max_events=100000, sample_limit=20,
                       connector=None, retry_delay=1):
    import websockets
    connector = connector or websockets.connect
    trusted = {r["did"]: r["name"] for r in registry if r["status"] == "VERIFIED_DOMAIN_IDENTITY"}
    dids = tuple(trusted) if name == "targeted" else ()
    if name == "targeted" and not dids:
        return {"status": "NO_VERIFIED_DIDS", "rows": []}
    salt = secrets.token_bytes(32)
    rows, private_samples, seen, authors, counters = [], [], set(), set(), Counter()
    source_counts = Counter()
    connections, last_seq, last_message_at = [], None, None
    started, mono_start = utcnow(), time.monotonic()
    deadline = mono_start + seconds
    attempt, connected_seconds, stop_reason = 0, 0.0, "DURATION_COMPLETE"
    while time.monotonic() < deadline and attempt <= max_reconnects:
        opened = None
        connection = {"attempt": attempt, "resume_cursor": last_seq,
                      "started_at": utcnow().isoformat()}
        try:
            uri = subscription_url(endpoint, dids, last_seq)
            async with connector(uri, subprotocols=["xrpc.v1.json"], proxy=None,
                                 open_timeout=min(15, max(.01, deadline-time.monotonic())),
                                 close_timeout=2, ping_interval=20, ping_timeout=10,
                                 max_size=1048576, max_queue=16) as ws:
                opened, opened_mono = utcnow(), time.monotonic()
                connection.update(connected_at=opened.isoformat(), subprotocol=ws.subprotocol)
                while time.monotonic() < deadline:
                    try:
                        frame = await asyncio.wait_for(ws.recv(), timeout=min(5, max(.01, deadline-time.monotonic())))
                    except asyncio.TimeoutError:
                        counters["idle_checks"] += 1
                        continue  # websockets ping/pong checks transport liveness, even on quiet feeds
                    received = utcnow()  # BEFORE JSON parsing and file writes
                    last_message_at = received.isoformat()
                    counters["frames"] += 1
                    try:
                        post = parse_event(frame, received)
                    except (ValueError, TypeError, KeyError, AttributeError):
                        counters["invalid_json_or_schema"] += 1
                        continue
                    if not post:
                        counters["non_post"] += 1
                        continue
                    if "control" in post:
                        counters["control_"+post["name"]] += 1
                        continue
                    seq = post["seq"]
                    if isinstance(seq, int):
                        last_seq = max(seq, last_seq or 0)
                    key = tuple(post["event_key"])
                    if key in seen:
                        counters["duplicate_events"] += 1
                        continue
                    seen.add(key)
                    if len(seen) >= max_events:
                        stop_reason = "EVENT_LIMIT_REACHED"
                        deadline = time.monotonic()
                        break
                    if dids and post["did"] not in dids:
                        counters["unexpected_did"] += 1
                        continue
                    if post["operation"] != "create" or post["post_kind"] == "repost":
                        counters[post["operation"] + "_or_repost"] += 1
                        continue
                    is_trusted = post["did"] in trusted
                    classification = classify(post["text"], is_trusted, post["links"])
                    digest = hashlib.sha256(salt + json.dumps(key).encode()).hexdigest()[:20]
                    authors.add(hashlib.sha256(salt + post["did"].encode()).hexdigest())
                    post_delay = seconds_between(post["local_received_at"], post["post_created_at"])
                    event_delay = seconds_between(post["local_received_at"], post["jetstream_time"])
                    event_at = timestamp(post["jetstream_time"])
                    row = {"sample_id": digest, "experiment": name, "data_type": "REAL_OBSERVATION",
                           "source": trusted.get(post["did"], "ANONYMOUS_PUBLIC_AUTHOR"),
                           "trusted": is_trusted, "post_kind": post["post_kind"],
                           **{k: post[k] for k in ("post_created_at", "jetstream_time", "jetstream_witnessed_at", "jetstream_time_us",
                                                  "jetstream_time_us_origin", "local_received_at")},
                           "post_latency_seconds": post_delay, "jetstream_latency_seconds": event_delay,
                           "backlog_or_preconnection": event_at is None or event_at < opened,
                           "clock_warning": any(x is not None and x < 0 for x in (post_delay, event_delay)),
                           "link_count": len(post["links"]), "relevance": classification["relevance"],
                           "topics": ";".join(classification["topics"])}
                    rows.append(row)
                    source_counts[row["source"]] += 1
                    if classification["relevance"] != "IRRELEVANT" and len(private_samples) < sample_limit:
                        private_samples.append(dict(post, sample_id=digest, experiment=name,
                                                    classification=classification, source=row["source"]))
                connection["end_reason"] = stop_reason
        except Exception as exc:
            counters["connection_errors"] += 1
            connection["error"] = {"type": type(exc).__name__, "message": str(exc)[:500]}
            stop_reason = "CONNECTION_ERROR"
        finally:
            if opened:
                connected_seconds += time.monotonic()-opened_mono
            connection["completed_at"] = utcnow().isoformat()
            connections.append(connection)
        if time.monotonic() >= deadline:
            break
        attempt += 1
        if attempt <= max_reconnects:
            await asyncio.sleep(min(retry_delay*attempt, max(0, deadline-time.monotonic())))
    ended = utcnow()
    elapsed = time.monotonic()-mono_start
    result = {"experiment": name, "started_at": started.isoformat(), "ended_at": ended.isoformat(),
              "requested_seconds": seconds, "elapsed_seconds": elapsed, "connected_seconds": connected_seconds,
              "status": "COMPLETE" if elapsed >= seconds and connected_seconds >= seconds-5
                  and not counters["control_OutdatedCursor"] and not counters["control_FutureCursor"] else "PARTIAL",
              "stop_reason": stop_reason, "connections": connections, "counters": dict(counters),
              "last_seq": last_seq, "last_message_at": last_message_at,
              "unique_authors": len(authors), "source_counts": dict(source_counts),
              "duplicate_event_fraction": counters["duplicate_events"]/max(1, counters["frames"]),
              "private_sample_count": len(private_samples), **summarize(rows)}
    write_csv(Path(out)/f"{name}_posts.csv", rows, ROW_FIELDS)
    private_path = Path(private)/f"{name}_review_samples.jsonl"
    private_path.parent.mkdir(parents=True, exist_ok=True)
    with private_path.open("w", encoding="utf-8") as f:
        for post in private_samples:
            f.write(json.dumps(post, ensure_ascii=False) + "\n")
    save_json(Path(out)/f"{name}_summary.json", result)
    return dict(result, rows=rows)


async def run_pair(args):
    import yaml
    config = yaml.safe_load(Path(args.config).read_text(encoding="utf-8"))
    args.seconds = args.seconds if args.seconds is not None else config["duration_seconds"]
    args.endpoint = args.endpoint or config["endpoint"]
    if not 1 <= args.seconds <= 600 or not 0 <= config["max_reconnects"] <= 3:
        raise ValueError("Bounded diagnostic only: 1..600 seconds, 0..3 reconnects")
    if not 1 <= config["max_events_per_stream"] <= 100000 or not 0 <= config["max_private_samples_per_stream"] <= 20:
        raise ValueError("Maximum 100000 event metadata rows / 20 private samples per stream")
    if (config["ping_interval_seconds"], config["ping_timeout_seconds"]) != (20, 10):
        raise ValueError("This probe fixes transport heartbeat at 20s / 10s")
    with Path(args.registry).open(encoding="utf-8") as f:
        registry = list(csv.DictReader(f))
    out, private = Path(args.out), Path(args.private)
    runtime = (Path(__file__).resolve().parents[2]/"runtime").resolve()
    if runtime not in private.resolve().parents:
        raise ValueError("Private samples must be inside ignored week03/runtime/")
    out.mkdir(parents=True, exist_ok=True)
    if (out/"latency_summary.json").exists():
        raise ValueError("Use a new output folder; existing results must not be overwritten")
    manifest = {"started_at": utcnow().isoformat(), "platform": platform.platform(),
                "python": platform.python_version(), "endpoint": args.endpoint,
                "duration_seconds": args.seconds, "data_type": "REAL_OBSERVATION",
                "mode": "READ_ONLY_FEASIBILITY", "nh_calls": 0, "llm_calls": 0,
                "rules_version": "peco-news-diagnostic-v1", "verified_dids": [r["did"] for r in registry
                    if r["status"] == "VERIFIED_DOMAIN_IDENTITY"],
                "raw_storage": "bounded relevant samples in ignored runtime; no whole-stream content saved",
                "article_published_at": "not_inferred_from_post_or_jetstream_time"}
    manifest["config"] = config
    manifest["code_sha256"] = {p.name: hashlib.sha256(p.read_bytes()).hexdigest()
                               for p in Path(__file__).parent.glob("*.py")}
    save_json(out/"run_manifest.json", manifest)
    if not manifest["verified_dids"]:
        raise ValueError("No verified DID: run registry audit first; targeted stream must not broaden silently")
    results = await asyncio.gather(*(stream_probe(name, registry, out, private, args.seconds, args.endpoint,
                                    config["max_reconnects"], config["max_events_per_stream"],
                                    config["max_private_samples_per_stream"])
                                    for name in ("broad", "targeted")))
    rows = [r for result in results for r in result.pop("rows")]
    write_csv(out/"received_posts.csv", rows, ROW_FIELDS)
    write_csv(out/"relevant_events.csv", [r for r in rows if r["relevance"] != "IRRELEVANT"], ROW_FIELDS)
    summary = {"data_type": "REAL_OBSERVATION", "experiments": results,
               "cross_stream_policy": "overlapping subscriptions; do not add counts as unique network posts",
               "original_news_latency": {"status": "PENDING_MANUAL_AUDIT", "verified_count": 0}}
    save_json(out/"latency_summary.json", summary)
    print(json.dumps({r["experiment"]: {k:r[k] for k in ("status", "posts", "trusted_relevant_posts", "connected_seconds")}
                      for r in results}, indent=2), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    registry = sub.add_parser("registry", help="Verify candidate domain/DID identity and sample activity")
    registry.add_argument("--config", default="week03/config/bluesky_sources.yaml")
    registry.add_argument("--out", required=True)
    connect = sub.add_parser("connect", help="Live DNS/TLS/WS/JSON test; public read-only")
    connect.add_argument("--endpoint", default=ENDPOINT)
    connect.add_argument("--out", required=True)
    run = sub.add_parser("run", help="Simultaneous broad diagnostic and verified DID subscription")
    run.add_argument("--registry", required=True)
    run.add_argument("--seconds", type=int, help="1..600; config defaults to600")
    run.add_argument("--endpoint", help="Official v2 endpoint; defaults to config")
    run.add_argument("--config", default="week03/config/bluesky_probe.yaml")
    run.add_argument("--out", required=True)
    run.add_argument("--private", required=True, help="New directory underneath ignored week03/runtime/")
    args = parser.parse_args()
    if args.command == "registry":
        rows = build_registry(args.config, args.out)
        print(json.dumps({"verified":sum(r["status"] == "VERIFIED_DOMAIN_IDENTITY" for r in rows), "candidates":len(rows)}))
    elif args.command == "connect":
        result = asyncio.run(connection_test(args.endpoint))
        save_json(args.out, result)
        print(json.dumps(result))
    else:
        asyncio.run(run_pair(args))


if __name__ == "__main__":
    main()
