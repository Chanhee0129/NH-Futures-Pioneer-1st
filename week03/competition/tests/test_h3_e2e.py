"""H3 end to end, scenarios A-L of the 2026-11-13 integration brief.

Every test runs the real executor loop (event/runner.Run.loop): Gamma files -> GammaReader -> H3Engine ->
real TransmissionAnalyst (cache, validation, backoff; only the model's answer is faked) -> select() ->
TradeMachine -> scripted FakeBroker -> flat account check. No NH call and no order leaves the process.
"""
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
import json

import pytest

from week03.competition.common import KST, read_jsonl
from week03.competition.event import gamma as gamma_mod, h3 as h3_mod, runner as er, transmission as tm
from week03.competition.execution.machine import TradeMachine
from week03.competition.strategy.hypotheses import LONG, SHORT, WAIT
from .fakes import Clock, FakeBroker, bars, config, instruments
from .test_event_h3 import FakeClient, FakeTime

UTC = timezone.utc
H3CFG = h3_mod.load_h3_config()
FED = '3215008'
QUESTION = 'Will the Fed increase interest rates by 25 bps after the December 2026 meeting?'
GOLD_UP = lambda i: 0.6 if i > 380 else 0.0            # completed bars rise after 15:20 (i = minutes from 09:00)
GOLD_DOWN = lambda i: -0.6 if i > 380 else 0.0
HIKE_DROPS = lambda i: 0.86 if i < 30 else 0.81           # 15:30 the hike probability falls 5 pp
HIKE_RISES = lambda i: 0.80 if i < 30 else 0.86


def gamma_files(folder, start, minutes, prob, *, market=FED, question=QUESTION, roots=('MGC',), outcomes=('Yes', 'No'),
                end_date='2026-12-09T23:59:00+00:00', closed=False, active=True, stop_after=None, corrupt=(), duplicate=()):
    folder.mkdir(parents=True, exist_ok=True)
    (folder / 'markets.json').write_text(json.dumps({'markets': {market: {'roots': list(roots), 'topics': ['fed_policy'], 'question': question,
                                                                         'outcomes': list(outcomes), 'end_date': end_date}}}))
    lines = []
    for i in range(minutes):
        if stop_after is not None and i > stop_after:
            break
        at = start + timedelta(minutes=i, seconds=2)
        p = prob(i) if callable(prob) else prob
        line = json.dumps({'kind': 'poll', 'sent_at': at.isoformat(), 'received_at': (at + timedelta(milliseconds=600)).isoformat(),
                           'markets': [{'id': market, 'prices': [p, round(1 - p, 4)], 'best_bid': p - 0.005, 'best_ask': p + 0.005,
                                        'spread': 0.01, 'liquidity': 500000.0, 'volume_24h': 1e5, 'updated_at': at.isoformat(),
                                        'closed': closed, 'active': active}]})
        lines.append('{"kind":"poll","received_at":"2026-11-12T0' if i in corrupt else line)
        if i in duplicate:
            lines.append(line)
    (folder / ('gamma_%s.jsonl' % start.astimezone(KST).strftime('%Y%m%d'))).write_text('\n'.join(lines) + '\n')


def answer(direction='SHORT', **over):
    v = {'asset': 'MGC', 'relevance': 'DIRECT', 'direction': direction, 'transmission_clear': True,
         'thesis': 'a hike lifts real rates and the dollar, which lowers gold', 'counter_thesis': 'the hike is already priced',
         'supporting_evidence': [{'evidence_id': 'market:question', 'statement': 'Fed 25 bp hike in December'}],
         'uncertainty': 'MEDIUM', 'validity_window_minutes': 120}
    v.update(over)
    return v


class Transport:
    model_version = 'fake-model'

    def __init__(self, views=None, fail=False, market=None):
        self.views, self.fail, self.market, self.calls = views, fail, market, 0

    def complete(self, stage, system, payload, model, *, timeout=None):
        self.calls += 1
        if self.fail:
            raise TimeoutError('provider timeout')
        views = self.views if self.views is not None else [answer()]
        return {'market_id': self.market or payload['market_id'], 'as_of': payload['as_of'], 'views': [dict(v) for v in views]}


