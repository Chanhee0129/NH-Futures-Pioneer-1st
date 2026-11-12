"""외부 접속 없는 주문·체결 모형. 이 결과는 NH 모의계좌 실적이 아니다."""
from copy import deepcopy


class RehearsalBroker:
    environment = 'DEMO'
    simulation = True

    def __init__(self):
        self.snapshot = None
        self._orders = []
        self._positions = {}
        self.orders_sent = 0

    def set_snapshot(self, row):
        self.snapshot = row

    def connect(self):
        return self

    def positions(self):
        return deepcopy(list(self._positions.values()))

    def orders(self):
        return deepcopy(self._orders)

    def orderable(self, symbol, side, price):
        return 100

    def send_order(self, symbol, side, quantity=1):
        row = self.snapshot
        quote = next(q for q in (row.stock, row.index) if q.symbol == symbol)
        price = quote.ask if side == 'BUY' else quote.bid
        if price is None or type(quantity) is not int or quantity <= 0:
            raise ValueError('합성 주문 입력 오류')
        identifier = str(len(self._orders) + 1)
        order = {'id': identifier, 'symbol': symbol, 'side': side, 'quantity': quantity,
                 'filled': quantity, 'remaining': 0, 'cancelled': 0, 'status': '6', 'kind': '1',
                 'date': row.observed_at.strftime('%Y%m%d'), 'original_id': None,
                 'avg_price': price, 'fill_price': price, 'price_source': 'synthetic_verified',
                 'avg_price_verified': True, 'average_verified': True}
        self._orders.append(order)
        old = self._positions.get(symbol)
        if old is None:
            self._positions[symbol] = {'symbol': symbol, 'side': side, 'quantity': quantity,
                                       'closable': quantity, 'avg_price': price}
        elif old['side'] == side:
            total = old['quantity'] + quantity
            old['avg_price'] = (old['avg_price']*old['quantity'] + price*quantity) / total
            old.update(quantity=total, closable=total)
        elif old['quantity'] == quantity:
            del self._positions[symbol]
        elif old['quantity'] > quantity:
            old['quantity'] -= quantity
            old['closable'] = old['quantity']
        else:
            raise ValueError('합성 청산 수량이 보유량보다 큽니다.')
        self.orders_sent += 1
        return {'id': identifier, 'symbol': symbol, 'side': side, 'quantity': quantity}

    def cancel_order(self, order):
        raise ValueError('즉시 체결 합성 시나리오에는 취소할 잔량이 없습니다.')
