"""Persistent one-contract executor shared by B3 orchestration and offline tests.

Never retries an order send. Broker acknowledgement is not a fill. Entry/exit
truth requires both order history and position/pending reconciliation. One unit
has no fractional partial fill; larger positions are explicitly unsupported.
"""
from datetime import datetime, timedelta
import json
import os
from pathlib import Path
from ..common import KST, digest, iso, stamp
from .nh_demo import NHBrokerDemo, SYMBOL, Rejected, ExecutionError, order_id, quantity, number, now
from .demo_roundtrip import position_snapshot, confirmed_fill, account_pnl
from ..instruments import trade_spec


class DemoExecutor:
    def __init__(self, api, config, directory, *, clock=now):
        if isinstance(api, NHBrokerDemo) and not api.enabled:
            raise ExecutionError('explicit_demo_flag_required')
        self.api, self.config, self.clock = api, config, clock
        self.spec = trade_spec(config)
        self.symbol = self.spec['nh_symbol']
        if isinstance(api, NHBrokerDemo) and api.symbol != self.symbol:
            raise ExecutionError('configured_broker_contract_mismatch')
        self.path = Path(directory)
        self.path.mkdir(parents=True, exist_ok=True)
        self.state_file = self.path/'execution_state.json'
        self.state = json.loads(self.state_file.read_text(encoding='utf-8')) if self.state_file.exists() else {
            'schema': 2, 'symbol':self.symbol, 'credential_fingerprint': api.identity, 'config_hash': digest(config),
            'state': 'FLAT', 'active': None, 'trades': [], 'signals_consumed': [], 'bars_consumed': [],
            'entries_by_day': {}, 'safe_to_stop': False, 'emergency': False}
        if self.state['credential_fingerprint'] != api.identity:
            raise ExecutionError('resume_account_mismatch')
        if self.state.get('symbol', 'MESZ26') != self.symbol:
            raise ExecutionError('resume_instrument_mismatch')
        self.config_changed = self.state['config_hash'] != digest(config)
        if self.config_changed:
            self.state['emergency'] = True  # recovery exits remain possible
        self.snapshot = None
        self.save()

    def save(self):
        pending = self.state_file.with_suffix('.pending')
        with pending.open('w', encoding='utf-8', newline='\n') as f:
            json.dump(self.state, f, indent=2, ensure_ascii=False, allow_nan=False)
            f.flush()
            os.fsync(f.fileno())
        os.replace(pending, self.state_file)

    def day(self):
        return self.clock().astimezone(KST).date().isoformat()

    def deposit(self):
        data = self.api.read('deposit', {'cur_cd': 'USD', 'cvs_div': '1'})
        if data.get('cur_cd') != 'USD':
            raise ExecutionError('deposit_currency_mismatch')
        fields = ('cur_cd', 'fee', 'etc_fee', 'cls_pl_amt', 'dps_aset_amt')
        result = {k: data.get(k) for k in fields}
        for k in fields[1:]:
            number(result[k])
        return result

    def refresh(self):
        self.snapshot = None
        self.state['safe_to_stop'] = False
        try:
            orders = self.api.orders()
            pending = self.api.orders(pending=True)
            position = position_snapshot(self.api.positions(), self.symbol)
            deposit = self.deposit()
            snapshot = {'at': iso(self.clock()), 'orders': orders,
                'pending_ids': [order_id(r.get('occurs1_ord_no')) for r in pending],
                'position': position, 'deposit': deposit}
            self.state['last_snapshot'] = {k: v for k, v in snapshot.items() if k != 'orders'}
            self._reconcile(snapshot)
            self.snapshot = snapshot
            self.state.pop('query_error', None)
            self.save()
            return snapshot
        except (ExecutionError, ValueError, KeyError) as exc:
            self.state['query_error'] = str(exc)
            self.save()
            raise ExecutionError('snapshot_unresolved:' + str(exc)) from None

    def _match(self, leg, snapshot, trade):
        rows = snapshot['orders']
        if leg.get('broker_id'):
            candidates = [r for r in rows if order_id(r['occurs1_ord_no']) == leg['broker_id']]
        else:
            exclude = set(trade['baseline_order_ids'])
            exclude.update(v['broker_id'] for v in trade['legs'].values() if v.get('broker_id'))
            candidates = []
            for r in rows:
                if order_id(r['occurs1_ord_no']) in exclude or r.get('occurs1_sym') != self.symbol:
                    continue
                if str(r.get('occurs1_trd_tp')) != ('1' if leg['side'] == 1 else '2') or quantity(r.get('occurs1_ord_qty')) != 1:
                    continue
                if str(r.get('occurs1_med_div')) != 'R':
                    continue
                try:
                    at = datetime.strptime(str(r.get('occurs1_ord_rcv_tm')), '%Y%m%d%H%M%S').replace(tzinfo=KST)
                except ValueError:
                    continue
                if stamp(leg['submitted_at']) - timedelta(seconds=1) <= stamp(at) <= stamp(snapshot['at']) + timedelta(seconds=2):
                    candidates.append(r)
        if len(candidates) > 1:
            raise ExecutionError('ambiguous_order_history_no_resubmit')
        if not candidates:
            return
        row = candidates[0]
        leg['broker_id'] = order_id(row['occurs1_ord_no'])
        fill = confirmed_fill(row, leg, snapshot['at'], symbol=self.symbol, tick=self.spec['tick'])
        if fill:
            actual = isinstance(self.api, NHBrokerDemo)
            fill.update(source='NH_BROKER_DEMO_ORDER_HISTORY' if actual else 'MOCK_OVERSEAS_ORDER_HISTORY',
                        data_kind='REAL' if actual else 'SYNTHETIC',
                        execution_mode='BROKER_DEMO' if actual else 'MOCK_BROKER_INTEGRATION')
            if leg.get('fill') and leg['fill']['price'] != fill['price']:
                raise ExecutionError('fill_price_revision')
            leg.update(status='FILLED', fill=fill)
        elif (quantity(row.get('occurs1_exec_qty')) == 0 and
              quantity(row.get('occurs1_ord_rem_qty')) == 0 and
              quantity(row.get('occurs1_cxl_qty', 0)) == 1):
            leg['status'] = 'CANCELLED_CONFIRMED'

    def _reconcile(self, snapshot):
        trade = self.state['active']
        pos, pending = snapshot['position'], snapshot['pending_ids']
        if not trade:
            if pos['gross'] or pending:
                raise ExecutionError('unowned_position_or_order')
            self.state.update(state='FLAT', safe_to_stop=True)
            return
        for leg in trade['legs'].values():
            self._match(leg, snapshot, trade)
        owned = {v['broker_id'] for v in trade['legs'].values() if v.get('broker_id')}
        # Cancel acknowledgements may have separate IDs; still wait for the target order.
        owned.update(v['cancel']['broker_id'] for v in trade['legs'].values() if v.get('cancel', {}).get('broker_id'))
        if set(pending) - owned:
            raise ExecutionError('unowned_pending_order')
        entry, exit_ = trade['legs']['entry'], trade['legs'].get('exit')
        if exit_ and exit_.get('fill'):
            if pos['gross'] or pending:
                raise ExecutionError('exit_fill_position_mismatch')
            if not entry.get('fill'):
                raise ExecutionError('exit_without_confirmed_entry')
            ep, xp = entry['fill']['price'], exit_['fill']['price']
            gross = float((number(xp)-number(ep))*number(self.spec['multiplier'])*trade['side']) if ep is not None and xp is not None else None
            trade.update(completed_at=snapshot['at'], gross_pnl_usd=gross,
                **account_pnl(trade['deposit_before'], snapshot['deposit'], gross))
            self.state['trades'].append(trade)
            self.state.update(active=None, state='FLAT', safe_to_stop=True)
        elif exit_:
            self.state['state'] = 'EXIT_PENDING'
            if exit_['status'] in ('REJECTED', 'CANCELLED_CONFIRMED'):
                self.state['emergency'] = True
                raise ExecutionError('exit_failed_no_automatic_resubmit')
        elif entry.get('fill'):
            if pos['net'] != trade['side'] or pos['gross'] != 1 or pending:
                raise ExecutionError('entry_fill_position_mismatch')
            self.state['state'] = 'OPEN'
            if entry['fill']['price'] is None or entry['fill']['execution_timestamp'] is None:
                self.state['emergency'] = True
        elif entry['status'] in ('REJECTED', 'CANCELLED_CONFIRMED') and not pos['gross'] and not pending:
            trade['completion_reason'] = 'ENTRY_' + entry['status']
            self.state['trades'].append(trade)
            self.state.update(active=None, state='FLAT', safe_to_stop=True)
        else:
            self.state['state'] = 'ENTRY_PENDING'

    def account(self):
        if not self.snapshot:
            return {'status': 'BLOCKED'}
        s = self.snapshot
        d = s['deposit']
        return {'status': 'VERIFIED', 'at': s['at'], 'position': s['position']['net'],
            'pending': len(s['pending_ids']), 'daily_pnl': float(number(d['cls_pl_amt'])-number(d['fee'])-number(d['etc_fee']))}

    def _send(self, purpose, side):
        trade = self.state['active']
        if purpose in trade['legs']:
            raise ExecutionError('duplicate_order_intent')
        actual = isinstance(self.api, NHBrokerDemo)
        leg = {'side': side, 'quantity': 1, 'submitted_at': iso(self.clock()), 'broker_id': None, 'status': 'INTENT',
               'data_kind':'REAL' if actual else 'SYNTHETIC',
               'execution_mode':'BROKER_DEMO' if actual else 'MOCK_BROKER_INTEGRATION'}
        trade['legs'][purpose] = leg
        self.state.update(state=purpose.upper()+'_PENDING', safe_to_stop=False)
        self.save()  # durable before network send; interruption here is UNKNOWN on restart
        try:
            leg['broker_id'] = self.api.order(side)
            leg['status'] = 'ACKNOWLEDGED'
        except Rejected as exc:
            leg.update(status='REJECTED', error=str(exc))
        except Exception:
            leg.update(status='UNKNOWN', error='order_outcome_unknown_no_resubmit')
        leg['sent_at'] = getattr(self.api, 'last_sent', None)
        self.save()

    def enter(self, signal, revalidate):
        snapshot = self.refresh()
        if self.state['active'] or self.state['emergency'] or self.config_changed:
            raise ExecutionError('entry_state_blocked')
        if signal['signal_id'] in self.state['signals_consumed'] or signal['bar_end'] in self.state['bars_consumed']:
            raise ExecutionError('signal_already_consumed')
        available = self.api.read('orderable-quantity', {'sym': self.symbol, 'glb_ord_tp_cd': '1', 'ord_pric': '0', 'stop_pric': ''})
        field = 'new_buy_ord_psb_qty' if signal['direction'] == 1 else 'new_sel_ord_psb_qty'
        if available.get('cur_cd') != 'USD' or quantity(available.get(field)) < 1:
            raise ExecutionError('entry_not_orderable')
        # Recompute decision at the actual send boundary after broker queries.
        fresh = revalidate(self.clock(), self.account())
        if not fresh['valid'] or fresh['direction'] != signal['direction'] or fresh['bar_end'] != signal['bar_end']:
            raise ExecutionError('pre_send_signal_revalidation_failed')
        if not 0 <= (self.clock()-stamp(signal['decision_timestamp'])).total_seconds() <= self.config['risk']['entry_timeout_seconds']:
            raise ExecutionError('signal_order_time_mismatch')
        self.state['signals_consumed'].append(signal['signal_id'])
        self.state['bars_consumed'].append(signal['bar_end'])
        self.state['entries_by_day'][self.day()] = self.state['entries_by_day'].get(self.day(), 0)+1
        self.state['active'] = {'signal': signal, 'side': signal['direction'], 'stop_ticks': fresh['stop_ticks'],
            'baseline_order_ids': [order_id(r['occurs1_ord_no']) for r in snapshot['orders']],
            'deposit_before': snapshot['deposit'], 'legs': {}}
        self._send('entry', signal['direction'])

    def request_exit(self, reason):
        snapshot = self.refresh()
        trade = self.state['active']
        if not trade:
            return
        if 'exit' in trade['legs']:
            return  # never automatically retry an unresolved exit
        if (not trade['legs']['entry'].get('fill') or snapshot['position']['net'] != trade['side'] or
                snapshot['position']['closable'] != 1 or snapshot['pending_ids']):
            raise ExecutionError('exit_ownership_or_quantity_unconfirmed')
        trade['exit_reason'] = reason
        self._send('exit', -trade['side'])

    def cancel_entry(self):
        trade = self.state['active']
        if not trade or 'exit' in trade['legs']:
            return
        leg = trade['legs']['entry']
        if leg.get('fill') or leg.get('cancel'):
            return
        if not leg.get('broker_id'):
            raise ExecutionError('unknown_entry_cannot_cancel_or_resend')
        leg['cancel'] = {'submitted_at': iso(self.clock()), 'status': 'INTENT'}
        self.save()
        try:
            leg['cancel'].update(broker_id=self.api.order(leg['side'], cancel_id=leg['broker_id']), status='ACKNOWLEDGED')
        except Exception:
            leg['cancel']['status'] = 'UNKNOWN'
        self.save()  # cancellation only confirmed by subsequent original-order cumulative quantities