class SyncAnalyst(tm.TransmissionAnalyst):
    """The real analyst (cache, validation, retry, budget); a queued job runs at once instead of on the worker thread."""

    def __init__(self, transport, clock, **kw):
        super().__init__(transport, clock=clock, start=False, **kw)

    def request(self, market_id, info, observation, assets):
        status = super().request(market_id, info, observation, assets)
        if status == 'QUEUED':
            self.run_one(*self.jobs.get_nowait())
        return status


def e2e(tmp_path, monkeypatch, *, prob, drift, price_at, transport=None, gamma=None, gamma_start=(15, 0), minutes=170, start=(15, 20),
        h1_script=None, hypotheses='H3', script=None, stop_at=None, h3_raises=False):
    clock = Clock(datetime(2026, 11, 12, *start, tzinfo=KST).astimezone(UTC))
    series = bars(560, start=datetime(2026, 11, 12, 9, 0, tzinfo=KST), seed=5, vol=0.4, drift=drift, volume=60)
    gamma_files(tmp_path / 'gamma', datetime(2026, 11, 12, *gamma_start, tzinfo=KST).astimezone(UTC), minutes, prob, **(gamma or {}))

    class Broker(FakeBroker):
        def book(self, symbol, *, wait_seconds=0):
            bid = price_at(self.clock().astimezone(KST))
            self.bid, self.ask = bid, round(bid + 0.2, 1)
            return super().book(symbol)

        def place(self, req, **kw):                      # fill at the quote of the moment, not at the last one looked at
            self.book(req['symbol'])
            return super().place(req, **kw)

    cfg = config()
    broker = Broker(clock)
    broker.book('MGCZ26')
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
    if h3_raises:
        monkeypatch.setattr(h3_mod.H3Engine, 'evaluate', lambda self, *a, **k: (_ for _ in ()).throw(KeyError('broken H3 input')))
    transport = transport or Transport()
    analyst = SyncAnalyst(transport, clock, max_calls=H3CFG['llm']['max_calls'])
    reader = gamma_mod.GammaReader(tmp_path / 'gamma')
    args = SimpleNamespace(history=None, hypotheses=hypotheses, edge_mode='EXPERIMENTAL_DEMO')
    summary = {'run_id': 'h3', 'mode': 'TEST', 'started': {'kst': 'x', 'utc': 'x'}, 'valuation_start': None}
    run = er.Run(args, cfg, H3CFG, FakeClient(clock, series), broker, broker, machine, instruments(), {}, tmp_path, summary,
                 analyst=analyst, reader=reader, owner_check=lambda: [], clock=clock, sleeper=FakeTime(clock))
    run.warm_up()
    if stop_at:
        original = run.poll_bars

        def poll():
            if clock().astimezone(KST).strftime('%H:%M') >= stop_at:
                (tmp_path / 'rt' / 'STOP').write_text('stop')
            return original()
        run.poll_bars = poll
    result = run.loop(datetime(2026, 11, 12, 18, 0, tzinfo=KST))
    return SimpleNamespace(result=result, broker=broker, transport=transport, analyst=analyst, reader=reader, dir=tmp_path,
                           decisions=read_jsonl(tmp_path / 'h3_decisions.jsonl') if (tmp_path / 'h3_decisions.jsonl').exists() else [],
                           orders=read_jsonl(tmp_path / 'orders.jsonl') if (tmp_path / 'orders.jsonl').exists() else [])


def reasons(run):
    return {d.get('reason', '').split(':')[0] for d in run.decisions if d['decision'] == WAIT}


def h3_trades(run):
    return [t for t in run.result['trades'] if t['hypothesis'] == 'H3' and t.get('entry_price') is not None]


