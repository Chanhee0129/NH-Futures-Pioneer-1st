"""H3 (Polymarket) end to end on a fake clock: Gamma files -> Claude view -> H3 decision -> fake broker orders.

Covers LONG, SHORT and WAIT, missing history, stale data, probability reversal, futures not confirming,
LLM UNKNOWN / failure / slow answers, duplicate signals, H1-H3 conflict, order reject, partial fill,
the STOP file, the ownership guard, and that exits never wait for the LLM.
"""
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
import json
import threading
import time as real_time

import pytest

from week03.competition.common import KST, read_jsonl
from week03.competition.event import gamma as gamma_mod, h3 as h3_mod, runner as er, transmission as tm
from week03.competition.execution.machine import TradeMachine
from week03.competition.market.features import build
from week03.competition.strategy.hypotheses import LONG, SHORT, WAIT
from .fakes import Clock, FakeBroker, bars, config, instruments

UTC = timezone.utc
H3CFG = h3_mod.load_h3_config()
FED = '3215008'                                         # "Will the Fed raise 25 bps in December?"


# ---- fixtures ------------------------------------------------------------------------------
def write_gamma(folder, start, minutes, prob, *, market=FED, roots=('MGC',), spread=0.01, liquidity=500000.0, skip=()):
    folder.mkdir(parents=True, exist_ok=True)
    (folder / 'markets.json').write_text(json.dumps({'markets': {market: {'roots': list(roots), 'topics': ['fed_policy'],
                                                                         'question': 'Will the Fed increase rates by 25 bps in December?',
                                                                         'outcomes': ['Yes', 'No'], 'end_date': '2026-12-09T23:59:00+00:00'}}}))
    lines = []
    for i in range(minutes):
        if i in skip:
            continue
        at = start + timedelta(minutes=i, seconds=2)
        p = prob(i) if callable(prob) else prob
        lines.append(json.dumps({'kind': 'poll', 'sent_at': at.isoformat(), 'received_at': (at + timedelta(milliseconds=600)).isoformat(),
                                 'markets': [{'id': market, 'prices': [p, round(1 - p, 4)], 'best_bid': p - spread / 2, 'best_ask': p + spread / 2,
                                              'spread': spread, 'liquidity': liquidity, 'volume_24h': 1e5, 'updated_at': at.isoformat(), 'closed': False}]}))
    (folder / ('gamma_%s.jsonl' % start.astimezone(KST).strftime('%Y%m%d'))).write_text('\n'.join(lines) + '\n')


class FakeAnalyst:
    """Synchronous stand-in with the same view() contract as TransmissionAnalyst."""
    def __init__(self, direction='SHORT', *, usable=True, reason=None):
        self.direction, self.usable, self.reason = direction, usable, reason
        self.stop = threading.Event()
        self.requests = []

    def request(self, market_id, info, observation, assets):
        self.requests.append(market_id)
        return 'CACHED'

    def view(self, market_id, asset, now, question=None):
        if self.reason:
            return None, self.reason
        return ({'direction': self.direction, 'relevance': 'DIRECT', 'thesis': 'higher policy rate, stronger dollar, lower gold',
                 'counter_thesis': 'hike already priced', 'uncertainty': 'MEDIUM', 'validity_window_minutes': 120}, None) if self.usable \
            else (None, 'LLM_DIRECTION_UNKNOWN')

    def usage(self):
        return {'calls': 0}


def engine(tmp_path, analyst, prob, minutes=40, **kw):
    start = datetime(2026, 11, 12, 15, 0, tzinfo=KST).astimezone(UTC)
    write_gamma(tmp_path / 'gamma', start, minutes, prob, **kw)
    reader = gamma_mod.GammaReader(tmp_path / 'gamma')
    reader.refresh()
    return h3_mod.H3Engine('MGC', instruments()['MGC'], config(), H3CFG, reader, analyst), start


def feature_rows(drift, start=None, n=400):
    start = start or datetime(2026, 11, 12, 9, 0, tzinfo=KST)
    rows = build(bars(n, start=start, seed=5, vol=0.4, drift=drift, volume=60))
    return rows, {f['t']: f for f in rows}


def at(rows, hhmm):
    return next(f for f in rows if f['t'].astimezone(KST).strftime('%H:%M') == hhmm)


