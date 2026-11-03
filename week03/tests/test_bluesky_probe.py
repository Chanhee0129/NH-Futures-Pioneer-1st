"""Offline synthetic protocol tests; these do not establish live latency."""
import asyncio
import json
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, urlparse

import pytest

from week03.src.retrieval.bluesky_client import parse_event, subscription_url, timestamp
from week03.src.retrieval.event_filter import classify
from week03.src.retrieval.latency_metrics import distribution, seconds_between
from week03.src.retrieval.probe import stream_probe
from week03.src.retrieval.source_registry import verify_source
from week03.src.retrieval.article_audit import allowed_url, publication_metadata, audit


def message(seq=10, **overrides):
    p = {"$type": "network.bsky.jetstream.subscribeEvents#commit", "seq": seq,
         "did": "did:plc:test", "rkey": str(seq), "rev": "rev1", "operation": "create",
         "collection": "app.bsky.feed.post", "time": "2026-11-03T01:00:01Z",
         "record": {"text": "Iran announces oil sanctions", "createdAt": "2026-11-03T01:00:00Z"}}
    p.update(overrides)
    return json.dumps({"$type": "message", "payload": p})


def test_documented_v2_parsing_and_time():
    row = parse_event(message(), datetime(2026,11,3,1,0,2,tzinfo=timezone.utc))
    assert row["did"] == "did:plc:test"
    assert row["text"] == "Iran announces oil sanctions"
    assert row["jetstream_time_us"] == 1793667601000000
    assert seconds_between(row["local_received_at"], row["post_created_at"]) == 2
    assert row["jetstream_time_us_origin"] == "DERIVED_FROM_V2_PAYLOAD_TIME"


@pytest.mark.parametrize("raw", ["{", "{}", "[]", '{"payload": []}'])
def test_bad_json(raw):
    with pytest.raises(ValueError):
        parse_event(raw)


@pytest.mark.parametrize("value", [None, "bad", "2026-11-03", "2026-11-03T01:00:00"])
def test_unknown_or_unzoned_time(value):
    assert timestamp(value) is None


def test_kst_and_dst_independent_utc():
    assert timestamp("2026-11-03T10:00:00+09:00") == timestamp("2026-11-03T01:00:00Z")
    assert timestamp("2026-11-03T01:00:00-05:00") == timestamp("2026-11-03T06:00:00Z")


def test_missing_created_at_delete_and_updates():
    assert parse_event(message(record={"text":"news"}))["post_created_at"] is None
    assert parse_event(message(operation="delete", record=None))["operation"] == "delete"
    assert parse_event(message(operation="update"))["operation"] == "update"


def test_witnessed_time_preserved_separately_from_display_time():
    row = parse_event(message(witnessedAt="2026-11-03T01:00:03Z"))
    assert row["jetstream_witnessed_at"] != row["jetstream_time"]


def test_cursor_gap_control_message():
    row = parse_event(json.dumps({"payload":{"$type":"network.bsky.jetstream.subscribeEvents#info", "name":"OutdatedCursor"}}))
    assert row == {"control":"info", "name":"OutdatedCursor"}


def test_links_reply_quote_repost():
    record={"text":"Iran", "reply":{"root":{}}, "embed":{"$type":"app.bsky.embed.recordWithMedia", "media":{
        "external":{"uri":"https://reuters.com/world/a"}}}, "facets":[{"features":[
            {"$type":"app.bsky.richtext.facet#link","uri":"https://reuters.com/world/a"},
            {"$type":"app.bsky.richtext.facet#link","uri":"javascript:alert(1)"}]}]}
    row=parse_event(message(record=record))
    assert row["post_kind"] == "reply_quote"
    assert row["links"] == ["https://reuters.com/world/a"]
    assert parse_event(message(collection="app.bsky.feed.repost"))["post_kind"] == "repost"


def test_parameters_are_v2_and_cursor_inclusive():
    q=parse_qs(urlparse(subscription_url(dids=["did:plc:test"],cursor=10)).query)
    assert q == {"collections":["app.bsky.feed.post"],"kinds":["commit"],"dids":["did:plc:test"],"cursor":["10"]}


@pytest.mark.parametrize("url", ["ws://localhost/subscribe", "wss://evil.example/xrpc/network.bsky.jetstream.subscribeEvents",
                                  "wss://jetstream.us-east.bsky.network/subscribe"])
def test_unknown_endpoint_blocked(url):
    with pytest.raises(ValueError):
        subscription_url(url)


@pytest.mark.parametrize("text,trusted,label", [
    ("Iran announces new oil export sanctions", True,"RELEVANT_DIRECT"),
    ("Iran announces new oil export sanctions", False,"UNVERIFIED"),
    ("I think Trump might attack Iran", True,"RELEVANT_INDIRECT"),
    ("Rumor: military retaliation", True,"RELEVANT_INDIRECT"),
    ("My cooking recipe", True,"IRRELEVANT"),
    ("Senate background explainer", True,"RELEVANT_INDIRECT"),
])
def test_keywords_are_not_fact_verification(text,trusted,label):
    assert classify(text,trusted,["https://reuters.com/article"])["relevance"] == label