def flat(run):
    return run.result['account_after']['flat'] is True and run.broker.snapshot()['positions'] == {} and run.broker.snapshot()['pending'] == 0


# ---- A, B: a real probability move, Claude direction, Quant gates, fake fill ------------------------------------
def test_A_probability_drop_claude_hike_short_gives_long_fill(tmp_path, monkeypatch):
    run = e2e(tmp_path, monkeypatch, prob=HIKE_DROPS, drift=GOLD_UP, price_at=lambda t: 4010.0 if (t.hour, t.minute) >= (15, 40) else 3995.0,
              transport=Transport([answer('SHORT')]))
    trades = h3_trades(run)
    assert run.result['status'] == 'COMPLETED' and trades and trades[0]['direction'] == LONG and flat(run)
    cand = next(d for d in run.decisions if d['decision'] == LONG)
    view = cand['claude_view']
    assert view['market_id'] == FED and view['affected_asset'] == 'MGC' and view['expected_direction'] == LONG
    assert view['direction_if_yes_rises'] == SHORT and view['confidence'] == 'MEDIUM' and view['valid_until']
    assert view['analysed_question'] == QUESTION and view['transmission_mechanism'] and view['counter_evidence']
    assert cand['conditions'] == {'A': True, 'B': True, 'C': True, 'D': True, 'E': True, 'F': True}
    assert run.transport.calls == 2 and any(o.get('side') == 'BUY' for o in run.orders)  # one call per 120-minute view in 160 minutes


def test_B_probability_rise_claude_short_gives_short_fill(tmp_path, monkeypatch):
    run = e2e(tmp_path, monkeypatch, prob=HIKE_RISES, drift=GOLD_DOWN, price_at=lambda t: 3980.0 if (t.hour, t.minute) >= (15, 40) else 3995.0,
              transport=Transport([answer('SHORT')]))
    trades = h3_trades(run)
    assert trades and trades[0]['direction'] == SHORT and flat(run)


# ---- C-G: every way H3 must not trade ---------------------------------------------------------------------
@pytest.mark.parametrize('view, reason', [(answer('UNKNOWN'), 'CD_LLM_DIRECTION_UNKNOWN'), (answer(relevance='NONE'), 'CD_LLM_RELEVANCE_NONE'),
                                          (answer(transmission_clear=False), 'CD_LLM_TRANSMISSION_UNCLEAR')])
def test_C_unrelated_or_unknown_event_never_orders(tmp_path, monkeypatch, view, reason):
    run = e2e(tmp_path, monkeypatch, prob=HIKE_DROPS, drift=GOLD_UP, price_at=lambda t: 3995.0, transport=Transport([view]))
    assert reason in reasons(run) and not h3_trades(run) and run.result['nh_order_requests'] == 0


def test_D_recorder_stops_and_h3_waits(tmp_path, monkeypatch):
    run = e2e(tmp_path, monkeypatch, prob=lambda i: 0.86 if i < 24 else 0.80, drift=lambda i: 0.6 if i > 392 else 0.0,
              price_at=lambda t: 3995.0, gamma={'stop_after': 25})                    # last observation 15:25:02
    assert not h3_trades(run) and run.result['nh_order_requests'] == 0
    late = [d for d in run.decisions if d['bar_end'][11:16] >= '15:29']          # bar_end is KST
    assert late and all(d['decision'] == WAIT for d in late)
    assert {'A_MOVE_NOT_FRESH', 'B_OBSERVATION_STALE'} & {d['reason'] for d in late}


@pytest.mark.parametrize('gamma, reason', [({'end_date': '2026-11-12T05:00:00+00:00'}, 'B_MARKET_EXPIRED'),
                                           ({'closed': True}, 'B_MARKET_CLOSED_OR_INACTIVE'),
                                           ({'active': False}, 'B_MARKET_CLOSED_OR_INACTIVE'),
                                           ({'outcomes': ('No', 'Yes')}, 'B_OUTCOME_NOT_YES'),
                                           ({'end_date': None}, 'B_MARKET_END_UNKNOWN')])