# ---- H3 decision rules -----------------------------------------------------------------------
def test_probability_drop_with_gold_rising_gives_long():
    """Fed-hike probability falls 5 pp in 10 minutes; Claude: hike => gold SHORT; so a fall => LONG; gold confirms."""
    rows, by_end = feature_rows(lambda i: 0.6 if i > 350 else 0.0)
    f = at(rows, '15:31')
    e, _ = engine_for(lambda i: 0.86 if i < 30 else 0.81)
    decisions, signals = e.evaluate(f, by_end, f['t'] + timedelta(seconds=3))
    d = decisions[0]
    assert d['decision'] == LONG and signals and signals[0]['hypothesis'] == 'H3' and signals[0]['direction'] == LONG, d
    ev = signals[0]['event']
    assert ev['delta_pp'] == pytest.approx(-5.0) and ev['llm_direction_if_yes_rises'] == 'SHORT' and signals[0]['edge_status'] == 'UNVERIFIED'
    assert set('ABCDEF') <= set(d['conditions'])


def test_probability_rise_with_gold_falling_gives_short():
    rows, by_end = feature_rows(lambda i: -0.6 if i > 350 else 0.0)
    f = at(rows, '15:31')
    e, _ = engine_for(lambda i: 0.80 if i < 30 else 0.86)
    decisions, signals = e.evaluate(f, by_end, f['t'] + timedelta(seconds=3))
    assert decisions[0]['decision'] == SHORT and signals[0]['direction'] == SHORT


def engine_for(prob, analyst=None, **kw):
    import tempfile
    from pathlib import Path
    folder = Path(tempfile.mkdtemp())
    return engine(folder, analyst or FakeAnalyst('SHORT'), prob, **kw)


@pytest.mark.parametrize('case, prob, drift, analyst, kw, reason', [
    ('no move', 0.85, 0.6, None, {}, 'A_NO_PROBABILITY_MOVE'),
    ('reversal', lambda i: 0.86 if i < 23 else (0.81 if i < 29 else 0.825), 0.6, None, {}, 'A_PROBABILITY_REVERSAL'),
    ('stale move', lambda i: 0.86 if i < 3 else 0.80, 0.6, None, {}, 'A_NO_PROBABILITY_MOVE'),
    ('wide spread', lambda i: 0.86 if i < 30 else 0.81, 0.6, None, {'spread': 0.10}, 'B_EVENT_SPREAD_WIDE'),
    ('thin', lambda i: 0.86 if i < 30 else 0.81, 0.6, None, {'liquidity': 1000.0}, 'B_EVENT_LIQUIDITY_LOW'),
    ('llm unknown', lambda i: 0.86 if i < 30 else 0.81, 0.6, FakeAnalyst(usable=False), {}, 'CD_LLM_DIRECTION_UNKNOWN'),
    ('llm failed', lambda i: 0.86 if i < 30 else 0.81, 0.6, FakeAnalyst(reason='LLM_FAILED'), {}, 'CD_LLM_FAILED'),
    ('llm slow', lambda i: 0.86 if i < 30 else 0.81, 0.6, FakeAnalyst(reason='LLM_VIEW_PENDING'), {}, 'CD_LLM_VIEW_PENDING'),
    ('futures disagree', lambda i: 0.86 if i < 30 else 0.81, -0.6, None, {}, 'E_FUTURES_NOT_CONFIRMING'),
])
def test_wait_reasons(case, prob, drift, analyst, kw, reason):
    rows, by_end = feature_rows(lambda i: drift if i > 350 else 0.0)
    f = at(rows, '15:31')
    e, _ = engine_for(prob, analyst, **kw)
    decisions, signals = e.evaluate(f, by_end, f['t'] + timedelta(seconds=3))
    assert signals == [] and decisions[0]['decision'] == WAIT and decisions[0]['reason'].startswith(reason), (case, decisions[0])


