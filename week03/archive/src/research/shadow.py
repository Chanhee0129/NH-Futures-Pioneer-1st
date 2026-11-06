"""Bounded real-data B3 validation with a read-only broker and local paper ledger.

There is no authenticated order call in this module. Event times and thresholds
are never moved to manufacture a signal. Missing CLOB data is a blocking reason.
"""
from collections import Counter
from datetime import timedelta
import json
from pathlib import Path
import time
from ..common import ROOT, iso, stamp, digest, git_info, code_hash, write_json, write_csv
from ..data.align import MarketStore
from ..data.nh_stream import NHReadFeed
from ..data.polymarket import Polymarket, selection
from ..data.http import ReadError
from ..strategy.features import features, confirmation
from ..strategy.signals import decision
from ..strategy.risk import entry_guard, stop_distance
from ..execution.paper_broker import PaperBroker
from ..execution.nh_demo import NHBrokerDemo, now, quantity, number
from ..execution.demo_roundtrip import position_snapshot
from ..execution.ledger import ExecutionError
from ..instruments import trade_symbol, trade_spec, feed_symbols


class B3ShadowEngine:
    def __init__(self, config):
        self.config = config
        self.store = MarketStore(config)
        self.paper = PaperBroker(config, 'B3')
        self.signals, self.errors = [], []
        self.last_signaled_bar = None
        self.data_kind = None

    def ingest(self, events):
        kinds = {e.get('data_kind') for e in events}
        if self.data_kind:
            kinds.add(self.data_kind)
        if kinds and (len(kinds) != 1 or not kinds <= {'REAL', 'SYNTHETIC'}):
            raise ExecutionError('mixed_or_missing_shadow_provenance')
        if kinds:
            self.data_kind = next(iter(kinds))
        for event in sorted(events, key=lambda e: stamp(e['received_at'])):
            at = stamp(event['received_at'])
            reason = self.store.ingest(event)
            self.paper.clock(at)  # risk/exit processing precedes any new signal
            if reason:
                self.errors.append({'at': iso(at), 'reason': reason})
            elif event['kind'] == 'quote' and event['symbol'] == trade_symbol(self.config):
                self.paper.quote(event, self.store)

    def assess(self, at, *, account, feed_errors=(), probability_error=None):
        f, feature_error = features(self.store, at)
        ret, mnq_error = confirmation(self.store, at, f.get('side', 0), f['bar_end']) if f else (None, 'mes_features_missing')
        # There is no candidate direction to disagree with when MES did not break out.
        if f and not f['side'] and mnq_error == 'mnq_direction_mismatch':
            mnq_error = None
        shock, shock_error = self.store.shock(at)
        reasons = [feature_error, self.paper.guard(at), entry_guard(at, self.config, variant='B3',
            entries=self.paper.daily_entries.get(self.paper.day(at), 0),
            daily_pnl=account.get('daily_pnl', 0),
            occupied=account.get('position', 0) != 0 or account.get('pending', 0) != 0,
            emergency=account.get('status') != 'VERIFIED'),
            self.store.quote_reason(self.store.latest.get(('quote', trade_symbol(self.config))), at),
            shock_error, mnq_error, probability_error, *feed_errors]
        if f:
            reasons.extend([stop_distance(f['atr'], self.config)[1], 'no_breakout' if not f['side'] else None])
        if shock is not None and abs(shock)+1e-12 < self.config['research']['shock_threshold']:
            reasons.append('shock_below_threshold')
        row = decision(self.store, at, 'B3')
        row['blocking_reasons'] = list(dict.fromkeys(r for r in reasons if r))
        row['valid'] = row['valid'] and not row['blocking_reasons']
        row['broker_orders_allowed'] = False
        row['confirmation_evaluated'] = bool(f)
        if self.config['research'].get('confirmation_mode') != 'range_expansion':
            row['mnq_direction_evaluated'] = bool(f and f['side'])
        row['execution_mode'] = 'SHADOW_READ_ONLY'
        row['new_completed_bar'] = bool(f) and f['bar_end'] != self.last_signaled_bar
        if row['valid'] and row['new_completed_bar']:
            self.paper.signal(row, at)
            self.last_signaled_bar = f['bar_end']
        self.signals.append(row)
        return row


def account_check(api, config):
    spec = trade_spec(config)
    position = position_snapshot(api.positions(), spec['nh_symbol'])
    pending = api.orders(pending=True)
    deposit = api.read('deposit', {'cur_cd': 'USD', 'cvs_div': '1'})
    available = api.read('orderable-quantity', {'sym': spec['nh_symbol'], 'glb_ord_tp_cd': '1', 'ord_pric': '0', 'stop_pric': ''})
    sessions = api.rows('market-operations', {'nxt_key': '', 'fut_opt_div_cd': 'F',
        'prd_grp_cd': spec.get('nh_product_group','FG3'), 'exch_cd': 'CME', 'cur_cd': 'USD', 'prd_cd': '', 'prd_nm': ''})
    observed = {r.get('occurs1_prd_cd'): r.get('occurs1_trd_tm_inf') for r in sessions}
    if any(observed.get(symbol) != '08:00 ~ 07:00' for symbol in feed_symbols(config)):
        raise ExecutionError('NH_session_hours_unverified')
    if quantity(available.get('new_buy_ord_psb_qty')) < 1 or quantity(available.get('new_sel_ord_psb_qty')) < 1:
        raise ExecutionError('trade_instrument_not_orderable')
    if deposit.get('cur_cd') != 'USD':
        raise ExecutionError('deposit_currency_mismatch')
    return {'status': 'VERIFIED', 'at': iso(now()), 'position': position['net'], 'pending': len(pending),
            'daily_pnl': float(number(deposit['cls_pl_amt']) - number(deposit['fee']) - number(deposit['etc_fee'])),
            'daily_pnl_scope': 'CONSERVATIVE_DEMO_ACCOUNT_TOTAL_NOT_EIST_PERFORMANCE'}


