"""Gamma collector: recording, honest timestamps, failure handling, stop, and reading the history back."""
from datetime import datetime, timedelta, timezone
import json

import pytest

from week03.competition.research import gamma_collector as gc
from week03.competition.research import polymarket

UTC = timezone.utc


class Clock:
    def __init__(self):
        self.at = datetime(2026, 11, 12, 8, 0, 0, tzinfo=UTC)

    def __call__(self):
        return self.at

    def sleep(self, seconds):
        self.at += timedelta(seconds=seconds)


def gamma_row(market_id, p, closed=False):
    return {'id': market_id, 'question': 'q' + market_id, 'outcomePrices': json.dumps([str(p), str(round(1 - p, 4))]),
            'bestBid': p - 0.005, 'bestAsk': p + 0.005, 'lastTradePrice': p, 'spread': 0.01, 'volume24hr': 1000.0,
            'liquidityNum': 50000.0, 'updatedAt': '2026-11-12T07:59:00Z', 'active': True, 'closed': closed}


def make(tmp_path, responses):
    clock = Clock()
    calls = []

    def opener(url):
        calls.append(url)
        answer = responses.pop(0)
        if isinstance(answer, Exception):
            raise answer
        clock.at += timedelta(milliseconds=300)            # network time: received_at must be after sent_at
        return json.dumps(answer).encode()
    c = gc.Collector(tmp_path, opener=opener, clock=clock, sleep=clock.sleep)
    c.markets = {'1': {'roots': ['MGC'], 'topics': ['fed'], 'question': 'q1'}, '2': {'roots': ['MCL'], 'topics': ['iran'], 'question': 'q2'}}
    c.last_selection = clock()
    return c, clock, calls


def records(tmp_path):
    return [json.loads(line) for p in sorted(tmp_path.glob('gamma_*.jsonl')) for line in p.read_text().splitlines()]


def test_one_request_per_poll_and_every_field_recorded(tmp_path):
    c, clock, calls = make(tmp_path, [[gamma_row('1', 0.855), gamma_row('2', 0.33), gamma_row('999', 0.5)]])
    rec = c.poll()
    assert len(calls) == 1 and 'id=1&id=2' in calls[0] and calls[0].startswith('https://gamma-api.polymarket.com/markets?')
    assert rec['returned'] == 2 and rec['missing'] == []                      # an unrequested id in the answer is ignored
    m = {r['id']: r for r in rec['markets']}
    assert m['1']['prices'] == [0.855, 0.145] and m['1']['best_bid'] == pytest.approx(0.85) and m['1']['last'] == 0.855
    assert datetime.fromisoformat(rec['received_at']) > datetime.fromisoformat(rec['sent_at'])
    assert records(tmp_path)[0]['kind'] == 'poll'


def test_failed_poll_writes_an_error_and_no_prices(tmp_path):
    c, clock, calls = make(tmp_path, [polymarket.PolymarketError('HTTP 503'), [gamma_row('1', 0.5)]])
    assert c.poll() is None and c.errors == 1
    rec = c.poll()
    assert rec['returned'] == 1 and rec['missing'] == ['2']                    # a missing market is listed, never filled in
    kinds = [r['kind'] for r in records(tmp_path)]
    assert kinds == ['poll_error', 'poll']
    series = gc.load_series(tmp_path)
    assert list(series) == ['1'] and len(series['1']) == 1                     # nothing carried forward for market 2


def test_closed_markets_are_no_longer_requested(tmp_path):
    c, clock, calls = make(tmp_path, [[gamma_row('1', 0.99, closed=True), gamma_row('2', 0.3)], [gamma_row('2', 0.31)]])
    c.poll()
    c.poll()
    assert 'id=1' not in calls[1] and 'id=2' in calls[1]


def test_only_allowlisted_hosts_can_be_reached():
    with pytest.raises(polymarket.HostNotAllowedError):
        polymarket.check_url('https://data-api.polymarket.com/trades')
    with pytest.raises(polymarket.HostNotAllowedError):
        polymarket.check_url('https://example.com/markets')
    assert gc.GAMMA_MARKETS.startswith('https://gamma-api.polymarket.com/')


