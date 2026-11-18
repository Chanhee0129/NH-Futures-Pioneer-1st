"""Market data: ingestion, de-duplication, ordering, staleness, candles, time zones, file-tail recovery."""
import json
from datetime import datetime, timedelta, timezone

from week05.terminal.backend.market import MarketBook, cme_fx_session, normalize, resample
from week05.terminal.backend.util import JsonlTail, parse_ts
from week05.terminal.tests.conftest import AT, get
from week05.terminal.tests.fixtures import append_live, fa, fb

UTC = timezone.utc
T0 = datetime(2026, 11, 18, 7, 0, 0, tzinfo=UTC)


def test_live_ticks_are_ingested_and_normalized(client):
    body = get(client, '/api/market/snapshot')
    rows = {r['instrument']: r for r in body['data']['instruments']}
    assert set(rows) == {'6BZ26', 'M6BZ26'}
    for r in rows.values():
        q, t = r['quote'], r['last_trade']
        assert q['bid'] < q['ask'] and q['source'] == 'NH_WS_FB' and q['last'] is None
        assert t['last'] is not None and t['source'] == 'NH_WS_FA' and t['volume'] == 2.0
        for key in ('event_id', 'event_type', 'instrument', 'exchange', 'event_time_utc', 'received_at_utc',
                    'processed_at_utc', 'source', 'sequence_number', 'schema_version', 'bid', 'ask', 'bid_size',
                    'ask_size', 'exchange_timestamp', 'receive_timestamp'):
            assert key in t, key
        assert t['exchange_timestamp'] is None  # NH sends no dated exchange timestamp: null, not a guess
        assert r['spread_ticks'] == 1.0


def test_duplicate_messages_are_dropped(client):
    counts = client.app.state.src.book.counts
    assert counts['duplicate_dropped'] == 2  # one flagged by the collector, one identical unflagged trade
    book = MarketBook()
    rec = fa('6BZ26', T0, 1.32, 2, 102)
    first, _ = book.ingest(rec)
    again, candle = book.ingest(json.loads(json.dumps(rec)))
    assert first is not None and again is None and candle is None
    assert book.candles['6BZ26'][int(T0.timestamp())]['volume'] == 2.0


def test_out_of_order_trade_is_kept_out_of_candles(client):
    src = client.app.state.src
    assert src.book.counts['trade_excluded_from_candles'] == 1
    candles = get(client, '/api/market/candles?instrument=6BZ26')['data']
    assert candles and max(c['high'] for c in candles) < 2.0  # the 9.9999 late print never reached a bar


def test_late_trade_inside_a_minute_updates_range_but_not_close():
    book = MarketBook()
    book.ingest(fa('6BZ26', T0 + timedelta(seconds=10), 1.3200, 1, 1))
    book.ingest(fa('6BZ26', T0 + timedelta(seconds=40), 1.3204, 1, 2))
    book.ingest(fa('6BZ26', T0 + timedelta(seconds=20), 1.3210, 1, 3))  # arrives late, earlier source time
    c = book.candles['6BZ26'][int(T0.timestamp())]
    assert (c['open'], c['high'], c['low'], c['close'], c['volume']) == (1.3200, 1.3210, 1.3200, 1.3204, 3.0)


def test_stale_disconnected_closed_and_no_data_are_distinct():
    book = MarketBook()
    assert book.feed_status(AT, True, False)['status'] == 'NO_DATA'
    book.ingest(fb('6BZ26', AT - timedelta(seconds=2), 1.32))
    assert book.feed_status(AT, True, False)['status'] == 'LIVE'
    assert book.feed_status(AT + timedelta(seconds=30), True, False)['status'] == 'STALE'
    assert book.feed_status(AT + timedelta(seconds=30), False, False)['status'] == 'DISCONNECTED'
    saturday = datetime(2026, 11, 21, 12, 0, tzinfo=UTC)
    assert book.feed_status(saturday, True, False)['status'] == 'MARKET_CLOSED'
    assert book.feed_status(AT, None, True)['status'] == 'SNAPSHOT'


