"""Single-instrument order state machine with a durable ledger and REST reconciliation.

READY -> INTENT -> SUBMITTED -> ACK -> PARTIAL/FILLED -> MANAGE -> EXIT (or CANCEL)
      -> BROKER_RECONCILED_FLAT -> READY

Rules carried over from the verified week04 executor:
* every order has a stable local key and is written to disk BEFORE the wire call;
* REST order history / positions / pending are the truth; an unknown response is
  reconciled by inquiry and is never re-sent blindly;
* NH DEMO drops cancelled overseas orders from order history (audit finding F36),
  so a vanished order counts as cancelled only when a cancel was requested, nothing
  is pending, and the account position equals exactly the fills this ledger knows;
* a close that did not fill is never recorded as flat; the machine ends in
  RECOVERY_REQUIRED and prints manual instructions.
Exits and reconciliation need no LLM, event feed or research component.
"""
from datetime import datetime
from decimal import Decimal
import time

from week03.run import atomic_json
from week03.archive.src.execution.nh_demo import Rejected, UnknownOrder

from ..common import KST, append_jsonl, sha
from ..strategy.hypotheses import LONG, exit_levels, trail

FINAL = ('FILLED', 'CANCELLED', 'REJECTED')
MANUAL = ('RECOVERY_REQUIRED: the DEMO account does not match the ledger. Stop the runner, open the NH DEMO HTS, '
          'cancel every working order and close the listed position manually, then run `recover`.')


class RecoveryRequired(Exception):
    pass