def test_series_uses_receipt_time_not_gamma_update_time(tmp_path):
    c, clock, calls = make(tmp_path, [[gamma_row('1', 0.40)], [gamma_row('1', 0.40)], [gamma_row('1', 0.43)]])
    for _ in range(3):
        c.poll()
        clock.at += timedelta(seconds=60)
    series = gc.load_series(tmp_path)['1']
    received = [datetime.fromisoformat(r['received_at']).timestamp() for r in records(tmp_path)]
    assert [p['t'] for p in series] == received
    assert [p['p'] for p in series] == [0.40, 0.40, 0.43]
    stats = gc.describe({'1': series})['1']
    assert stats['changes'] == 1 and stats['median_abs_change_pp'] == pytest.approx(3.0) and stats['share_of_minutes_with_change'] == 0.5


def test_run_loop_polls_once_a_minute_and_stops_on_the_stop_file(tmp_path):
    answers = [[gamma_row('1', 0.5 + i / 100), gamma_row('2', 0.3)] for i in range(10)]
    c, clock, calls = make(tmp_path, answers)
    original = c.poll

    def poll():
        rec = original()
        if len(calls) == 3:
            (tmp_path / 'STOP').write_text('x')
        return rec
    c.poll = poll
    c.run()
    polls = [r for r in records(tmp_path) if r['kind'] == 'poll']
    assert len(polls) == 3
    gaps = [(datetime.fromisoformat(b['sent_at']) - datetime.fromisoformat(a['sent_at'])).total_seconds() for a, b in zip(polls, polls[1:])]
    assert all(55 <= g <= 65 for g in gaps)
    assert all(datetime.fromisoformat(p['sent_at']).second in (2, 3) for p in polls[1:])     # aligned just after the minute
    status = json.loads((tmp_path / 'status.json').read_text())
    assert status['polls'] == 3 and status['errors'] == 0 and 'stopped' in status
    assert records(tmp_path)[-1]['kind'] == 'stop'


def test_selection_adds_markets_and_never_drops_existing_ones(tmp_path, monkeypatch):
    c, clock, calls = make(tmp_path, [])
    monkeypatch.setattr(polymarket, 'fetch_markets', lambda now, opener=None, errors=None: [])
    monkeypatch.setattr(polymarket, 'match_topics', lambda markets, max_per_root=8: [
        {'market_id': '3', 'root': 'MGC', 'topic': 'fed', 'question': 'q3'},
        {'market_id': '2', 'root': 'MGC', 'topic': 'geo', 'question': 'q2'}])
    assert c.select() == 1
    assert set(c.markets) == {'1', '2', '3'} and c.markets['2']['roots'] == ['MCL', 'MGC']
    saved = json.loads((tmp_path / 'markets.json').read_text())
    assert set(saved['markets']) == {'1', '2', '3'}

    def broken(*a, **k):
        raise polymarket.PolymarketError('gamma down')
    monkeypatch.setattr(polymarket, 'fetch_markets', broken)
    assert c.select() == 0 and set(c.markets) == {'1', '2', '3'}               # a failed refresh keeps the current set


def test_lead_lag_on_collected_series_is_honest_when_data_are_short(tmp_path):
    c, clock, calls = make(tmp_path, [[gamma_row('1', 0.5 + (i % 3) / 100)] for i in range(30)])
    for _ in range(30):
        c.poll()
        clock.at += timedelta(seconds=60)
    series = gc.load_series(tmp_path)['1']
    bars = [{'start': (datetime(2026, 11, 12, 7, 59, tzinfo=UTC) + timedelta(minutes=i)).isoformat(), 'close': 4000 + i % 5} for i in range(40)]
    result = polymarket.lead_lag(series, bars)
    assert result['status'] == polymarket.LEAD_INSUFFICIENT                     # 30 minutes can never verify a lead
