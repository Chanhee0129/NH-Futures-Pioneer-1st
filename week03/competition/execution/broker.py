"""Broker adapters for the single-instrument state machine.

DemoBroker reuses the verified week04 pieces without modification: the fixed-host
read client (ReadClient), the write port (DemoOrderPort: DEMO only, limit orders
only, fresh permit <= 1 s old, durable write before the wire call), the account
snapshot and the allowlisted history/position parsers. It adds single-instrument
authorization (window, kill switch, flat account, spread, size, notional, margin,
loss limit, price envelope). There is no market order and no real-account path.

PaperBroker simulates fills against real quotes and is never reported as a DEMO fill.
"""
from datetime import datetime
from decimal import Decimal
from pathlib import Path
import time

from week03.archive.src.execution.nh_demo import number, quantity, Rejected, UnknownOrder  # noqa: F401
from week04.overseas.catalog import account_snapshot
from week04.overseas.demo_execution import DemoOrderPort, history_rows, positions
from week04.overseas.demo_risk import book as parse_book

from ..common import demo_only, kst, phase

DEPOSIT_FIELDS = ('dps_aset_amt', 'ord_psb_amt', 'cls_pl_amt', 'fee', 'etc_fee', 'ref_exrt')


def deposit_view(dep):
    """Numeric account values only (no account number); every key is optional."""
    out = {'cur_cd': dep.get('cur_cd'), 'biz_dt': dep.get('biz_dt')}
    for k, v in dep.items():
        if k in DEPOSIT_FIELDS or k.endswith('_amt') or k.endswith('_pl') or 'mrgn' in k or 'evl' in k:
            try:
                out[k] = str(number(v))
            except Exception:
                pass
    return out


class DemoBroker:
    is_simulated = False
    scope = 'NH_DEMO'

    def __init__(self, client, instruments, config, kill_path, *, orders_enabled=False, margins=None):
        demo_only()
        self.client, self.config, self.kill_path = client, config, Path(kill_path)
        self.instruments = {i['symbol']: i for i in instruments.values()}
        self.margins = margins or {}
        self.port = DemoOrderPort(client, {s: i['master'] for s, i in self.instruments.items()},
                                  self._authorize, enabled=orders_enabled)
        self.clock = client.clock
        self.expected_positions = lambda: {}
        self.entry_guard = lambda: None        # raises ValueError(code) when new entries are forbidden
        self.last_permit = None

    @property
    def wire_requests(self):
        return self.port.wire_requests

    @property
    def wire_acks(self):
        return self.port.wire_acks

    def set_persist_hook(self, hook):
        self.port.persist_before_send = hook

    def book(self, symbol, *, wait_seconds=0):
        """Fresh top of book (<= quote TTL old). Old data is never relabelled as current."""
        master = self.instruments[symbol]['master']
        deadline = time.monotonic() + wait_seconds
        while True:
            raw = self.client.read('bid-price', {'exch_cd': master['ExchName'], 'sym': symbol})
            try:
                b = parse_book(raw, master, self.client.last_received)
                b['received_at'] = self.client.last_received
                return b
            except ValueError as exc:
                if str(exc) != 'QUOTE_TTL' or time.monotonic() >= deadline:
                    raise
                time.sleep(.4)

    def snapshot(self):
        snap = account_snapshot(self.client)
        return {'positions': positions(snap['positions']), 'position_rows': snap['positions'],
                'pending': len(snap['pending']), 'orders': history_rows(snap['orders']),
                'deposit': deposit_view(snap['deposit']), 'at': self.client.clock()}

    def place(self, request, *, closing=False, cancel_id=None):
        return self.port.place(request, closing=closing, cancel_id=cancel_id)

    # ---- fresh authorization, called by DemoOrderPort immediately before the wire ----
    def _authorize(self, req, closing):
        demo_only()
        now = self.client.clock()
        if req.get('cancel_id'):
            return {'approved': True, 'environment': 'DEMO', 'at': self.client.clock()}
        inst = self.instruments[req['symbol']]
        tick = number(inst['tick'])
        risk = self.config['risk']
        snap = self.snapshot()
        expected = self.expected_positions()
        if snap['pending'] or snap['positions'] != expected:
            raise ValueError('ACCOUNT_INTERFERENCE')
        if closing:
            pos = snap['positions'].get(req['symbol'], 0)
            if not pos or req['side'] != ('SELL' if pos > 0 else 'BUY') or req['quantity'] > abs(pos):
                raise ValueError('EXIT_WOULD_INCREASE_EXPOSURE')
            rows = [r for r in snap['position_rows'] if str(r['occurs1_sym']).strip() == req['symbol']]
            if sum(quantity(r['occurs1_cls_psb_qty']) for r in rows) < req['quantity']:
                raise ValueError('POSITION_CLOSABLE_QUANTITY')
            b = self.book(req['symbol'], wait_seconds=15)
            price = b['ask'] + tick if req['side'] == 'BUY' else b['bid'] - tick
            self.last_permit = {'closing': True, 'bid': str(b['bid']), 'ask': str(b['ask']), 'at': now.isoformat()}
            return {'approved': True, 'environment': 'DEMO', 'at': self.client.clock(), 'limit_price': str(price)}
        if phase(self.config, now) != 'ENTRY_ALLOWED':
            raise ValueError('ENTRY_WINDOW_CLOSED')
        if self.kill_path.exists():
            raise ValueError('KILL_SWITCH')
        self.entry_guard()
        if req['quantity'] > risk['max_contracts'] or expected:
            raise ValueError('POSITION_LIMIT')
        if (inst['deadline'] - kst(now).date()).days <= self.config['min_days_to_deadline']:
            raise ValueError('EXPIRY_OR_DELIVERY_WINDOW')
        b = self.book(req['symbol'], wait_seconds=5)
        if (b['ask'] - b['bid']) / tick > risk['max_spread_ticks']:
            raise ValueError('SPREAD_COST')
        if (b['ask_qty'] if req['side'] == 'BUY' else b['bid_qty']) < req['quantity']:
            raise ValueError('QUOTE_SIZE')
        price = b['ask'] + tick if req['side'] == 'BUY' else b['bid'] - tick
        if abs(price - number(req['anchor_price'])) > tick * risk['price_protection_ticks']:
            raise ValueError('PRICE_PROTECTION_ENVELOPE')
        fx = Decimal(snap['deposit']['ref_exrt'])
        if price * number(inst['multiplier']) * req['quantity'] * fx > risk['max_gross_krw']:
            raise ValueError('NOTIONAL_CAP')
        margin = self.margins.get(inst['root'])
        if margin is None:
            raise ValueError('MARGIN_UNVERIFIED')
        if Decimal(snap['deposit']['ord_psb_amt']) < number(margin) * req['quantity'] + 100:
            raise ValueError('MARGIN_INSUFFICIENT')
        oq = self.client.read('orderable-quantity', {'sym': req['symbol'], 'glb_ord_tp_cd': '2',
                                                     'ord_pric': str(price), 'stop_pric': ''})
        field = 'new_buy_ord_psb_qty' if req['side'] == 'BUY' else 'new_sel_ord_psb_qty'
        if oq.get('cur_cd') != 'USD' or quantity(oq[field]) < req['quantity']:
            raise ValueError('ORDERABLE_QUANTITY')
        if phase(self.config, self.client.clock()) != 'ENTRY_ALLOWED':
            raise ValueError('ENTRY_WINDOW_CLOSED')
        self.last_permit = {'closing': False, 'bid': str(b['bid']), 'ask': str(b['ask']), 'at': now.isoformat()}
        return {'approved': True, 'environment': 'DEMO', 'at': self.client.clock(), 'limit_price': str(price)}