class TradeMachine:
    def __init__(self, broker, directory, config, instruments, *, clock, sleep=time.sleep, run_id='run'):
        self.broker, self.dir, self.config = broker, directory, config
        self.instruments = {i['symbol']: i for i in instruments.values()}
        self.clock, self.sleep, self.run_id = clock, sleep, run_id
        self.path = directory / 'state.json'
        self.data = None
        if self.path.exists():
            import json
            doc = json.loads(self.path.read_text(encoding='utf-8'))
            signature = doc.pop('checksum')
            if signature != sha(doc):
                raise ValueError('STATE_CORRUPT')
            self.data = doc
        broker.expected_positions = self.expected_positions
        broker.entry_guard = self.entry_guard
        broker.set_persist_hook(self._before_send)

    # ---- persistence ---------------------------------------------------------------
    def save(self):
        atomic_json(self.path, {**self.data, 'checksum': sha(self.data)})

    def event(self, state, **fields):
        self.data['state'] = state
        row = {'at': self.clock().isoformat(), 'run_id': self.run_id, 'state': state, **fields}
        self.save()
        append_jsonl(self.dir / 'events.jsonl', row)
        return row

    def _log_order(self, o, note):
        append_jsonl(self.dir / 'orders.jsonl', {'at': self.clock().isoformat(), 'note': note, 'scope': self.broker.scope,
                                                **{k: o.get(k) for k in ('key', 'trade_id', 'symbol', 'side', 'quantity', 'limit_price',
                                                                         'closing', 'state', 'order_id', 'filled', 'average_price',
                                                                         'reject_reason', 'sent_at')}})

    def _before_send(self, req):
        if req.get('is_cancel'):
            self.event('CANCEL_SUBMITTED', key=req['key'])
            return
        for o in self._orders():
            if o['key'] == req['key']:
                o['limit_price'] = str(req['limit_price'])
                o['state'] = 'SUBMITTED'
        self.event('SUBMITTED', key=req['key'], final_limit_price=str(req['limit_price']))

    # ---- views ---------------------------------------------------------------------
    @property
    def trade(self):
        return self.data.get('trade') if self.data else None

    def _orders(self):
        return self.trade['orders'] if self.trade else []

    def expected_positions(self):
        out = {}
        for o in self._orders():
            q = o.get('filled', 0) * (1 if o['side'] == 'BUY' else -1)
            out[o['symbol']] = out.get(o['symbol'], 0) + q
        return {s: q for s, q in out.items() if q}

    def entry_guard(self):
        """Deterministic entry stops; raised codes are logged as block reasons."""
        r = self.config['risk']
        d = self.data
        if d['state'] == 'RECOVERY_REQUIRED':
            raise ValueError('RECOVERY_REQUIRED')
        if d['realized_net_usd'] <= -float(r['strategy_loss_limit_usd']):
            raise ValueError('STRATEGY_LOSS_LIMIT')
        if d['consecutive_losses'] >= r['max_consecutive_losses']:
            raise ValueError('CONSECUTIVE_LOSS_STOP')
        if sum(1 for t in d['trades'] if t.get('entry_price') is not None) >= r['max_trades_per_day']:
            raise ValueError('MAX_TRADES_PER_DAY')
        if d.get('last_exit_at'):
            elapsed = (self.clock() - datetime.fromisoformat(d['last_exit_at'])).total_seconds()
            if elapsed < r['cooldown_seconds']:
                raise ValueError('COOLDOWN')

    # ---- lifecycle -----------------------------------------------------------------
    def start(self):
        """Fresh run: the account must be flat with nothing pending."""
        if self.data is not None:
            raise ValueError('EXISTING_STATE_RECOVER_FIRST')
        snap = self.broker.snapshot()
        if snap['positions'] or snap['pending']:
            raise ValueError('ACCOUNT_NOT_FLAT')
        self.data = {'version': 1, 'run_id': self.run_id, 'scope': self.broker.scope, 'state': 'READY', 'trade': None,
                     'trades': [], 'realized_net_usd': 0.0, 'consecutive_losses': 0, 'last_exit_at': None,
                     'request_count': 0, 'baseline_order_ids': [r['order_id'] for r in snap['orders']],
                     'deposit_at_start': snap['deposit']}
        self.event('READY', positions=0, pending=0)
        return snap

    def _known_ids(self):
        ids = set(self.data['baseline_order_ids'])
        for t in self.data['trades'] + ([self.trade] if self.trade else []):
            for o in t['orders']:
                for k in ('order_id', 'cancel_order_id'):
                    if o.get(k):
                        ids.add(o[k])
        return ids

    def refresh(self):
        """Pull REST truth into the ledger. Foreign orders stop the machine."""
        snap = self.broker.snapshot()
        rows = snap['orders']
        known = self._known_ids()
        for o in self._orders():
            if not o.get('order_id') and o['state'] == 'UNKNOWN':
                # exactly one new order with identical fields after our send time, else stay unknown
                choices = [r for r in rows if r['order_id'] not in known and r['kind'] == '1'
                           and all(r[k] == o[k] for k in ('symbol', 'side', 'quantity'))
                           and Decimal(r['limit_price']) == Decimal(o['limit_price'])
                           and r['server_received_at'] >= o['sent_kst']]
                if len(choices) == 1:
                    o['order_id'] = choices[0]['order_id']
                    o['state'] = 'ACK'
                    known.add(o['order_id'])
                    self.event('ACK', key=o['key'], recovered_by_inquiry=True)
            if not o.get('order_id'):
                continue
            matches = [r for r in rows if r['order_id'] == o['order_id']]
            if not matches:
                if o['state'] not in FINAL:
                    if (o.get('cancel_attempted') and not snap['pending']
                            and snap['positions'] == self.expected_positions()):
                        o.update(state='CANCELLED', cancelled=o['quantity'] - o.get('filled', 0), remaining=0)
                        self.event('CANCELLED', key=o['key'], reason='VANISHED_AFTER_CANCEL_POSITIONS_CONSISTENT')
                    else:
                        o['state'] = 'UNKNOWN'
                continue
            r = max(matches, key=lambda x: x['filled'])
            if any(r[k] != o[k] for k in ('symbol', 'side', 'quantity')) or r['filled'] < o.get('filled', 0):
                raise RecoveryRequired('ORDER_RECONCILIATION_MISMATCH')
            before, was = o.get('filled', 0), o['state']
            o.update(filled=r['filled'], remaining=r['remaining'], cancelled=r['cancelled'],
                     average_price=r['average_price'], server_received_at=r['server_received_at'],
                     server_filled_at=r['server_filled_at'])
            o['fill_ids'] = sorted(set(o.get('fill_ids', [])) | {x['fill_id'] for x in matches if x['filled']})
            if r['filled'] == o['quantity'] and r['remaining'] == 0:
                o['state'] = 'FILLED'
            elif r['cancelled'] + r['filled'] == o['quantity'] and r['remaining'] == 0:
                o['state'] = 'CANCELLED'
            elif r['status'] == '9' and r['filled'] == 0:
                o['state'] = 'REJECTED'
            elif r['filled'] > 0:
                o['state'] = 'PARTIAL'
            elif o['state'] not in ('ACK',):
                o['state'] = 'ACK'
            if r['filled'] > before:
                append_jsonl(self.dir / 'fills.jsonl', {
                    'at': self.clock().isoformat(), 'scope': self.broker.scope, 'key': o['key'], 'trade_id': o['trade_id'],
                    'symbol': o['symbol'], 'side': o['side'], 'filled_total': r['filled'], 'new_quantity': r['filled'] - before,
                    'average_price': r['average_price'], 'server_filled_at': r['server_filled_at'],
                    'order_id': o['order_id'], 'fill_ids': o['fill_ids']})
            if was != o['state']:
                self.event(o['state'], key=o['key'], filled=o['filled'])
                self._log_order(o, 'state_change')
        foreign = [r for r in rows if r['order_id'] not in known
                   and not (r['kind'] == '3' and str(int(r['original_id'] or '0')) in known)]
        if foreign and not getattr(self.broker, 'is_simulated', False):
            self.event('RECOVERY_REQUIRED', reason='OTHER_ACCOUNT_ORDER_DETECTED', count=len(foreign))
            raise RecoveryRequired('OTHER_ACCOUNT_ORDER_DETECTED')
        self.save()
        return snap

    def _submit(self, request, key, *, closing):
        existing = [o for o in self._orders() if o['key'] == key]
        if existing:
            return existing[0]                       # persistent idempotency: never send a key twice
        now = self.clock()
        o = {**request, 'key': key, 'trade_id': self.trade['trade_id'], 'closing': closing, 'state': 'INTENT',
             'filled': 0, 'remaining': request['quantity'], 'cancelled': 0, 'limit_price': str(request['limit_price']),
             'sent_at': now.isoformat(), 'sent_kst': now.astimezone(KST).strftime('%Y%m%d%H%M%S')}
        self.trade['orders'].append(o)
        self.data['request_count'] += 1
        self.event('INTENT', key=key, closing=closing, symbol=o['symbol'], side=o['side'], quantity=o['quantity'])
        self._log_order(o, 'intent')
        try:
            o['order_id'] = self.broker.place(o, closing=closing)
            o['state'] = 'ACK'
            self.event('ACK', key=key)
        except Rejected as exc:
            o.update(state='REJECTED', remaining=0, reject_reason=str(exc))
            self.event('REJECTED', key=key, reason=str(exc))
        except UnknownOrder as exc:
            o['state'] = 'UNKNOWN'
            self.event('UNKNOWN', key=key, reason=str(exc))
        except ValueError as exc:
            # DemoOrderPort raises ValueError only before the wire (disabled port, stale permit).
            o.update(state='REJECTED', remaining=0, reject_reason='LOCAL_' + str(exc))
            self.event('REJECTED', key=key, reason='LOCAL_' + str(exc))
        self._log_order(o, 'submitted')
        return o

    def _await(self, o, seconds):
        deadline = time.monotonic() + seconds
        while True:
            self.refresh()
            if o['state'] in FINAL or time.monotonic() >= deadline:
                return o['state']
            self.sleep(1.0)

    def _cancel(self, o):
        if o['state'] in FINAL:
            return
        if not o.get('order_id'):
            raise RecoveryRequired('CANCEL_WITHOUT_ORDER_ID')
        if not o.get('cancel_attempted'):
            o['cancel_attempted'] = True
            self.data['request_count'] += 1
            self.event('CANCEL', key=o['key'])
            try:
                o['cancel_order_id'] = self.broker.place({**o, 'quantity': o['remaining'] or o['quantity'], 'is_cancel': True},
                                                         closing=True, cancel_id=o['order_id'])
            except (Rejected, UnknownOrder):
                pass                                 # a racing fill is resolved by inquiry below
            self.save()
        self._await(o, 10)
        if o['state'] not in FINAL:
            self.event('RECOVERY_REQUIRED', reason='CANCEL_NOT_CONFIRMED', key=o['key'])
            raise RecoveryRequired('CANCEL_NOT_CONFIRMED')

    def _resolve_unknown(self, o):
        """An order whose wire result is unknown and that inquiry cannot find.

        Never re-sent. It is closed as 'not at the broker' only after repeated inquiries show
        nothing pending and positions equal to the fills this ledger knows; otherwise stop.
        """
        for _ in range(5):
            snap = self.refresh()
            if o['state'] != 'UNKNOWN':
                return
            self.sleep(2.0)
        if snap['pending'] or snap['positions'] != self.expected_positions():
            self.event('RECOVERY_REQUIRED', reason='UNKNOWN_ORDER_AND_ACCOUNT_MISMATCH', key=o['key'])
            raise RecoveryRequired('UNKNOWN_ORDER_AND_ACCOUNT_MISMATCH')
        o.update(state='CANCELLED', remaining=0, cancelled=o['quantity'] - o.get('filled', 0),
                 reject_reason='UNKNOWN_RESPONSE_NOT_FOUND_AT_BROKER')
        self.event('CANCELLED', key=o['key'], reason='UNKNOWN_RESOLVED_NO_PENDING_POSITIONS_CONSISTENT')

    def open(self, signal, quantity=1, purpose='STRATEGY'):
        """Entry attempt. Returns True when a position is held afterwards."""
        if self.data['state'] != 'READY' or self.trade is not None:
            raise ValueError('NOT_READY')
        inst = self.instruments[signal['symbol']]
        side = 'BUY' if signal['direction'] == LONG else 'SELL'
        trade_id = f"{self.run_id}-T{len(self.data['trades']) + 1}"
        self.data['trade'] = {'trade_id': trade_id, 'purpose': purpose, 'signal_id': signal['signal_id'], 'root': inst['root'],
                              'symbol': signal['symbol'], 'direction': signal['direction'], 'hypothesis': signal['hypothesis'],
                              'plan': signal['plan'], 'intended_quantity': quantity, 'orders': [],
                              'exit': signal.get('exit') or {k: self.config['strategy']['exit'][k]
                                                             for k in ('trail_after_r', 'trail_atr', 'max_holding_seconds')},
                              'opened_at': self.clock().isoformat(), 'signal_bar_end': str(signal['bar_end'])}
        req = {'symbol': signal['symbol'], 'side': side, 'quantity': quantity,
               'limit_price': str(signal['reference_price']), 'anchor_price': str(signal['reference_price'])}
        o = self._submit(req, trade_id + '-entry', closing=False)
        if o['state'] == 'UNKNOWN':
            self._resolve_unknown(o)
        if o['state'] not in FINAL:
            state = self._await(o, self.config['risk']['fill_wait_seconds'])
            if state == 'UNKNOWN':
                self._resolve_unknown(o)
            if o['state'] not in FINAL:
                self._cancel(o)                      # may race with a fill; refresh decides
        self.refresh()
        filled = o.get('filled', 0)
        if not filled:
            self._finish(reason='ENTRY_' + o['state'] + (':' + o.get('reject_reason', '') if o.get('reject_reason') else ''))
            return False
        price = float(o['average_price'])
        t = self.trade
        t.update(quantity=filled, entry_price=price, entry_filled_at=self.clock().isoformat(),
                 levels=exit_levels(signal, price, inst['tick']), partial_entry=filled < quantity,
                 best_price=price, worst_price=price)
        self.event('MANAGE', trade_id=trade_id, quantity=filled, entry_price=price, levels=t['levels'])
        append_jsonl(self.dir / 'positions.jsonl', {'at': self.clock().isoformat(), 'scope': self.broker.scope,
                                                    'symbol': t['symbol'], 'quantity': filled * (1 if side == 'BUY' else -1),
                                                    'entry_price': price, 'levels': t['levels'], 'trade_id': trade_id})
        return True

    def manage(self, book, now, feature=None):
        """Exit reason for the held position given a fresh quote, else None."""
        t = self.trade
        if not t or self.data['state'] != 'MANAGE':
            return None
        inst = self.instruments[t['symbol']]
        long = t['direction'] == LONG
        mark = float(book['bid'] if long else book['ask'])        # the price we can actually exit at
        t['best_price'] = max(t['best_price'], mark) if long else min(t['best_price'], mark)
        t['worst_price'] = min(t['worst_price'], mark) if long else max(t['worst_price'], mark)
        if feature is not None and feature['t'].isoformat() != t.get('trailed_bar'):
            t['levels'] = trail(t['levels'], t['direction'], feature, t['exit'], t['entry_price'], inst['tick'])
            t['trailed_bar'] = feature['t'].isoformat()
        levels = t['levels']
        held = (now - datetime.fromisoformat(t['entry_filled_at'])).total_seconds()
        from ..common import phase
        if phase(self.config, now) in ('FLATTEN', 'CLOSED'):
            return 'TIME_FLATTEN'
        if (mark <= levels['stop']) if long else (mark >= levels['stop']):
            return 'TRAILING_STOP' if levels.get('trailing') else 'STOP'
        if (mark >= levels['target']) if long else (mark <= levels['target']):
            return 'TARGET'
        if held >= t['exit']['max_holding_seconds']:
            return 'MAX_HOLDING'
        unrealized = (mark - t['entry_price']) * (1 if long else -1) * inst['multiplier'] * t['quantity']
        if self.data['realized_net_usd'] + unrealized <= -float(self.config['risk']['strategy_loss_limit_usd']):
            return 'STRATEGY_LOSS_LIMIT'
        self.save()
        return None

    def close(self, reason):
        """Flatten the held position with marketable limits; verify flat by REST."""
        t = self.trade
        if not t:
            return None
        self.event('EXIT', trade_id=t['trade_id'], reason=reason)
        t.setdefault('exit_reason', reason)
        for o in list(t['orders']):
            if o['state'] not in FINAL and o['state'] != 'UNKNOWN':
                self._cancel(o)
        attempts = self.config['risk']['close_attempts']
        for attempt in range(attempts):
            snap = self.refresh()
            expected = self.expected_positions()
            if snap['positions'] != expected:
                self.event('RECOVERY_REQUIRED', reason='EXIT_ACCOUNT_MISMATCH', broker=snap['positions'], ledger=expected)
                raise RecoveryRequired('EXIT_ACCOUNT_MISMATCH')
            q = expected.get(t['symbol'], 0)
            if not q:
                break
            prior = sum(1 for o in t['orders'] if o['closing'])
            req = {'symbol': t['symbol'], 'side': 'SELL' if q > 0 else 'BUY', 'quantity': abs(q),
                   'limit_price': str(t['entry_price']), 'anchor_price': str(t['entry_price'])}
            o = self._submit(req, f"{t['trade_id']}-close-{prior + 1}", closing=True)
            if o['state'] not in FINAL and o['state'] != 'UNKNOWN':
                if self._await(o, self.config['risk']['fill_wait_seconds']) not in FINAL:
                    self._cancel(o)
            elif o['state'] == 'UNKNOWN':
                self._resolve_unknown(o)
                if o['state'] not in FINAL:
                    if self._await(o, self.config['risk']['fill_wait_seconds']) not in FINAL:
                        self._cancel(o)
        snap = self.refresh()
        if snap['positions'] or snap['pending'] or self.expected_positions():
            self.event('RECOVERY_REQUIRED', reason='CLOSE_NOT_FILLED', broker=snap['positions'], pending=snap['pending'])
            raise RecoveryRequired('CLOSE_NOT_FILLED')
        return self._finish(reason=reason, snapshot=snap)

    def _finish(self, *, reason, snapshot=None):
        """Trade bookkeeping after the broker confirmed flat (or nothing ever filled)."""
        t = self.trade
        inst = self.instruments[t['symbol']]
        costs = self.config['costs']
        gross = 0.0
        contracts = 0
        for o in t['orders']:
            if o.get('filled'):
                gross += (1 if o['side'] == 'SELL' else -1) * float(o['average_price']) * o['filled'] * inst['multiplier']
                contracts += o['filled']
        fees = contracts * costs['fee_per_side_usd']
        exits = [o for o in t['orders'] if o['closing'] and o.get('filled')]
        t.update(state='BROKER_RECONCILED_FLAT', exit_reason=t.get('exit_reason', reason), closed_at=self.clock().isoformat(),
                 gross_usd=round(gross, 2), fee_estimate_usd=fees, net_usd=round(gross - fees, 2),
                 exit_price=(sum(float(o['average_price']) * o['filled'] for o in exits) / sum(o['filled'] for o in exits)
                             if exits else None),
                 fee_basis='public NH E-micro tariff x filled contracts (estimate; deposit fee delta recorded separately)',
                 deposit_after=(snapshot or {}).get('deposit'))
        deposit = (snapshot or {}).get('deposit') or {}
        previous = self.data.get('last_deposit') or self.data.get('deposit_at_start') or {}
        if contracts and 'fee' in deposit and 'fee' in previous and 'cls_pl_amt' in deposit and 'cls_pl_amt' in previous:
            fee_actual = round(float(deposit['fee']) - float(previous['fee']), 2)
            gross_actual = round(float(deposit['cls_pl_amt']) - float(previous['cls_pl_amt']), 2)
            t.update(fee_actual_usd=fee_actual, gross_actual_usd=gross_actual, net_actual_usd=round(gross_actual - fee_actual, 2),
                     pnl_matches_broker=abs(gross_actual - t['gross_usd']) < 0.005,
                     pnl_basis='NH DEMO deposit delta (fee, cls_pl_amt) between reconciled-flat snapshots')
            t['net_usd'] = t['net_actual_usd']
        if deposit:
            self.data['last_deposit'] = deposit
        self.data['trades'].append(t)
        self.data['trade'] = None
        if contracts:
            self.data['realized_net_usd'] = round(self.data['realized_net_usd'] + t['net_usd'], 2)
            self.data['consecutive_losses'] = self.data['consecutive_losses'] + 1 if t['net_usd'] < 0 else 0
            self.data['last_exit_at'] = self.clock().isoformat()
        self.event('BROKER_RECONCILED_FLAT', trade_id=t['trade_id'], reason=t['exit_reason'], net_usd=t['net_usd'],
                   contracts=contracts, positions=0, pending=0)
        append_jsonl(self.dir / 'positions.jsonl', {'at': self.clock().isoformat(), 'scope': self.broker.scope,
                                                    'symbol': t['symbol'], 'quantity': 0, 'trade_id': t['trade_id'],
                                                    'net_usd': t['net_usd'], 'exit_reason': t['exit_reason']})
        self.event('READY')
        return t

    def recover(self):
        """After a restart or RECOVERY_REQUIRED: resolve orders by inquiry, flatten, never re-enter."""
        if self.data is None:
            raise ValueError('NO_STATE')
        for o in self._orders():
            if o['state'] in ('INTENT', 'SUBMITTED'):
                o['state'] = 'UNKNOWN'               # the wire result was never recorded
        self.event('RECOVERING')
        snap = self.refresh()
        if self.trade is None:
            if snap['positions'] or snap['pending']:
                self.event('RECOVERY_REQUIRED', reason='ACCOUNT_HAS_UNOWNED_EXPOSURE', broker=snap['positions'], pending=snap['pending'])
                raise RecoveryRequired('ACCOUNT_HAS_UNOWNED_EXPOSURE')
            self.event('READY', recovered=True)
            return None
        unknown = [o for o in self._orders() if o['state'] == 'UNKNOWN']
        if unknown and snap['positions'] != self.expected_positions():
            self.event('RECOVERY_REQUIRED', reason='UNKNOWN_ORDER_AND_POSITION_MISMATCH')
            raise RecoveryRequired('UNKNOWN_ORDER_AND_POSITION_MISMATCH')
        for o in unknown:
            if not snap['pending']:
                # nothing working and positions equal known fills: the order did not survive
                o.update(state='CANCELLED', remaining=0, cancelled=o['quantity'] - o.get('filled', 0))
                self.event('CANCELLED', key=o['key'], reason='UNKNOWN_RESOLVED_NO_PENDING_POSITIONS_CONSISTENT')
        if self.expected_positions() and 'entry_price' not in self.trade:
            entry = next(o for o in self._orders() if not o['closing'] and o.get('filled'))
            self.trade.update(quantity=entry['filled'], entry_price=float(entry['average_price']),
                              entry_filled_at=self.clock().isoformat(), best_price=float(entry['average_price']),
                              worst_price=float(entry['average_price']))
        self.data['state'] = 'MANAGE'
        return self.close('RECOVERY_FLATTEN')
