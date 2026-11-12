"""Read-only NH DEMO snapshot for contract sizing. Sends zero orders.

Reads the NH master (discovery), public margin and fee tariffs, five-level books,
orderable quantity on both sides at the touch, and the USD deposit. Writes only
numeric, masked values (no account number, no token) to the given JSON path.

    python -m week03.competition.research_sizing.final.snapshot --out PATH --work SCRATCH_DIR
"""
from datetime import datetime
from decimal import Decimal
from pathlib import Path
import argparse
import json

from week04.overseas.api import ReadClient
from week04.overseas.catalog import discover
from week04.overseas.demo_risk import public_costs

from ...common import UTC, demo_only, kst, load_config
from ...execution.broker import deposit_view
from ...market.contracts import instruments as resolve

LEVELS = 5
MARGIN_KEYS = ('cmdtcd', 'cmdt_nm', 'ctr_mrgn_amt', 'mtn_mrgn', 'mrgn_rt', 'ctr_unt', 'tick_unt', 'tick_val', 'apl_dt', 'curr_cd')


def levels(raw, tick):
    out = {'bid': [], 'ask': []}
    for side in ('bid', 'ask'):
        for i in range(1, LEVELS + 1):
            price, qty = raw.get(side + '_pric_' + str(i)), raw.get(side + '_qty_' + str(i))
            try:
                p, q = Decimal(str(price).strip()), int(Decimal(str(qty).strip()))
            except Exception:
                continue
            if p > 0 and q > 0:
                out[side].append([str(p.normalize()), q])
    return out


def main(argv=None):
    demo_only()
    ap = argparse.ArgumentParser()
    ap.add_argument('--out', required=True)
    ap.add_argument('--work', required=True)
    args = ap.parse_args(argv)
    config = load_config(None)
    client = ReadClient()
    work = Path(args.work) / ('snapshot-' + datetime.now(UTC).strftime('%Y%m%dT%H%M%S'))
    discovery = discover(client, work / 'discovery', roots=list(config['universe']), months=tuple(config['months']),
                         min_days=config['min_days_to_deadline'])
    insts, blocks = resolve(discovery, config)
    try:
        costs = public_costs(client.clock)
    except Exception as exc:
        costs = {'error': type(exc).__name__, 'margins': {}}
    now = client.clock()
    body = {'at_utc': now.isoformat(), 'at_kst': kst(now).isoformat(), 'environment': 'DEMO', 'orders_sent': 0,
            'usdkrw': discovery['usdkrw'], 'fx_basis': discovery.get('fx_basis'), 'account': discovery['account'],
            'fee_per_side_usd': costs.get('micro_fee_per_side_usd'), 'fee_source': costs.get('fee_source'),
            'margin_source': costs.get('margin_source'), 'blocks': blocks, 'instruments': {}}
    for root, inst in insts.items():
        master = inst['master']
        item = {'symbol': inst['symbol'], 'month': inst['month'], 'exchange': master.get('ExchName'),
                'multiplier': float(inst['multiplier']), 'tick': float(inst['tick']),
                'tick_usd': float(inst['multiplier']) * float(inst['tick']),
                'expiry': inst['expiry'].isoformat(), 'first_notice': inst['first_notice'].isoformat(),
                'delivery': inst['delivery']}
        margin = (costs.get('margins') or {}).get(root) or {}
        item['public_margin'] = {k: margin.get(k) for k in MARGIN_KEYS if k in margin}
        item['public_margin_all_keys'] = sorted(margin)
        try:
            raw = client.read('bid-price', {'exch_cd': master['ExchName'], 'sym': inst['symbol']})
            item['book'] = levels(raw, inst['tick'])
            item['book_time'] = raw.get('qt_rcv_tm')
            item['book_received_kst'] = kst(client.last_received).isoformat()
            bid, ask = item['book']['bid'][0][0], item['book']['ask'][0][0]
            item['spread_ticks'] = round(float((Decimal(ask) - Decimal(bid)) / Decimal(str(inst['tick']))), 3)
            for side, price in (('buy', ask), ('sell', bid)):
                oq = client.read('orderable-quantity', {'sym': inst['symbol'], 'glb_ord_tp_cd': '2',
                                                        'ord_pric': price, 'stop_pric': ''})
                item['orderable_' + side] = {k: oq.get(k) for k in oq if k.endswith('_qty') or k.endswith('_amt') or k == 'cur_cd'}
            item['notional_krw_per_contract'] = round(float(ask) * item['multiplier'] * discovery['usdkrw'])
            item['notional_usd_per_contract'] = round(float(ask) * item['multiplier'], 2)
        except Exception as exc:
            item['book_error'] = str(exc) if isinstance(exc, ValueError) else type(exc).__name__
        body['instruments'][root] = item
    try:
        body['deposit'] = deposit_view(client.read('deposit', {'cur_cd': 'USD', 'cvs_div': '1'}))
    except Exception as exc:
        body['deposit'] = {'error': type(exc).__name__}
    body['rest_calls'] = client.calls
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_text(json.dumps(body, indent=2, ensure_ascii=False, default=str), encoding='utf-8')
    print(json.dumps({'out': args.out, 'instruments': {r: {k: v for k, v in i.items() if k in ('symbol', 'spread_ticks', 'notional_krw_per_contract')}
                                                         for r, i in body['instruments'].items()}}, ensure_ascii=False))


if __name__ == '__main__':
    main()