def test_no_signal_without_real_past_observations():
    rows, by_end = feature_rows(lambda i: 0.6 if i > 350 else 0.0)
    f = at(rows, '15:31')
    e, _ = engine_for(lambda i: 0.86 if i < 30 else 0.81, skip=set(range(0, 29)))   # recorder started at 15:29
    decisions, signals = e.evaluate(f, by_end, f['t'] + timedelta(seconds=3))
    assert signals == [] and decisions[0]['reason'] in ('A_NO_PAST_OBSERVATION', 'A_NO_PROBABILITY_MOVE')
    assert decisions[0]['changes_pp']['10'] is None and decisions[0]['changes_pp']['60'] is None


def test_stale_observation_blocks():
    rows, by_end = feature_rows(lambda i: 0.6 if i > 350 else 0.0)
    f = at(rows, '15:31')
    e, _ = engine_for(lambda i: 0.86 if i < 30 else 0.81, minutes=31)            # last observation 15:30:02
    decisions, _ = e.evaluate(f, by_end, f['t'] + timedelta(minutes=4))
    assert decisions[0]['reason'] in ('B_OBSERVATION_STALE', 'A_MOVE_NOT_FRESH', 'A_NO_PROBABILITY_MOVE')


def test_duplicate_event_signal_is_suppressed():
    rows, by_end = feature_rows(lambda i: 0.6 if i > 350 else 0.0)
    e, _ = engine_for(lambda i: 0.86 if i < 30 else 0.81)
    f1, f2 = at(rows, '15:31'), at(rows, '15:32')
    assert e.evaluate(f1, by_end, f1['t'] + timedelta(seconds=3))[1]
    decisions, signals = e.evaluate(f2, by_end, f2['t'] + timedelta(seconds=3))
    assert signals == [] and decisions[0]['reason'] == 'DUPLICATE_EVENT_SIGNAL'


def test_gamma_reader_never_returns_the_future(tmp_path):
    start = datetime(2026, 11, 12, 6, 0, tzinfo=UTC)
    write_gamma(tmp_path, start, 30, lambda i: 0.5 + i / 100)
    r = gamma_mod.GammaReader(tmp_path)
    r.refresh()
    now = start + timedelta(minutes=10, seconds=30)
    assert r.latest(FED, now)['p'] == pytest.approx(0.60)
    c = r.change(FED, now, 5)
    assert c['delta'] == pytest.approx(0.05) and c['t_now'] <= now
    assert r.change(FED, start + timedelta(minutes=3), 5) is None              # no observation 5 minutes before the 3rd
    with (tmp_path / ('gamma_%s.jsonl' % start.astimezone(KST).strftime('%Y%m%d'))).open('a') as fh:
        fh.write('{"kind":"poll","received_at":"2026-')                          # a half-written line is not read
    assert r.refresh() == 0


# ---- transmission validation ------------------------------------------------------------------
def view(**over):
    v = {'asset': 'MGC', 'relevance': 'DIRECT', 'direction': 'SHORT', 'transmission_clear': True, 'thesis': 't', 'counter_thesis': 'c',
         'supporting_evidence': [{'evidence_id': 'market:question', 'statement': 's'}], 'uncertainty': 'MEDIUM', 'validity_window_minutes': 120}
    v.update(over)
    return v


@pytest.mark.parametrize('over, issue', [({'direction': 'UNKNOWN'}, 'DIRECTION_UNKNOWN'), ({'transmission_clear': False}, 'TRANSMISSION_UNCLEAR'),
                                         ({'relevance': 'INDIRECT'}, 'RELEVANCE_INDIRECT'), ({'uncertainty': 'HIGH'}, 'UNCERTAINTY_HIGH'),
                                         ({'supporting_evidence': [{'evidence_id': 'news:made_up', 'statement': 'x'}]}, 'UNKNOWN_EVIDENCE_ID')])
def test_transmission_views_that_must_not_trade(over, issue):
    request = tm.payload(FED, {'question': 'q'}, {'p': .8}, ['MGC'], 'now')
    usable, problems = tm.validate({'market_id': FED, 'as_of': 'now', 'views': [view(**over)]}, request)
    assert usable == {} and problems and problems[0].startswith('MGC:' + issue)
    usable, problems = tm.validate({'market_id': FED, 'as_of': 'now', 'views': [view()]}, request)
    assert 'MGC' in usable and problems == []