class PaperBroker:
    """Real quotes, simulated fills. Marketable limits fill at the quoted touch."""
    is_simulated = True
    scope = 'PAPER'

    def __init__(self, quotes, instruments, config, *, clock):
        self.quotes, self.config, self.clock = quotes, config, clock
        self.instruments = {i['symbol']: i for i in instruments.values()}
        self.orders, self.positions = [], {}
        self.expected_positions = lambda: {}
        self.entry_guard = lambda: None
        self.persist = None
        self.wire_requests = self.wire_acks = 0
        self.realized = Decimal(0)

    def set_persist_hook(self, hook):
        self.persist = hook

    def book(self, symbol, *, wait_seconds=0):
        return self.quotes(symbol, wait_seconds)

    def snapshot(self):
        return {'positions': {k: v for k, v in self.positions.items() if v}, 'position_rows': [],
                'pending': sum(o['remaining'] > 0 for o in self.orders), 'orders': [dict(o) for o in self.orders],
                'deposit': {'cur_cd': 'USD', 'ref_exrt': '0', 'simulated': True}, 'at': self.clock()}

    def place(self, request, *, closing=False, cancel_id=None):
        if cancel_id:
            for o in self.orders:
                if o['order_id'] == cancel_id and o['remaining']:
                    o.update(cancelled=o['remaining'], remaining=0)
            return 'P' + str(len(self.orders)) + 'C'
        inst = self.instruments[request['symbol']]
        tick = number(inst['tick'])
        if not closing:
            if phase(self.config, self.clock()) != 'ENTRY_ALLOWED':
                raise Rejected('LOCAL_PRECHECK_ENTRY_WINDOW_CLOSED')
            try:
                self.entry_guard()
            except ValueError as exc:
                raise Rejected('LOCAL_PRECHECK_' + str(exc)) from None
        b = self.book(request['symbol'], wait_seconds=15 if closing else 5)
        if not closing and (b['ask'] - b['bid']) / tick > self.config['risk']['max_spread_ticks']:
            raise Rejected('LOCAL_PRECHECK_SPREAD_COST')
        price = b['ask'] + tick if request['side'] == 'BUY' else b['bid'] - tick
        request['limit_price'] = str(price)
        if self.persist:
            self.persist(request)
        fill = b['ask'] if request['side'] == 'BUY' else b['bid']
        oid = 'P' + str(len(self.orders) + 1)
        stamp = self.clock().strftime('%H%M%S')
        self.orders.append({'order_id': oid, 'symbol': request['symbol'], 'side': request['side'],
                            'quantity': request['quantity'], 'filled': request['quantity'], 'remaining': 0,
                            'cancelled': 0, 'average_price': str(fill), 'fill_id': oid, 'status': 'SIM',
                            'kind': '1', 'original_id': '0', 'limit_price': str(price),
                            'server_received_at': stamp, 'server_filled_at': stamp})
        signed = request['quantity'] * (1 if request['side'] == 'BUY' else -1)
        self.positions[request['symbol']] = self.positions.get(request['symbol'], 0) + signed
        self.wire_requests += 1
        self.wire_acks += 1
        return oid
