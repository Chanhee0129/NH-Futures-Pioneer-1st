"""Deterministic fakes for offline tests: a scripted broker and synthetic bars."""
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import math
import random

from week03.archive.src.execution.nh_demo import Rejected, UnknownOrder
from week03.competition.common import KST, load_config

UTC = timezone.utc


def config():
    c = load_config()
    c['risk']['fill_wait_seconds'] = 0
    c['risk']['cooldown_seconds'] = 0
    return c


def instruments():
    master = {'code': 'MGCZ26', 'ExchName': 'FCME', 'tick': 0.1, 'tick_value': 1, 'multiplier': 10, 'comd': 'MGC', 'yymm': '202612'}
    day = datetime(2026, 11, 30).date()
    return {'MGC': {'root': 'MGC', 'symbol': 'MGCZ26', 'exchange_code': 'FCME', 'month': '202612', 'tick': 0.1,
                    'tick_value': 1.0, 'multiplier': 10.0, 'master': master, 'expiry': day, 'first_notice': day,
                    'deadline': day, 'delivery': 'PHYSICAL', 'hours_kst': '08:00 ~ 07:00', 'role': 'primary',
                    'venue': 'COMEX', 'unit': '10 troy oz'}}


class Clock:
    def __init__(self, at=None):
        self.at = at or datetime(2026, 11, 12, 15, 30, tzinfo=KST).astimezone(UTC)

    def __call__(self):
        return self.at

    def advance(self, seconds):
        self.at += timedelta(seconds=seconds)


class FakeBroker:
    """Scriptable account. `script` maps an order key to a behaviour:
    fill (default), partial:<n>, rest, reject, unknown_filled, unknown_lost, fill_on_cancel, vanish_on_cancel."""
    is_simulated = False
    scope = 'NH_DEMO'

    def __init__(self, clock, bid=4000.0, ask=4000.2):
        self.clock, self.bid, self.ask = clock, bid, ask
        self.rows, self.script, self.sent = [], {}, []
        self.expected_positions = lambda: {}
        self.entry_guard = lambda: None
        self.persist = None
        self.wire_requests = self.wire_acks = 0
        self.fail_snapshots = 0
        self.foreign = []

    def set_persist_hook(self, hook):
        self.persist = hook

    def book(self, symbol, *, wait_seconds=0):
        return {'bid': Decimal(str(self.bid)), 'ask': Decimal(str(self.ask)), 'bid_qty': 5, 'ask_qty': 5, 'at': self.clock()}

    def _positions(self):
        out = {}
        for r in self.rows + self.foreign:
            if r['kind'] == '1' and r['filled']:
                out[r['symbol']] = out.get(r['symbol'], 0) + r['filled'] * (1 if r['side'] == 'BUY' else -1)
        return {k: v for k, v in out.items() if v}

    def snapshot(self):
        if self.fail_snapshots:
            self.fail_snapshots -= 1
            raise ValueError('overseas_transport_failed')
        visible = [dict(r) for r in self.rows + self.foreign if not r.get('hidden')]
        return {'positions': self._positions(), 'position_rows': [],
                'pending': sum(1 for r in self.rows if r['remaining'] and not r.get('hidden')),
                'orders': visible, 'deposit': {'cur_cd': 'USD', 'ref_exrt': '1336.7', 'fee': '0', 'tot_acc_aset_wth_amt': '100000'},
                'at': self.clock()}

    def _row(self, req, filled):
        oid = str(1000 + len(self.rows) + 1)
        price = self.ask if req['side'] == 'BUY' else self.bid
        stamp = self.clock().astimezone(KST).strftime('%Y%m%d%H%M%S')
        return {'order_id': oid, 'symbol': req['symbol'], 'side': req['side'], 'quantity': req['quantity'], 'filled': filled,
                'remaining': req['quantity'] - filled, 'cancelled': 0, 'average_price': str(price) if filled else '0',
                'fill_id': oid if filled else '', 'status': '1', 'kind': '1', 'original_id': '0',
                'limit_price': str(Decimal(str(req['limit_price']))), 'server_received_at': stamp, 'server_filled_at': stamp}

    def place(self, req, *, closing=False, cancel_id=None):
        self.sent.append({'key': req['key'], 'closing': closing, 'cancel_id': cancel_id})
        if cancel_id:
            if self.persist:
                self.persist(req)
            for r in self.rows:
                if r['order_id'] == cancel_id and r['remaining']:
                    how = r.get('on_cancel')
                    if how == 'fill':
                        r.update(filled=r['quantity'], remaining=0, average_price=str(self.ask if r['side'] == 'BUY' else self.bid), fill_id=r['order_id'])
                    elif how == 'vanish':
                        r.update(hidden=True, remaining=0)
                    else:
                        r.update(cancelled=r['remaining'], remaining=0)
            return '9' + cancel_id
        if not closing:
            try:
                self.entry_guard()
            except ValueError as exc:
                raise Rejected('LOCAL_PRECHECK_' + str(exc)) from None
        how = self.script.get(req['key'], 'fill')
        if how == 'reject':
            raise Rejected('ORDER_BUSINESS_REJECTED_1234')
        if self.persist:
            self.persist(req)
        self.wire_requests += 1
        if how == 'unknown_lost':
            raise UnknownOrder('ORDER_TRANSPORT_UNKNOWN')
        if how.startswith('partial:'):
            row = self._row(req, int(how.split(':')[1]))
        elif how in ('rest', 'fill_on_cancel', 'vanish_on_cancel'):
            row = self._row(req, 0)
            row['on_cancel'] = {'fill_on_cancel': 'fill', 'vanish_on_cancel': 'vanish'}.get(how)
        else:
            row = self._row(req, req['quantity'])
        self.rows.append(row)
        if how == 'unknown_filled':
            raise UnknownOrder('ORDER_TRANSPORT_UNKNOWN')
        self.wire_acks += 1
        return row['order_id']