def test_E_expired_closed_inactive_or_non_yes_market_waits(tmp_path, monkeypatch, gamma, reason):
    run = e2e(tmp_path, monkeypatch, prob=HIKE_DROPS, drift=GOLD_UP, price_at=lambda t: 3995.0, gamma=gamma)
    assert reasons(run) == {reason} and not h3_trades(run) and run.result['nh_order_requests'] == 0


def test_F_answer_about_another_market_waits(tmp_path, monkeypatch):
    run = e2e(tmp_path, monkeypatch, prob=HIKE_DROPS, drift=GOLD_UP, price_at=lambda t: 3995.0, transport=Transport(market='999999'))
    assert 'CD_LLM_MARKET_ID_MISMATCH' in reasons(run) and not h3_trades(run)
    assert run.transport.calls <= 3                                           # backoff, then the retry limit
    assert any(r['kind'] == 'retry_limit' for r in read_jsonl(tmp_path / 'transmission.jsonl')) or run.transport.calls < 3


def test_G_timeout_backs_off_and_waits(tmp_path, monkeypatch):
    run = e2e(tmp_path, monkeypatch, prob=HIKE_DROPS, drift=GOLD_UP, price_at=lambda t: 3995.0, transport=Transport(fail=True))
    assert 'CD_LLM_FAILED' in reasons(run) and not h3_trades(run)
    assert run.transport.calls == 3 and run.analyst.usage()['retry_limited_markets'] == [FED]   # 160 minutes, 3 attempts, not 160


def test_G_partial_answer_is_cached_not_approved(tmp_path, monkeypatch):
    run = e2e(tmp_path, monkeypatch, prob=HIKE_DROPS, drift=GOLD_UP, price_at=lambda t: 3995.0,
              transport=Transport([answer('SHORT', relevance='INDIRECT')]))
    assert 'CD_LLM_RELEVANCE_INDIRECT' in reasons(run) and not h3_trades(run)
    assert run.transport.calls == 2                                           # once per 120-minute validity, not once a minute


# ---- H, I: H1 and H3 on the same bar --------------------------------------------------------------------
def test_H_same_direction_trades_once_by_the_existing_rank(tmp_path, monkeypatch):
    run = e2e(tmp_path, monkeypatch, prob=HIKE_DROPS, drift=GOLD_UP, price_at=lambda t: 4010.0 if (t.hour, t.minute) >= (15, 40) else 3995.0,
              h1_script={'15:30': LONG}, hypotheses='H1,H3', transport=Transport([answer('SHORT')]))
    agree = [c for c in read_jsonl(tmp_path / 'conflicts.jsonl') if c.get('agreement')]
    first = run.result['trades'][0]
    assert agree and first['hypothesis'] == 'H1' and first['direction'] == LONG          # H1 outranks the unscored H3 cell
    assert run.result['blocked'].get('SIGNAL_NOT_TRADED', 0) >= 1 and flat(run)


def test_I_opposite_directions_neither_trades_and_both_are_logged(tmp_path, monkeypatch):
    run = e2e(tmp_path, monkeypatch, prob=HIKE_DROPS, drift=GOLD_UP, price_at=lambda t: 3995.0, h1_script={'15:30': SHORT},
              hypotheses='H1,H3', transport=Transport([answer('SHORT')]))
    conflicts = [c for c in read_jsonl(tmp_path / 'conflicts.jsonl') if not c.get('agreement')]
    assert conflicts and conflicts[0]['resolution'].startswith('NEITHER_TRADED')
    assert {s['hypothesis'] for s in conflicts[0]['signals']} == {'H1', 'H3'}
    assert run.result['blocked'].get('H1_H3_CONFLICT') == 2
    assert all(not t['opened_at'].startswith('2026-11-12T06:30') for t in run.result['trades']) and flat(run)


