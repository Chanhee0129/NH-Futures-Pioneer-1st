"""One user-authorized MES round trip; not an EIST strategy or alpha experiment.

Persistent send intents prevent replaying requests after a crash. Broker position
truth takes precedence over fill-price availability when reducing exposure.
"""
from datetime import datetime, timedelta
from decimal import Decimal
import json
import os
from pathlib import Path
import time
from ..common import ROOT, KST, iso, stamp, load_config, session_reason, git_info, code_hash
from ..data.nh_master import fetch_master
from .broker import SingleWriter
from .ledger import ExecutionError
from .nh_demo import NHBrokerDemo, SYMBOL, DEMO_HOST, Rejected, UnknownOrder, number, quantity, order_id, now

DEFAULT_RUN = ROOT / 'runtime/mes_demo_roundtrip'


def position_snapshot(rows):
    net = closable = gross = 0
    for row in rows:
        qty = quantity(row.get('occurs1_opint_qty'))
        if not qty:
            continue
        if str(row.get('occurs1_sym') or '').strip() != SYMBOL:
            raise ExecutionError('unrelated_position_detected')
        side = str(row.get('occurs1_trd_tp') or '').strip()
        if side not in ('1', '2'):
            raise ExecutionError('position_side_unverified')
        net += qty * (1 if side == '1' else -1)
        gross += qty
        closable += quantity(row.get('occurs1_cls_psb_qty'))
    if gross > 1:
        raise ExecutionError('one_contract_position_limit')
    return {'net': net, 'gross': gross, 'closable': closable}


def confirmed_fill(row, leg, received_at):
    """A single unit permits one order-level fill confirmation, not invented ticks.

No native execution ID is claimed. More than one contract is unsupported, because
last execution price is insufficient to reconstruct a multi-fill VWAP.
"""
    if (str(row.get('occurs1_sym') or '').strip() != SYMBOL or
            str(row.get('occurs1_trd_tp') or '').strip() != ('1' if leg['side'] == 1 else '2') or
            quantity(row.get('occurs1_ord_qty')) != 1):
        raise ExecutionError('order_identity_mismatch')
    filled = quantity(row.get('occurs1_exec_qty'))
    remaining = quantity(row.get('occurs1_ord_rem_qty'))
    if filled > 1 or remaining > 1 or filled + remaining > 1:
        raise ExecutionError('inconsistent_order_quantities')
    if filled != 1 or remaining != 0:
        return None
    avg = last = None
    for field, dest in (('occurs1_ord_avg_pric', 'avg'), ('occurs1_exec_pric', 'last')):
        try:
            value = number(row.get(field))
            value = value if value > 0 and value % Decimal('.25') == 0 else None
        except ExecutionError:
            value = None
        if dest == 'avg':
            avg = value
        else:
            last = value
    price = avg or last
    if avg is not None and last is not None and avg != last:
        price = None
    raw_time = str(row.get('occurs1_exec_tm') or '').strip()
    executed = None
    try:
        local = datetime.strptime(raw_time, '%Y%m%d%H%M%S').replace(tzinfo=KST)
        if stamp(leg['submitted_at']) - timedelta(seconds=1) <= stamp(local) <= stamp(received_at) + timedelta(seconds=2):
            executed = iso(local)
    except ValueError:
        pass
    return {'order_id': order_id(row['occurs1_ord_no']), 'quantity': 1,
            'price': float(price) if price is not None else None,
            'price_source': ('occurs1_ord_avg_pric' if avg else 'occurs1_exec_pric_single_unit') if price else 'NOT_VERIFIED',
            'native_execution_id': None, 'confirmation_id': order_id(row['occurs1_ord_no']) + ':cumqty:1',
            'broker_execution_time_raw': raw_time, 'execution_timestamp': executed,
            'timestamp_resolution': '1 second; KST interpretation checked against send/receive window',
            'received_at': iso(received_at), 'source': 'NH_BROKER_DEMO_ORDER_HISTORY',
            'broker_order_status': str(row.get('occurs1_ord_sts') or '')}


def check_book(book, at):
    if book.get('sym') != SYMBOL:
        raise ExecutionError('quote_symbol_mismatch')
    bid, ask = number(book.get('bid_pric_1')), number(book.get('ask_pric_1'))
    if bid <= 0 or ask < bid or ask - bid > 1 or bid % Decimal('.25') or ask % Decimal('.25'):
        raise ExecutionError('invalid_quote_or_spread')
    if quantity(book.get('bid_qty_1')) < 1 or quantity(book.get('ask_qty_1')) < 1:
        raise ExecutionError('insufficient_top_of_book')
    raw = str(book.get('qt_rcv_tm') or '').strip()
    try:
        observed = datetime.strptime(at.astimezone(KST).strftime('%Y%m%d') + raw, '%Y%m%d%H%M%S').replace(tzinfo=KST)
    except ValueError:
        raise ExecutionError('quote_clock_unknown') from None
    age = (at - observed).total_seconds()
    if not -2 <= age <= 5:
        raise ExecutionError('quote_stale_or_clock_mismatch')
    return {'bid': float(bid), 'ask': float(ask), 'observed_at': iso(observed), 'received_at': iso(at)}