def test_candles_are_built_without_interpolation():
    book = MarketBook()
    for sec, price, qty in ((1, 1.3200, 2), (20, 1.3206, 1), (50, 1.3198, 4)):
        book.ingest(fa('6BZ26', T0 + timedelta(seconds=sec), price, qty, sec))
    book.ingest(fa('6BZ26', T0 + timedelta(minutes=3, seconds=5), 1.3201, 1, 99))
    rows = book.candles_for('6BZ26')
    assert [r['time'] for r in rows] == [int(T0.timestamp()), int(T0.timestamp()) + 180]  # minutes 1-2: no bar invented
    first = rows[0]
    assert (first['open'], first['high'], first['low'], first['close'], first['volume'], first['trades']) == \
        (1.3200, 1.3206, 1.3198, 1.3198, 7.0, 3)
    five = resample(rows, 5)
    assert len(five) == 1 and five[0]['open'] == 1.3200 and five[0]['close'] == 1.3201 and five[0]['volume'] == 8.0


def test_engine_bar_flags_reach_the_chart(client, scene):
    rows = {c['time']: c for c in get(client, '/api/market/candles?instrument=6BZ26')['data']}
    confirmed = int((scene['release'] - timedelta(minutes=10)).timestamp())
    invalid = int((scene['release'] - timedelta(minutes=9)).timestamp())
    assert rows[confirmed]['engine_confirmed'] is True and rows[confirmed]['engine_bar']['close'] == 1.32
    assert rows[invalid]['engine_invalidated'] is True and rows[invalid]['engine_confirmed'] is False


def test_time_zone_conversion_and_sessions():
    rec = fa('6BZ26', T0, 1.32, 1, 1)
    assert rec['body']['ko_exec_tm'] == '160000' and rec['body']['ko_trd_dt'] == '20261118'  # 07:00 UTC = 16:00 KST
    tick = normalize(rec, T0)
    assert parse_ts(tick['event_time_utc']) == T0
    assert parse_ts('2026-11-18 07:00:00+00:00') == parse_ts('2026-11-18T16:00:00+09:00')
    assert cme_fx_session(datetime(2026, 11, 20, 21, 59, tzinfo=UTC)) == 'OPEN'            # Fri 15:59 CST
    assert cme_fx_session(datetime(2026, 11, 20, 22, 0, tzinfo=UTC)) == 'MARKET_CLOSED'   # Fri 16:00 CST
    assert cme_fx_session(datetime(2026, 11, 22, 23, 0, tzinfo=UTC)) == 'OPEN'            # Sun 17:00 CST
    assert cme_fx_session(datetime(2026, 7, 15, 21, 30, tzinfo=UTC)) == 'MARKET_CLOSED'   # daily break, CDT (DST)


def test_candles_reject_bad_interval_and_unknown_feed(client):
    assert client.get('/api/market/candles?interval=2m').status_code == 400
    assert client.get('/api/market/snapshot?instrument=ESZ26').status_code == 404


def test_tail_resumes_after_partial_line_and_truncation(tmp_path):
    path = tmp_path / 'x.jsonl'
    path.write_text('{"a": 1}\n{"a": 2', encoding='utf-8')
    tail = JsonlTail(path)
    assert tail.read_new() == [{'a': 1}]           # half-written line is held back
    with path.open('a', encoding='utf-8') as f:
        f.write('}\nnot json\n')
    assert tail.read_new() == [{'a': 2}] and tail.bad_lines == 1
    assert tail.read_new() == []
    path.write_text('{"a": 9}\n', encoding='utf-8')  # file replaced (collector restart)
    assert tail.read_new() == [{'a': 9}]


def test_new_ticks_after_start_are_published_once(client, scene):
    src, bus = client.app.state.src, client.app.state.bus
    before = bus.seq
    assert not [e for e in bus.ring if e['channel'] == 'market_tick']  # backfill is silent
    append_live(scene, scene['at'], scene['at'] + timedelta(seconds=30))
    src.poll()
    new, _, _ = bus.since(before)
    ticks = [e for e in new if e['channel'] == 'market_tick']
    candles = [e for e in new if e['channel'] == 'candle_update']
    assert ticks and candles and all(e['seq'] > before for e in new)
    assert len(ticks) <= 4  # coalesced: at most one quote + one trade per symbol per pass
    seq = bus.seq
    src.poll()
    assert bus.seq == seq  # nothing new in the file -> nothing re-published