# ---- J: H3 broken, H1 keeps trading ---------------------------------------------------------------------
def test_J_corrupt_gamma_lines_are_quarantined_and_h1_still_trades(tmp_path, monkeypatch):
    run = e2e(tmp_path, monkeypatch, prob=HIKE_DROPS, drift=GOLD_UP, price_at=lambda t: 4010.0 if (t.hour, t.minute) >= (15, 50) else 3995.0,
              h1_script={'15:45': LONG}, hypotheses='H1,H3', gamma={'corrupt': (28, 29)})
    q = read_jsonl(tmp_path / 'gamma_quarantine.jsonl')
    assert len(q) == 2 and run.result['blocked'].get('GAMMA_LINE_QUARANTINED') == 2
    assert run.reader.counts['quarantined'] == 2 and run.reader.counts['polls'] > 100       # later lines were still read
    assert any(t['hypothesis'] == 'H1' for t in run.result['trades']) and flat(run)
    # the 15:30 drop window crosses the quarantined 15:28-15:29 lines: incomplete -> no H3 candidate from it
    window = [d for d in run.decisions if '15:30' <= d['bar_end'][11:16] <= '15:39']
    assert window and all(d['decision'] == WAIT for d in window)
    assert {d['reason'] for d in window if d['bar_end'][11:16] == '15:30'} <= {'A_NO_PROBABILITY_MOVE', 'A_NO_PAST_OBSERVATION'}


def test_J_h3_exception_never_stops_h1(tmp_path, monkeypatch):
    run = e2e(tmp_path, monkeypatch, prob=HIKE_DROPS, drift=GOLD_UP, price_at=lambda t: 4010.0 if (t.hour, t.minute) >= (15, 50) else 3995.0,
              h1_script={'15:45': LONG}, hypotheses='H1,H3', h3_raises=True)
    assert run.result['status'] == 'COMPLETED' and run.result['blocked'].get('H3_ERROR', 0) > 0
    assert any(t['hypothesis'] == 'H1' and t['entry_price'] for t in run.result['trades']) and flat(run)


# ---- K: the same event is ordered once ------------------------------------------------------------------
def test_K_same_event_and_duplicate_polls_order_once(tmp_path, monkeypatch):
    run = e2e(tmp_path, monkeypatch, prob=HIKE_DROPS, drift=GOLD_UP, price_at=lambda t: 4010.0 if (t.hour, t.minute) >= (15, 34) else 3995.0,
              transport=Transport([answer('SHORT')]), gamma={'duplicate': (29, 30, 31)})
    assert len(h3_trades(run)) == 1 and run.reader.counts['duplicate_or_older'] == 3
    assert {'DUPLICATE_EVENT_SIGNAL', 'A_EVENT_ALREADY_SEEN', 'A_MOVE_NOT_FRESH'} & reasons(run) and flat(run)


def test_K_old_move_with_a_new_tick_is_not_a_new_signal(tmp_path, monkeypatch):
    """The drop happened at 15:30; at 15:40 a 0.1 pp tick makes the move look 'fresh'. The 20/60-minute windows still show
    the old drop, but it crossed the threshold long ago: A_EVENT_ALREADY_SEEN, no order from it."""
    prob = lambda i: 0.86 if i < 30 else (0.81 if i < 40 else 0.809)
    run = e2e(tmp_path, monkeypatch, prob=prob, drift=lambda i: 0.6 if i > 399 else 0.0, price_at=lambda t: 3995.0,
              transport=Transport([answer('SHORT')]))
    later = [d for d in run.decisions if '15:40' <= d['bar_end'][11:16] <= '15:44']
    assert any(d['reason'] == 'A_EVENT_ALREADY_SEEN' for d in later) and not h3_trades(run)