def signal(direction='LONG', price=4000.0, risk_ticks=10, target_ticks=15):
    return {'signal_id': 'MGC-TEST-H1-1', 'root': 'MGC', 'symbol': 'MGCZ26', 'hypothesis': 'H1', 'variant': 'trend_alignment',
            'decision': direction, 'direction': direction, 'bar_end': datetime(2026, 11, 12, 15, 30, tzinfo=KST),
            'reference_price': price, 'atr': 1.0, 'reasons': [], 'features': {}, 'weight': 1.0, 'event': 'NOT_APPLIED',
            'plan': {'risk_ticks': risk_ticks, 'target_ticks': target_ticks, 'risk_usd': 17, 'reward_usd': 15, 'cost_usd': 7,
                     'reward_to_cost': 2.1, 'stop_basis': 'ATR'}}


def bars(n=600, *, start=None, seed=1, drift=0.0, vol=0.5, price=4000.0, tick=0.1, volume=40):
    """Synthetic contiguous 1-minute bars on the tick grid (deterministic)."""
    rng = random.Random(seed)
    start = start or datetime(2026, 11, 12, 9, 0, tzinfo=KST)
    out = []
    for i in range(n):
        d = drift(i) if callable(drift) else drift
        o = price
        c = round((o + d + rng.gauss(0, vol)) / tick) * tick
        h = round((max(o, c) + abs(rng.gauss(0, vol / 2))) / tick) * tick
        low = round((min(o, c) - abs(rng.gauss(0, vol / 2))) / tick) * tick
        v = volume(i) if callable(volume) else max(1, int(volume + rng.gauss(0, volume / 4)))
        s = start + timedelta(minutes=i)
        out.append({'start': s, 'end': s + timedelta(minutes=1), 'open': round(o, 4), 'high': round(max(h, o, c), 4),
                    'low': round(min(low, o, c), 4), 'close': round(c, 4), 'volume': v, 'session': None, 'symbol': 'MGCZ26'})
        price = c
    return out