def run_shadow(config, evidence, output, *, seconds=120, interval=5, market_id='562793'):
    if not 10 <= seconds <= 600 or not 2 <= interval <= 30:
        raise ExecutionError('bounded_shadow_requires_10_to_600_seconds_and_2_to_30_interval')
    output = Path(output)
    output.mkdir(parents=True, exist_ok=False)
    started = now()
    api = NHBrokerDemo(enable_demo_orders=False, contract=trade_spec(config),
        audit_path=ROOT/'runtime/election_shadow_audit'/('shadow_' + started.strftime('%Y%m%dT%H%M%S') + '.jsonl'))
    api.connect()
    account = account_check(api, config)
    accounts = [account]
    feed = NHReadFeed(api, config, evidence,
        session_verified=lambda at: account.get('status') == 'VERIFIED' and
            0 <= (stamp(at)-stamp(account['at'])).total_seconds() <= 60)
    engine = B3ShadowEngine(config)
    client = Polymarket()
    selected = config.get('_selection')
    probability_status = {'candidate_market_id': market_id, 'selection_locked': bool(selected)}
    probability_error, first_probability = None, None
    try:
        candidate = selected or selection(client.market(market_id), 'Read-only validation candidate; no experiment selection without a valid CLOB book')
        probability_status.update(market_id=candidate['market_id'], event_id=candidate['event_id'],
            question=candidate['question'], token_id=candidate['token_id'], metadata='VERIFIED')
        first_probability = client.book(candidate)
        probability_error = None if selected else 'real_market_not_frozen'
        probability_status['book'] = 'OBSERVED' if first_probability else 'MISSING'
    except (ReadError, ValueError) as exc:
        probability_error = str(exc)
        probability_status.update(book='BLOCKED', reason=probability_error)
    write_json(output/'probability_status.json', probability_status)
    deadline = time.monotonic()+seconds
    counts = Counter()
    with (output/'market_events.jsonl').open('x', encoding='utf-8', newline='\n') as stream:
        while time.monotonic() < deadline:
            begin = time.monotonic()
            frame_errors, events = [], []
            if (now()-stamp(account['at'])).total_seconds() > 30:
                try:
                    account = account_check(api, config)
                except ExecutionError as exc:
                    account = {'status': 'BLOCKED', 'at': iso(now()), 'reason': str(exc)}
                accounts.append(account)
            try:
                events.extend(feed.sample())
            except (ExecutionError, KeyError, ValueError) as exc:
                frame_errors.append(str(exc))
                counts['feed_failures'] += 1
            if not probability_error and selected:
                try:
                    events.append(first_probability or client.book(selected))
                    first_probability = None
                except (ReadError, ValueError) as exc:
                    probability_error = str(exc)
            for event in events:
                stream.write(json.dumps(event, ensure_ascii=False)+'\n')
                counts[event['kind']+'_'+event.get('symbol', 'POLY')] += 1
            stream.flush()
            engine.ingest(events)
            row = engine.assess(now(), account=account, feed_errors=frame_errors, probability_error=probability_error)
            counts['valid_B3'] += int(row['valid'])
            counts['decision_cycles'] += 1
            if counts['decision_cycles'] % 6 == 0:
                print(json.dumps({'cycles': counts['decision_cycles'], 'broker_orders_sent': 0,
                                  'blocking_reasons': row['blocking_reasons']}, ensure_ascii=True), flush=True)
            time.sleep(max(0, interval-(time.monotonic()-begin)))
    final_account = account_check(api, config)
    accounts.append(final_account)
    write_json(output/'account_checks.json', accounts)
    write_csv(output/'signals.csv', engine.signals, [])
    write_csv(output/'local_simulated_trades.csv', engine.paper.trades, ['signal_id', 'net_pnl', 'fill_source'])
    blockers = Counter(reason for r in engine.signals for reason in r['blocking_reasons'])
    summary = {'mode': 'SHADOW_READ_ONLY', 'data_kind': 'REAL_NH_DEMO_FEED',
        'started_at': iso(started), 'ended_at': iso(now()), **git_info(), 'code_sha256': code_hash(),
        'config_hash': digest(config), 'bar_evidence_hash': evidence['evidence_hash'],
        'broker_orders_sent': 0, 'real_account_orders_sent': 0, 'counts': dict(counts),
        'blocking_reasons': dict(blockers), 'data_quality': dict(engine.store.quality),
        'excluded_incomplete_bars': feed.excluded_incomplete, 'unchanged_closed_bars_skipped': feed.duplicate_closed_bars,
        'local_simulated_trades': len(engine.paper.trades), 'local_execution_status': engine.paper.finish(now()),
        'final_broker_position': final_account['position'], 'final_broker_pending': final_account['pending'],
        'full_strategy_execution': 'NOT VERIFIED', 'empirical_alpha': 'NOT VERIFIED',
        'event_window_modified': False, 'thresholds_modified': False,
        'read_only_validation': 'PASS' if counts['decision_cycles'] and not counts['feed_failures'] else 'PARTIAL'}
    write_json(output/'run_manifest.json', summary)
    return summary