class Transport:
    model_version = 'fake'

    def __init__(self, delay=0.0, fail=False, direction='SHORT'):
        self.delay, self.fail, self.direction = delay, fail, direction

    def complete(self, stage, system, payload, model, *, timeout=None):
        real_time.sleep(self.delay)
        if self.fail:
            raise TimeoutError('provider down')
        return {'market_id': payload['market_id'], 'as_of': payload['as_of'], 'views': [view(direction=self.direction)]}


def test_analyst_is_async_caches_and_records_failure():
    clock = Clock()
    analyst = tm.TransmissionAnalyst(Transport(delay=.3), clock=clock)
    t0 = real_time.monotonic()
    assert analyst.request(FED, {'question': 'q'}, None, ['MGC']) == 'QUEUED'
    assert real_time.monotonic() - t0 < .1                                    # the caller never waits
    assert analyst.view(FED, 'MGC', clock())[1] == 'LLM_VIEW_PENDING'
    for _ in range(50):
        if analyst.view(FED, 'MGC', clock())[0]:
            break
        real_time.sleep(.05)
    assert analyst.view(FED, 'MGC', clock())[0]['direction'] == 'SHORT'
    assert analyst.request(FED, {'question': 'q'}, None, ['MGC']) == 'CACHED'
    clock.advance(121 * 60)
    assert analyst.view(FED, 'MGC', clock())[1] == 'LLM_VIEW_EXPIRED'
    failing = tm.TransmissionAnalyst(Transport(fail=True), clock=clock, start=False)
    row = failing.run_one(FED, {'question': 'q'}, None, ['MGC'])
    assert row['status'] == 'FAILED' and failing.view(FED, 'MGC', clock()) == (None, 'LLM_FAILED')   # no fake answer
    assert tm.TransmissionAnalyst(None).view(FED, 'MGC', clock()) == (None, 'LLM_UNAVAILABLE')
    analyst.stop.set()


# ---- the executor loop on a fake clock ---------------------------------------------------------------
class FakeTime:
    def __init__(self, clock):
        self.clock, self.origin = clock, clock()

    def monotonic(self):
        return (self.clock() - self.origin).total_seconds()

    def sleep(self, seconds):
        self.clock.advance(seconds)


class FakeClient:
    def __init__(self, clock, series):
        self.clock, self.series = clock, series
        self.last_received = clock()

    def chart(self, symbol, start, end, count=300):
        now = self.clock()
        self.last_received = now
        rows = [b for b in self.series if b['start'] <= now][-count:]
        raw = [{'occurs1_ref_dt': b['start'].strftime('%Y%m%d'), 'occurs1_exch_tm': b['start'].strftime('%H%M%S'),
                'occurs1_open_pric': str(b['open']), 'occurs1_high_pric': str(b['high']), 'occurs1_low_pric': str(b['low']),
                'occurs1_close_pric': str(b['close']), 'occurs1_cum_trd_qty': str(b['volume'])} for b in reversed(rows)]
        return {'sym': '', 'exch_cd': 'FCME', 'nrec': str(len(raw)), 'Occurs1': raw}