# ---- L: reject, partial fill, STOP file, 17:55 flatten -> flat account ---------------------------------------
@pytest.mark.parametrize('script', [{'h3-T1-entry': 'reject'}, {'h3-T1-entry': 'partial:1'}])
def test_L_reject_and_partial_fill_end_flat(tmp_path, monkeypatch, script):
    run = e2e(tmp_path, monkeypatch, prob=HIKE_DROPS, drift=GOLD_UP, price_at=lambda t: 3995.0, transport=Transport([answer('SHORT')]), script=script)
    assert run.result['trades'] and flat(run)


def test_L_stop_file_flattens(tmp_path, monkeypatch):
    run = e2e(tmp_path, monkeypatch, prob=HIKE_DROPS, drift=GOLD_UP, price_at=lambda t: 3995.0, transport=Transport([answer('SHORT')]), stop_at='15:35')
    assert run.result['status'] == 'OPERATOR_STOP' and h3_trades(run) and flat(run)


def test_L_open_h3_position_is_flattened_at_17_55(tmp_path, monkeypatch):
    drift = lambda i: 0.3 if i > 520 else 0.0
    series = bars(560, start=datetime(2026, 11, 12, 9, 0, tzinfo=KST), seed=5, vol=0.4, drift=drift, volume=60)

    def price_at(t):                                     # follows the bars until the entry, then holds: neither stop nor target
        done = [b for b in series if b['start'] + timedelta(minutes=1) <= min(t, datetime(2026, 11, 12, 17, 46, 30, tzinfo=KST))]
        return round(done[-1]['close'], 1)
    run = e2e(tmp_path, monkeypatch, prob=lambda i: 0.86 if i < 45 else 0.80, drift=drift,
              price_at=price_at, transport=Transport([answer('SHORT')]), gamma_start=(17, 0), minutes=58, start=(17, 40))
    trade = h3_trades(run)[0]
    assert trade['exit_reason'] == 'TIME_FLATTEN' and datetime.fromisoformat(trade['closed_at']).astimezone(KST).strftime('%H:%M') == '17:55'
    assert flat(run)


# ---- H1 inside the H3 executor is the H1 runner's H1 ----------------------------------------------
def test_h3_executor_builds_h1_with_the_h1_runner_live_parameters(tmp_path):
    from week03.competition.strategy.hypotheses import HypothesisEngine
    live = {'MGC:H1': {'h': {'rsi_max': 68, 'vol_min': 0.5, 'gap_min': 0.3}, 'exit': {'stop_atr': 2.5, 'target_r': 1.5}},
            'MGC:H2': {'h': {'brk_vol': 0.8}, 'exit': {'stop_atr': 1.5, 'target_r': 1.5}}}
    clock = Clock(datetime(2026, 11, 12, 15, 0, tzinfo=KST).astimezone(UTC))
    broker = FakeBroker(clock)
    machine = TradeMachine(broker, tmp_path, config(), instruments(), clock=clock, sleep=clock.advance, run_id='p')
    summary = {'run_id': 'p', 'mode': 'TEST', 'live_params': live}
    run = er.Run(SimpleNamespace(hypotheses='H1,H3'), config(), H3CFG, None, broker, broker, machine, instruments(), {}, tmp_path, summary,
                 analyst=SyncAnalyst(Transport(), clock), reader=gamma_mod.GammaReader(tmp_path), owner_check=lambda: [], clock=clock)
    # what execution/runner.py builds for the same summary
    reference = HypothesisEngine('MGC', instruments()['MGC'], config(), overrides={'H1': live['MGC:H1']['h'], 'exit_H1': live['MGC:H1']['exit'],
                                                                                    'H2': live['MGC:H2']['h'], 'exit_H2': live['MGC:H2']['exit']})
    assert run.h1['MGC'].h1 == reference.h1 and run.h1['MGC'].h1['rsi_max'] == 68
    assert run.h1['MGC'].exits['H1'] == reference.exits['H1'] and run.h1['MGC'].exits['H1']['stop_atr'] == 2.5
    assert er.h1_overrides(None, 'MGC') == {}                                   # no edge file: config defaults, as in the H1 runner