def account_pnl(before, after, gross):
    """Verify observed DEMO cash movement; do not infer a real fee schedule.

fee is the aggregate; fut_fee is a component and must not be added a second time.
Only a zero other-fee change is supported until inclusion semantics are verified.
"""
    result = {'net_pnl_usd': None, 'fees_verified': False, 'observed_fee_usd': None,
              'fee_scope': 'DEMO_ACCOUNT_OBSERVATION_ONLY_NOT_REAL_FEE_SCHEDULE'}
    if gross is None or before.get('cur_cd') != 'USD' or after.get('cur_cd') != 'USD':
        return result
    try:
        delta = {k: number(after[k]) - number(before[k]) for k in
                 ('fee', 'etc_fee', 'cls_pl_amt', 'dps_aset_amt')}
    except (KeyError, ExecutionError):
        return result
    g = number(gross)
    if delta['fee'] < 0 or delta['etc_fee'] != 0 or delta['cls_pl_amt'] != g or delta['dps_aset_amt'] != g - delta['fee']:
        return result
    return {**result, 'fees_verified': True, 'observed_fee_usd': float(delta['fee']),
            'net_pnl_usd': float(delta['dps_aset_amt'])}


class DemoRoundTrip:
    def __init__(self, api, directory=DEFAULT_RUN, *, clock=now, sleep=time.sleep, master=fetch_master):
        self.api, self.path = api, Path(directory)
        self.clock, self.sleep, self.master = clock, sleep, master
        self.path.mkdir(parents=True, exist_ok=True)
        self.state_path = self.path / 'state.json'
        self.state = json.loads(self.state_path.read_text(encoding='utf-8')) if self.state_path.exists() else None

    def save(self):
        temporary = self.state_path.with_suffix('.pending')
        with temporary.open('w', encoding='utf-8', newline='\n') as f:
            json.dump(self.state, f, ensure_ascii=False, indent=2, allow_nan=False)
            f.write('\n')
            f.flush()
            os.fsync(f.fileno())
        os.replace(temporary, self.state_path)

    def snapshot(self):
        orders = self.api.orders()
        pending = self.api.orders(pending=True)
        positions = position_snapshot(self.api.positions())
        result = {'at': iso(self.clock()), 'orders': orders,
                  'pending_ids': [order_id(r.get('occurs1_ord_no')) for r in pending], 'position': positions}
        self.state['last_snapshot'] = {k: v for k, v in result.items() if k != 'orders'}
        self.save()
        return result

    def preflight(self):
        why = session_reason(self.clock(), load_config(), event_required=False)
        if why:
            raise ExecutionError(why)
        evidence = self.master()
        mes = [r for r in evidence['selected_rows'] if r.get('code') == SYMBOL]
        if len(mes) != 1 or mes[0]['ExchName'] != 'FCME' or mes[0]['yymm'] != '202612' or number(mes[0]['tsiz']) != Decimal('.25') or number(mes[0]['tval']) != Decimal('1.25'):
            raise ExecutionError('master_verification_failed')
        self.state['master_evidence'] = evidence
        sessions = self.api.rows('market-operations', {'nxt_key': '', 'fut_opt_div_cd': 'F',
            'prd_grp_cd': 'FG3', 'exch_cd': 'CME', 'cur_cd': 'USD', 'prd_cd': '', 'prd_nm': ''})
        sessions = [r for r in sessions if r.get('occurs1_prd_cd') == 'MES']
        if len(sessions) != 1 or sessions[0].get('occurs1_trd_tm_inf') != '08:00 ~ 07:00':
            raise ExecutionError('broker_session_unverified')
        self.state['broker_session'] = sessions[0]['occurs1_trd_tm_inf']
        available = self.api.read('orderable-quantity', {'sym': SYMBOL, 'glb_ord_tp_cd': '1', 'ord_pric': '0', 'stop_pric': ''})
        if available.get('cur_cd') != 'USD' or quantity(available.get('new_buy_ord_psb_qty')) < 1:
            raise ExecutionError('MES_entry_not_orderable')
        self.state['deposit_before'] = self.deposit()
        snapshot = self.snapshot()
        if snapshot['position']['gross'] or snapshot['pending_ids']:
            raise ExecutionError('account_not_flat_or_pending_orders_exist')
        self.state['baseline_order_ids'] = [order_id(r.get('occurs1_ord_no')) for r in snapshot['orders']]
        self.state['preflight_at'] = iso(self.clock())
        self.save()

    def deposit(self):
        body = self.api.read('deposit', {'cur_cd': 'USD', 'cvs_div': '1'})
        return {k: body[k] for k in ('cur_cd', 'cls_pl_amt', 'fee', 'fut_fee', 'etc_fee', 'ord_psb_amt',
                                    'dps_aset_amt', 'tot_acc_aset_wth_amt') if k in body}

    def submit(self, purpose):
        if purpose not in ('entry', 'exit') or purpose in self.state['legs']:
            raise ExecutionError('duplicate_or_invalid_order_intent')
        snapshot = self.snapshot()
        expected = 0 if purpose == 'entry' else 1
        if snapshot['pending_ids'] or snapshot['position']['net'] != expected or snapshot['position']['gross'] != expected:
            raise ExecutionError('pre_send_position_or_pending_mismatch')
        if purpose == 'entry':
            if self.state.get('emergency') or session_reason(self.clock(), load_config(), event_required=False):
                raise ExecutionError('entry_risk_block')
            available = self.api.read('orderable-quantity', {'sym': SYMBOL, 'glb_ord_tp_cd': '1', 'ord_pric': '0', 'stop_pric': ''})
            if quantity(available.get('new_buy_ord_psb_qty')) < 1:
                raise ExecutionError('entry_not_orderable')
            self.state['entry_quote'] = check_book(self.api.read('bid-price', {'exch_cd': 'FCME', 'sym': SYMBOL}), self.clock())
        else:
            if snapshot['position']['closable'] != 1:
                raise ExecutionError('position_not_closable')
            if not self.state['legs']['entry'].get('fill'):
                raise ExecutionError('entry_quantity_not_confirmed')
            # Failed price retrieval must not prevent an otherwise verified risk-reducing exit.
            try:
                self.state['exit_quote'] = check_book(self.api.read('bid-price', {'exch_cd': 'FCME', 'sym': SYMBOL}), self.clock())
            except ExecutionError:
                self.state['exit_quote'] = None
        leg = {'side': 1 if purpose == 'entry' else -1, 'quantity': 1,
               'submitted_at': iso(self.clock()), 'status': 'INTENT', 'broker_id': None}
        self.state['legs'][purpose] = leg
        self.state['stage'] = purpose.upper() + '_PENDING'
        self.state['safe_to_stop'] = False
        self.save()  # durable BEFORE the first byte of any order request
        try:
            leg['broker_id'] = self.api.order(leg['side'])
            leg['status'] = 'ACKNOWLEDGED'
        except Rejected as exc:
            leg.update(status='REJECTED', error=str(exc))
        except (UnknownOrder, ExecutionError) as exc:
            leg.update(status='UNKNOWN', error=str(exc))
        leg['intent_at'] = leg['submitted_at']
        leg['sent_at'] = getattr(self.api, 'last_sent', None)
        self.save()

    def bind_unknown(self, leg, rows):
        before = set(self.state['baseline_order_ids'])
        before.update(v['broker_id'] for v in self.state['legs'].values() if v.get('broker_id'))
        candidates = []
        for row in rows:
            if order_id(row.get('occurs1_ord_no')) in before:
                continue
            if row.get('occurs1_sym') != SYMBOL or str(row.get('occurs1_trd_tp')) != ('1' if leg['side'] == 1 else '2'):
                continue
            if quantity(row.get('occurs1_ord_qty')) != 1 or str(row.get('occurs1_med_div')) != 'R':
                continue
            try:
                when = datetime.strptime(str(row.get('occurs1_ord_rcv_tm')), '%Y%m%d%H%M%S').replace(tzinfo=KST)
            except ValueError:
                continue
            if stamp(leg['submitted_at']) - timedelta(seconds=1) <= stamp(when) <= self.clock() + timedelta(seconds=2):
                candidates.append(row)
        if len(candidates) != 1:
            return None
        leg['broker_id'] = order_id(candidates[0]['occurs1_ord_no'])
        leg['status'] = 'RECOVERED_BY_UNIQUE_ORDER_HISTORY'
        self.save()
        return candidates[0]

    def wait_leg(self, purpose, *, timeout=60):
        leg = self.state['legs'][purpose]
        deadline = self.clock() + timedelta(seconds=timeout)
        while self.clock() < deadline:
            try:
                snapshot = self.snapshot()
            except ExecutionError as exc:
                self.state['last_read_error'] = str(exc)
                self.save()
                self.sleep(1)
                continue
            row = None
            if leg.get('broker_id'):
                matches = [r for r in snapshot['orders'] if order_id(r.get('occurs1_ord_no')) == leg['broker_id']]
                if len(matches) > 1:
                    raise ExecutionError('duplicate_broker_order_rows')
                row = matches[0] if matches else None
            else:
                # Broker history wins even if an earlier response was classified as rejection.
                row = self.bind_unknown(leg, snapshot['orders'])
            if row:
                fill = confirmed_fill(row, leg, self.clock())
                if fill:
                    if leg.get('fill') and leg['fill']['price'] is not None and fill['price'] != leg['fill']['price']:
                        self.state['fill_price_conflict'] = True
                        fill['price'] = None
                    leg.update(status='FILLED', fill=fill)
                    self.save()
            expected = 1 if purpose == 'entry' else 0
            if leg.get('fill') and snapshot['position']['net'] == expected and snapshot['position']['gross'] == expected and not snapshot['pending_ids']:
                self.state['stage'] = 'OPEN' if purpose == 'entry' else 'VERIFY_FLAT'
                self.save()
                return
            if leg['status'] == 'REJECTED':
                raise ExecutionError(purpose + '_rejected')
            self.sleep(1)
        raise ExecutionError(purpose + '_unresolved_no_automatic_resubmit')

    def finish(self):
        for _ in range(2):
            snapshot = self.snapshot()
            if snapshot['position']['gross'] or snapshot['pending_ids']:
                raise ExecutionError('final_flat_not_confirmed')
            self.sleep(1)
        self.state['deposit_after'] = self.deposit()
        entry, exit_ = (self.state['legs'][name]['fill'] for name in ('entry', 'exit'))
        prices_ok = entry['price'] is not None and exit_['price'] is not None
        gross = (exit_['price'] - entry['price']) * 5 if prices_ok else None
        self.state.update(stage='COMPLETE', safe_to_stop=True, completed_at=iso(self.clock()),
                          gross_pnl_usd=gross, net_pnl_usd=None, fees_verified=False,
                          actual_filled_quantity_each_side=1,
                          verification='PASS' if prices_ok and entry['execution_timestamp'] and exit_['execution_timestamp'] else 'PARTIAL')
        self.state.update(account_pnl(self.state['deposit_before'], self.state['deposit_after'], gross))
        for obj in [self.state, *self.state['legs'].values()]:
            if 'error' in obj:
                obj.setdefault('resolved_errors', []).append(obj.pop('error'))
        self.save()

    def run(self, *, resume=False):
        if self.state is not None and not resume:
            raise ExecutionError('existing_run_requires_resume_no_new_entry')
        if self.state and self.state['stage'] == 'COMPLETE':
            raise ExecutionError('roundtrip_already_complete_no_new_orders')
        self.api.connect()
        if self.state and self.state['credential_fingerprint'] != self.api.identity:
            raise ExecutionError('resume_account_mismatch')
        if self.state is None:
            self.state = {'mode': 'BROKER_DEMO', 'purpose': 'USER_AUTHORIZED_CONNECTIVITY_TEST',
                'strategy_performance': 'NOT_APPLICABLE', 'host': DEMO_HOST, 'symbol': SYMBOL,
                'quantity': 1, 'credential_fingerprint': self.api.identity,
                'started_at': iso(self.clock()), 'stage': 'PREFLIGHT', 'safe_to_stop': False,
                'legs': {}, **git_info(), 'code_sha256': code_hash()}
            self.save()
        self.state.setdefault('invocations', []).append({'started_at': iso(self.clock()),
            'resume': resume, **git_info(), 'code_sha256': code_hash()})
        self.save()
        try:
            if not self.state['legs']:
                self.preflight()
                self.submit('entry')
            if 'exit' not in self.state['legs']:
                self.wait_leg('entry')
                self.submit('exit')
            self.wait_leg('exit')
            self.finish()
        except Exception as exc:
            self.state.update(stage='UNRESOLVED', safe_to_stop=False, error_type=type(exc).__name__,
                              error=str(exc) if isinstance(exc, ExecutionError) else 'unexpected_error_inspect_audit')
            self.save()
            raise
        return self.state


def execute_roundtrip(*, enable_demo_orders=False, resume=False):
    if not enable_demo_orders:
        raise ExecutionError('explicit_demo_flag_required')
    DEFAULT_RUN.mkdir(parents=True, exist_ok=True)
    with SingleWriter(ROOT / 'runtime/broker_demo.lock'):
        api = NHBrokerDemo(enable_demo_orders=True, audit_path=DEFAULT_RUN / 'broker_audit.jsonl')
        runner = DemoRoundTrip(api)
        return runner.run(resume=resume)
