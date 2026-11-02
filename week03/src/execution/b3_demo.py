"""B3 -> persistent DEMO executor. Same features/risk used by REPLAY.

Production accepts only real observations. Synthetic positive-path scenarios
can run only with a non-network mock adapter, never with NHBrokerDemo.
"""
from datetime import timedelta
from ..common import stamp, iso, session_reason
from ..data.align import MarketStore
from ..strategy.signals import decision
from ..strategy.risk import entry_guard
from .nh_demo import NHBrokerDemo, number
from .ledger import ExecutionError
from ..instruments import trade_symbol, trade_spec


class B3DemoEngine:
    def __init__(self, executor, *, entry_blockers=()):
        self.executor, self.config = executor, executor.config
        self.store = MarketStore(self.config)
        self.required_kind = 'REAL' if isinstance(executor.api, NHBrokerDemo) else 'SYNTHETIC'
        self.candidate = None
        self.signals, self.events = [], []
        self.entry_blockers = list(entry_blockers)
        self.current_errors = []
        self.stopping = False

    def assess(self, at, account):
        row = decision(self.store, at, 'B3')
        state = self.executor.state
        why = entry_guard(at, self.config, variant='B3',
            entries=state['entries_by_day'].get(self.executor.day(), 0),
            daily_pnl=account.get('daily_pnl', 0),
            occupied=bool(state['active']) or bool(account.get('position')) or bool(account.get('pending')),
            emergency=state['emergency'] or self.stopping or account.get('status') != 'VERIFIED')
        reasons = [row['reason'], why, *self.entry_blockers, *self.current_errors]
        row.update(blocking_reasons=list(dict.fromkeys(r for r in reasons if r)),
            execution_mode='BROKER_DEMO' if self.required_kind == 'REAL' else 'MOCK_BROKER_INTEGRATION',
            data_kind=self.required_kind)
        row['valid'] = row['valid'] and not row['blocking_reasons']
        return row

    def _manage_risk(self, at):
        state, trade = self.executor.state, self.executor.state['active']
        if not trade:
            return
        if state['state'] == 'ENTRY_PENDING':
            age = (at-stamp(trade['legs']['entry']['submitted_at'])).total_seconds()
            if self.stopping or self.current_errors or age > self.config['risk']['entry_timeout_seconds']:
                self.executor.cancel_entry()
            return
        if state['state'] != 'OPEN':
            return
        fill = trade['legs']['entry']['fill']
        q = self.store.latest.get(('quote', trade_symbol(self.config)))
        invalid_quote = self.store.quote_reason(q, at)
        reason = 'shutdown' if self.stopping else 'emergency_stop' if state['emergency'] else None
        reason = reason or ('data_outage' if self.current_errors or invalid_quote else None)
        reason = reason or session_reason(at, self.config, event_required=True)
        if self.executor.account().get('daily_pnl', 0) <= -self.config['risk']['daily_loss_usd']:
            reason = reason or 'daily_loss_limit'
        if fill['execution_timestamp'] is None or fill['price'] is None:
            reason = reason or 'unverified_entry_fill_details'
        elif at >= stamp(fill['execution_timestamp'])+timedelta(seconds=self.config['risk']['holding_seconds']):
            reason = reason or 'holding_timeout'
        if not invalid_quote and fill['price'] is not None:
            mark = q['bid'] if trade['side'] == 1 else q['ask']
            move = (number(mark)-number(fill['price']))*trade['side']
            stop = trade['stop_ticks']*number(trade_spec(self.config)['tick'])
            if move <= -stop:
                reason = reason or 'stop_loss'
            elif move >= stop*number(self.config['risk']['take_profit_multiple']):
                reason = reason or 'take_profit'
        if reason:
            self.executor.request_exit(reason)

    def step(self, events=(), *, feed_errors=(), probability_error=None):
        self.current_errors = [r for r in (*feed_errors, probability_error) if r]
        at = self.executor.clock()
        for e in sorted(events, key=lambda e: stamp(e['received_at'])):
            if e.get('data_kind') != self.required_kind:
                raise ExecutionError('broker_data_provenance_mismatch')
            if stamp(e['received_at']) > at:
                raise ExecutionError('future_observation_for_order_clock')
            reason = self.store.ingest(e)
            if reason:
                self.current_errors.append(reason)
        # Risk and actual account truth precede all signal processing.
        try:
            self.executor.refresh()
            self._manage_risk(self.executor.clock())
        except ExecutionError as exc:
            self.current_errors.append(str(exc))
        at = self.executor.clock()
        row = self.assess(at, self.executor.account())
        if self.candidate:
            candidate, self.candidate = self.candidate, None
            q = self.store.latest.get(('quote', trade_symbol(self.config)))
            next_quote = q and stamp(q['received_at']) > stamp(candidate['decision_timestamp'])
            if not row['valid']:
                row['candidate_action'] = 'DISCARDED_REVALIDATION_FAILED'
            elif (at-stamp(candidate['decision_timestamp'])).total_seconds() > self.config['risk']['entry_timeout_seconds']:
                row['candidate_action'] = 'EXPIRED'
            elif not next_quote:
                self.candidate = candidate
                row['candidate_action'] = 'WAIT_NEXT_QUOTE'
            else:
                try:
                    self.executor.enter(candidate, self.assess)
                    row['candidate_action'] = 'ORDER_INTENT_RECORDED'
                    row['entry_signal_id'] = candidate['signal_id']
                except ExecutionError as exc:
                    row['candidate_action'] = 'BLOCKED_BEFORE_SEND'
                    row['blocking_reasons'].append(str(exc))
        elif row['valid'] and row['bar_end'] not in self.executor.state['bars_consumed']:
            self.candidate = dict(row)
            row['candidate_action'] = 'WAIT_NEXT_QUOTE'
        self.signals.append(row)
        return row

    def stop(self):
        self.stopping = True
        self.candidate = None
        self.step()

    def report(self):
        state = self.executor.state
        return {'execution_mode': 'BROKER_DEMO' if self.required_kind == 'REAL' else 'MOCK_BROKER_INTEGRATION',
            'data_kind': self.required_kind, 'state': state['state'],
            'safe_to_stop': state['safe_to_stop'], 'active_trade': state['active'] is not None,
            'completed_trades': len([t for t in state['trades'] if 'completed_at' in t]),
            'decisions': len(self.signals), 'valid_signals': sum(r['valid'] for r in self.signals),
            'query_error': state.get('query_error'), 'last_snapshot_at': state.get('last_snapshot', {}).get('at')}