def test_negative_and_missing_delays_never_zero_imputed():
    r=distribution([None,-3,0,5,30,60])
    assert r["n_valid_nonnegative"] == 4 and r["n_negative"] == 1 and r["n_missing"] == 1
    assert r["within_5s_fraction"] == .5 and r["median"] == 17.5
    assert distribution([])["p99"] is None
    assert seconds_between("2026-11-03T01:00:00Z","2026-11-03T01:00:02Z") == -2


class FakeSocket:
    subprotocol="xrpc.v1.json"
    def __init__(self, frames): self.frames=iter(frames)
    async def __aenter__(self): return self
    async def __aexit__(self,*args): return False
    async def recv(self):
        try: value=next(self.frames)
        except StopIteration: raise ConnectionError("mock_disconnect")
        if isinstance(value,Exception): raise value
        return value


def test_reconnect_cursor_dedup_filter_and_outputs(tmp_path):
    urls=[]
    calls=iter([[message(),message(),ConnectionError("lost")],
                [message(),message(11),message(12,did="did:plc:unexpected"),message(13,operation="delete"),"{bad"]])
    def connect(url,**kwargs):
        urls.append(url)
        assert kwargs["proxy"] is None and kwargs["ping_timeout"] == 10
        return FakeSocket(next(calls))
    result=asyncio.run(stream_probe("targeted",[{"did":"did:plc:test","name":"Test","status":"VERIFIED_DOMAIN_IDENTITY"}],
        tmp_path,tmp_path/"private",seconds=.1,max_reconnects=1,connector=connect,retry_delay=0))
    assert "cursor=10" in urls[1]
    assert result["posts"] == 2 and result["counters"]["duplicate_events"] == 2
    assert result["counters"]["unexpected_did"] == 1
    assert result["counters"]["invalid_json_or_schema"] == 1
    assert result["status"] == "PARTIAL"
    assert (tmp_path/"targeted_summary.json").exists()
    public=(tmp_path/"targeted_posts.csv").read_text()
    assert "did:plc:test" not in public and "announces" not in public


def test_connection_error_bounded(tmp_path):
    calls=[]
    def fail(*args,**kwargs):
        calls.append(1);raise OSError("DNS unavailable")
    result=asyncio.run(stream_probe("broad",[],tmp_path,tmp_path/"private",seconds=.1,
        connector=fail,max_reconnects=2,retry_delay=0))
    assert len(calls)==3 and result["posts"] == 0 and result["status"] == "PARTIAL"


def test_no_verified_dids_does_not_subscribe_all(tmp_path):
    assert asyncio.run(stream_probe("targeted",[],tmp_path,tmp_path))["status"] == "NO_VERIFIED_DIDS"


@pytest.mark.parametrize("backlink,profile_handle,status", [
    (True,"news.example","VERIFIED_DOMAIN_IDENTITY"),
    (False,"news.example","UNVERIFIED_ACCOUNT"),
    (True,"fake.bsky.social","UNVERIFIED_ACCOUNT")])
def test_source_identity_bidirectional(backlink,profile_handle,status):
    def fetch(url):
        if "resolveHandle" in url: return {"did":"did:plc:test"}
        if "getProfile" in url: return {"did":"did:plc:test","handle":profile_handle}
        if "plc.directory" in url: return {"id":"did:plc:test","alsoKnownAs":["at://news.example"] if backlink else []}
        return {"feed":[]}
    r=verify_source({"name":"News","handle":"news.example","official_domain":"news.example"},fetch)
    assert r["status"] == status


def test_article_publication_not_modified_date():
    html='<script type="application/ld+json">'+json.dumps({"@type":"NewsArticle",
        "datePublished":"2026-11-03T00:00:00Z","dateModified":"2026-11-03T02:00:00Z"})+'</script>'
    assert publication_metadata(html)["published_at"] == "2026-11-03T00:00:00+00:00"
    assert publication_metadata('<meta property="article:modified_time" content="2026-11-03T00:00:00Z">')["published_at"] is None


def test_article_unknown_and_conflicting_dates():
    assert publication_metadata('<meta property="article:published_time" content="2026-11-03">')["published_at"] is None
    html=''.join('<meta property="article:published_time" content="'+v+'">' for v in
                 ["2026-11-03T00:00:00Z","2026-11-03T01:00:00Z"])
    assert publication_metadata(html)["status"] == "CONFLICTING_PUBLICATION_TIMES"


@pytest.mark.parametrize("url", ["http://reuters.com/a","https://127.0.0.1/a","https://reuters.com.evil.org/a", "file:///a",
                                 "https://reuters.com:not-a-port/a", "https://[invalid/a"])
def test_article_url_safety(url):
    assert not allowed_url(url)


def test_no_articles_does_not_invent_times(tmp_path):
    result=audit(tmp_path,tmp_path)
    assert result["publisher_timestamp_confirmed"] == 0
    assert result["news_to_local"]["mean"] is None
    assert (tmp_path/"source_quality_audit.csv").exists()