def run_loop(tmp_path, monkeypatch, *, prob, drift, price_at, start=(15, 20), analyst=None, h1_script=None, owner=lambda: [],
             script=None, stop_at=None, hypotheses='H3'):
    clock = Clock(datetime(2026, 11, 12, *start, tzinfo=KST).astimezone(UTC))
    series = bars(420, start=datetime(2026, 11, 12, 9, 0, tzinfo=KST), seed=5, vol=0.4, drift=drift, volume=60)
    write_gamma(tmp_path / 'gamma', datetime(2026, 11, 12, 15, 0, tzinfo=KST).astimezone(UTC), 160, prob)

    class Broker(FakeBroker):
        def book(self, symbol, *, wait_seconds=0):
            bid = price_at(self.clock().astimezone(KST))
            self.bid, self.ask = bid, round(bid + 0.2, 1)
            return super().book(symbol)

    cfg = config()
    broker = Broker(clock)
    broker.book('MGCZ26')                                  # entries price off the scripted quote, not the fake's default
    broker.script.update(script or {})
    machine = TradeMachine(broker, tmp_path, cfg, instruments(), clock=clock, sleep=clock.advance, run_id='h3')
    machine.start()
    monkeypatch.setattr(er, 'RUNTIME', tmp_path / 'rt')
    monkeypatch.setattr(er.live, 'STATE_ROOT', tmp_path / 'state')
    (tmp_path / 'rt').mkdir()
    if h1_script:
        class H1:
            def __init__(self, *a, **k):
                pass

            def on_bar(self, f, spread_ticks=None):
                d = h1_script.get(f['t'].astimezone(KST).strftime('%H:%M'))
                if not d:
                    return []
                return [{'signal_id': 'MGC-H1-' + f['t'].strftime('%H%M'), 'root': 'MGC', 'symbol': 'MGCZ26', 'hypothesis': 'H1', 'variant': 'x',
                         'decision': d, 'direction': d, 'bar_end': f['t'], 'reference_price': f['close'], 'atr': f['atr'], 'weight': 1.0,
                         'plan': {'risk_ticks': 20, 'target_ticks': 30, 'reward_to_cost': 3}}]
        monkeypatch.setattr(er, 'HypothesisEngine', H1)
    reader = gamma_mod.GammaReader(tmp_path / 'gamma')
    args = SimpleNamespace(history=None, hypotheses=hypotheses, edge_mode='EXPERIMENTAL_DEMO')
    summary = {'run_id': 'h3', 'mode': 'TEST', 'started': {'kst': 'x', 'utc': 'x'}, 'valuation_start': None}
    run = er.Run(args, cfg, H3CFG, FakeClient(clock, series), broker, broker, machine, instruments(), {}, tmp_path, summary,
                 analyst=analyst or FakeAnalyst('SHORT'), reader=reader, owner_check=owner, clock=clock, sleeper=FakeTime(clock))
    run.warm_up()
    if stop_at:
        original = run.poll_bars

        def poll():
            if clock().astimezone(KST).strftime('%H:%M') >= stop_at:
                (tmp_path / 'rt' / 'STOP').write_text('stop')
            return original()
        run.poll_bars = poll
    end = datetime(2026, 11, 12, 18, 0, tzinfo=KST)
    return run.loop(end), broker, clock, run


DROP = lambda i: 0.86 if i < 30 else 0.81                   # 15:30 the hike probability drops 5 pp


def test_loop_trades_h3_long_and_reconciles_flat(tmp_path, monkeypatch):
    result, broker, clock, run = run_loop(tmp_path, monkeypatch, prob=DROP, drift=lambda i: 0.6 if i > 380 else 0.0,
                                          price_at=lambda t: 4010.0 if (t.hour, t.minute) >= (15, 40) else 3995.0)
    assert result['status'] == 'COMPLETED', result.get('reason')
    assert result['signal_counts']['H3'][LONG] >= 1 and result['filled_trades'] >= 1
    t = result['trades'][0]
    assert t['hypothesis'] == 'H3' and t['direction'] == LONG and t['exit_reason'] in ('TARGET', 'TRAILING_STOP', 'MAX_HOLDING')
    assert result['account_after']['flat'] is True and result['h3_edge_status'] == 'UNVERIFIED'
    lat = result['observation_to_order']
    assert lat and 0 < lat[0]['seconds'] < 120                                # observation -> order within the bar cycle
    decisions = read_jsonl(tmp_path / 'h3_decisions.jsonl')
    assert any(d['decision'] == WAIT for d in decisions) and any(d['decision'] == LONG for d in decisions)
    assert result['by_hypothesis']['STRATEGY:H3']['trades'] == result['filled_trades']


def test_loop_short_and_stop_loss(tmp_path, monkeypatch):
    result, broker, clock, run = run_loop(tmp_path, monkeypatch, prob=lambda i: 0.80 if i < 30 else 0.86,
                                          drift=lambda i: -0.6 if i > 380 else 0.0,
                                          price_at=lambda t: 4030.0 if (t.hour, t.minute) >= (15, 31) else 3995.0)
    t = result['trades'][0]
    assert t['direction'] == SHORT and t['exit_reason'] in ('STOP', 'TRAILING_STOP') and t['net_usd'] < 0
    assert result['account_after']['flat'] is True


def test_loop_wait_only_when_nothing_moves(tmp_path, monkeypatch):
    result, *_ = run_loop(tmp_path, monkeypatch, prob=0.85, drift=0.0, price_at=lambda t: 4000.0)
    assert result['filled_trades'] == 0 and result['h3_wait_reasons'].get('A_NO_PROBABILITY_MOVE', 0) > 0
    assert result['nh_order_requests'] == 0


def test_h1_h3_conflict_is_logged_and_neither_traded(tmp_path, monkeypatch):
    result, broker, clock, run = run_loop(tmp_path, monkeypatch, prob=DROP, drift=lambda i: 0.6 if i > 380 else 0.0,
                                          price_at=lambda t: 3995.0, h1_script={'15:30': SHORT}, hypotheses='H1,H3')
    conflicts = [c for c in read_jsonl(tmp_path / 'conflicts.jsonl') if not c.get('agreement')]
    assert conflicts and conflicts[0]['resolution'].startswith('NEITHER_TRADED')
    assert all(not t['opened_at'].startswith('2026-11-12T06:30') for t in result['trades'])   # nothing opened from the conflicting bar


def test_order_reject_and_partial_fill_are_handled(tmp_path, monkeypatch):
    result, broker, *_ = run_loop(tmp_path, monkeypatch, prob=DROP, drift=lambda i: 0.6 if i > 380 else 0.0,
                                  price_at=lambda t: 3995.0, script={'h3-T1-entry': 'reject'})
    assert result['trades'][0]['entry_price'] is None and 'REJECTED' in result['trades'][0]['exit_reason']
    assert result['account_after']['flat'] is True
    cfg_partial = tmp_path / 'p'
    cfg_partial.mkdir()
    result, broker, *_ = run_loop(cfg_partial, monkeypatch, prob=DROP, drift=lambda i: 0.6 if i > 380 else 0.0,
                                  price_at=lambda t: 3995.0, script={'h3-T1-entry': 'partial:1'})
    assert result['account_after']['flat'] is True


def test_stop_file_flattens_and_ends(tmp_path, monkeypatch):
    result, broker, clock, run = run_loop(tmp_path, monkeypatch, prob=DROP, drift=lambda i: 0.6 if i > 380 else 0.0,
                                          price_at=lambda t: 3995.0, stop_at='15:35')
    assert result['status'] == 'OPERATOR_STOP' and result['account_after']['flat'] is True
    assert clock().astimezone(KST).strftime('%H:%M') < '15:40'


def test_ownership_overlap_blocks_new_entries(tmp_path, monkeypatch):
    other = lambda: [{'pid': '24884', 'parent': '1', 'created': 'x'}]
    result, broker, *_ = run_loop(tmp_path, monkeypatch, prob=DROP, drift=lambda i: 0.6 if i > 380 else 0.0,
                                  price_at=lambda t: 3995.0, owner=other)
    assert result['nh_order_requests'] == 0 and result['blocked'].get('ORDER_OWNERSHIP_OVERLAP', 0) >= 1
    assert result['ownership_overlap_events'] == 1


def test_exits_do_not_wait_for_a_hanging_llm(tmp_path, monkeypatch):
    """A position opened from a cached view is still stopped out while every later Claude call hangs."""
    class Hanging(FakeAnalyst):
        def request(self, *a, **k):
            return 'PENDING'                                                  # never completes
    result, *_ = run_loop(tmp_path, monkeypatch, prob=lambda i: 0.80 if i < 30 else 0.86, drift=lambda i: -0.6 if i > 380 else 0.0,
                          price_at=lambda t: 4030.0 if (t.hour, t.minute) >= (15, 31) else 3995.0, analyst=Hanging('SHORT'))
    assert result['trades'][0]['exit_reason'] in ('STOP', 'TRAILING_STOP') and result['trades'][0]['net_usd'] < 0 and result['account_after']['flat'] is True


def test_start_refuses_a_second_order_owner(monkeypatch):
    monkeypatch.setattr(er, 'order_owner_processes', lambda: [{'pid': '24884', 'parent': '1', 'created': 'x'}])
    args = SimpleNamespace(demo_orders=True, paper=False, config=None, h3_config=None)
    with pytest.raises(ValueError, match='ORDER_OWNERSHIP_CONFLICT:24884'):
        er.start(args)


def test_real_account_is_refused(monkeypatch):
    monkeypatch.setenv('NH_ENV', 'REAL')
    assert er.main(['--paper']) == 2
