"""Read-only contract discovery. A CME root is never an NH order identifier.

Specs: CME Micro E-mini fact card and CME FX Product Guide (2026).
Public specs are cross-checked against NH master AND current product details.
"""
from datetime import datetime, timezone, timedelta
from pathlib import Path
from urllib import request
import gzip
import hashlib
import json

from week03.archive.src.data.nh_master import URL, FIELDS
from week03.archive.src.data.http import NoRedirect
from week03.archive.src.execution.nh_demo import number, quantity
from .api import ReadClient
from .market import session_date

# multiplier, price tick, tick USD, settlement, product group
SPECS = {
    'MES': (5, .25, 1.25, 'CASH', 'FG3'),
    'MNQ': (2, .25, .5, 'CASH', 'FG3'),
    'MYM': (.5, 1, .5, 'CASH', 'FG3'),
    'M2K': (5, .1, .5, 'CASH', 'FG3'),
    'M6E': (12500, .0001, 1.25, 'PHYSICAL', 'FG2'),
    'M6B': (6250, .0001, .625, 'PHYSICAL', 'FG2'),
    'M6A': (10000, .0001, 1, 'PHYSICAL', 'FG2'),
    'MCD': (10000, .0001, 1, 'PHYSICAL', 'FG2'),
    'MSF': (12500, .0001, 1.25, 'PHYSICAL', 'FG2'),
    'MCL': (100, .01, 1, 'CASH', 'FG6'),
    'QM': (500, .025, 12.5, 'CASH', 'FG6'),
    # Full-size NG and SI: NH lists no micro natural gas (MNG) or micro silver (SIL).
    # Settlement None means "record NH's dlv_div, never assert it".
    'NG': (10000, .001, 10, 'PHYSICAL', 'FG6'),
    'QG': (2500, .005, 12.5, 'CASH', 'FG6'),
    'MGC': (10, .1, 1, None, None),
    'SI': (5000, .005, 25, None, None),
    'MHG': (2500, .0005, 1.25, None, None),
}
MICRO_ROOTS = frozenset({'MES', 'MNQ', 'MYM', 'M2K', 'MCL', 'MGC', 'MHG', 'M6E', 'M6B', 'M6A', 'MCD', 'MSF'})
DEFAULT_MONTHS = ('202612', '202701', '202702', '202703')
SPEC_SOURCES = [
    'https://www.cmegroup.com/trading/equity-index/files/cme-micro-e-mini-futures-fact-card.pdf',
    'https://www.cmegroup.com/markets/fx/fx-product-guide',
    'https://www.cmegroup.com/trading/energy/files/micro-wti-crude-oil-futures-fact-card.pdf',
]


def master_contracts(raw, month='202612'):
    rows = {}
    for line in raw.decode('utf-8').splitlines():
        parts = line.split(';')
        if len(parts) != len(FIELDS):
            raise ValueError('master_schema_changed')
        r = dict(zip(FIELDS, parts))
        root = r['comd']
        if root not in SPECS or r['yymm'] != month or r['type'] != 'F':
            continue
        if root in rows:
            raise ValueError('ambiguous_contract')
        mult, tick, value, settlement, group = SPECS[root]
        if number(r['tsiz']) != number(tick) or number(r['tval']) != number(value):
            raise ValueError('master_spec_mismatch')
        rows[root] = {**r, 'multiplier': mult, 'tick': tick, 'tick_value': value,
                      'settlement': settlement, 'group': group}
    return rows


def master_contract_months(raw, months=DEFAULT_MONTHS):
    """{root: {yymm: row}} for every listed month; selection happens against NH expiry."""
    out = {}
    for month in months:
        for root, row in master_contracts(raw, month).items():
            out.setdefault(root, {})[month] = row
    return out


def _master_raw():
    with request.build_opener(NoRedirect()).open(URL, timeout=15) as r:
        packed = r.read(10_000_001)
    if len(packed) > 10_000_000:
        raise ValueError('master_too_large')
    return gzip.decompress(packed)


def fetch_catalog(month='202612'):
    raw = _master_raw()
    return master_contracts(raw, month), hashlib.sha256(raw).hexdigest()


def fetch_catalog_months(months=DEFAULT_MONTHS):
    raw = _master_raw()
    return master_contract_months(raw, months), hashlib.sha256(raw).hexdigest()


def fee_per_side_usd(root, costs):
    """Public NH online tariff by product class; an estimate until fills reconcile."""
    if root in MICRO_ROOTS:
        return costs['micro_fee_per_side_usd']
    return costs['standard_fee_per_side_usd']


def select_month(client, root, rows, day, min_days):
    """First listed month whose NH expiry and first-notice are more than min_days away."""
    rejected = []
    for month, c in rows.items():
        expiry = client.rows('product-expiry', {'nxt_key': '', 'fut_opt_div_cd': 'F',
                                                'rem_dy': '999', 'sym': c['code']})
        match = [x for x in expiry if x.get('occurs1_sym') == c['code']]
        if len(match) != 1:
            rejected.append({'month': month, 'symbol': c['code'], 'reason': 'EXPIRY_NOT_UNIQUE'})
            continue
        days = min((datetime.strptime(match[0][f], '%Y%m%d').date()-day).days
                   for f in ('occurs1_exp_dt', 'occurs1_fst_ntf_dt'))
        if days > min_days:
            return c, expiry, {'selected_month': month, 'days_to_first_deadline': days,
                               'min_days_required': min_days, 'rejected_months': rejected}
        rejected.append({'month': month, 'symbol': c['code'], 'reason': 'EXPIRY_OR_DELIVERY_WINDOW',
                         'days_to_first_deadline': days})
    raise ValueError('no_month_beyond_expiry_window')


def chart(client, contract, start, end, *, daily=False):
    p = {'exch_cd': contract['ExchName'], 'sym': contract['code'],
         'inq_strt_dt': start.strftime('%Y%m%d'), 'inq_ed_dt': end.strftime('%Y%m%d'),
         'req_qty': '300', 'cidx_yn': '0', 'nxt_key': '99999999'}
    if not daily:
        p.update(strt_tm='000000', ed_tm='235959', dcnt='1')
    return client.read('chart-daily' if daily else 'chart-minute', p)


def account_snapshot(client):
    positions = client.rows('open-interest', {'nxt_key': ''})
    args = {'nxt_key': '', 'inq_div': '0', 'trd_div_cd': '0', 'prd_cd': ''}
    orders = client.rows('order-history', args)
    pending = client.rows('order-history', {**args, 'inq_div': '3'})
    deposit = client.read('deposit', {'cur_cd': 'USD', 'cvs_div': '1'})
    day = session_date(client.clock())
    if deposit.get('cur_cd') != 'USD' or deposit.get('biz_dt') != day.strftime('%Y%m%d'):
        raise ValueError('deposit_currency_or_session_unverified')
    # Local caller may need private rows. Never write this object directly to logs.
    return {'positions': positions, 'orders': orders, 'pending': pending, 'deposit': deposit}


def discover(client, destination, *, roots=None, months=('202612',), min_days=7):
    destination = Path(destination)
    destination.mkdir(parents=True, exist_ok=False)
    listed, sha = fetch_catalog_months(months)
    if roots is not None:
        if set(roots)-set(SPECS):
            raise ValueError('unknown_root_requested')
        listed = {r: v for r, v in listed.items() if r in roots}
    client.connect()
    if not client.authentication.get('demo_scope_confirmed'):
        raise ValueError('demo_scope_unverified')
    snap = account_snapshot(client)
    now = client.clock()
    day = session_date(now)
    dep = snap['deposit']
    report = {'run_id': destination.name, 'at': now.isoformat(), 'environment': 'DEMO',
              'authentication': client.authentication, 'master_sha256': sha,
              'spec_sources': SPEC_SOURCES, 'contracts': {},
              'account': {'positions': len(snap['positions']), 'pending': len(snap['pending']),
                          'orders_today': len(snap['orders'])},
              'usdkrw': float(number(dep['ref_exrt'])), 'fx_asof': client.last_received.isoformat(),
              'fx_basis': 'NH_DEMO_deposit.ref_exrt; broker_reference_not_tradable_spot',
              'margin_fields_present': [k for k in dep if 'mrgn' in k], 'orders_sent': 0,
              'months_considered': list(months), 'min_days_to_expiry': min_days}
    cache = {}
    contracts = {}
    for root, rows in listed.items():
        item = {'status': 'UNVERIFIED', 'month_candidates': sorted(rows)}
        report['contracts'][root] = item
        try:
            c, expiry, roll = select_month(client, root, rows, day, min_days)
            contracts[root] = c
            item.update(master=c, expiry=expiry, roll=roll)
            # Query group broadly: NH returns no rows for some exact-root filters.
            group = c['group'] or ''
            if group not in cache:
                params = {'nxt_key': '', 'fut_opt_div_cd': 'F', 'prd_grp_cd': group,
                          'exch_cd': '', 'cur_cd': 'USD', 'prd_cd': '', 'prd_nm': ''}
                cache[group] = (client.rows('product-detail', {**params, 'sett_cd': ''}),
                                client.rows('market-operations', params))
            details, hours = cache[group]
            for label, rows_ in [('detail', details), ('hours', hours)]:
                selected = [r for r in rows_ if r.get('occurs1_prd_cd') == root]
                if len(selected) != 1:
                    raise ValueError(label + '_not_unique')
                item[label] = selected[0]
            d = item['detail']
            if ([number(d[k]) for k in ('occurs1_ctr_unt', 'occurs1_tick_unt', 'occurs1_tick_val')]
                    != [number(v) for v in SPECS[root][:3]] or d['occurs1_cur_cd'] != 'USD'
                    or datetime.strptime(d['occurs1_apl_dt'], '%Y%m%d').date() > day
                    or (c['settlement'] is not None
                        and d['occurs1_dlv_div'] != ('1' if c['settlement'] == 'CASH' else '2'))):
                raise ValueError('live_product_specs_mismatch')
            item['nh_delivery_division'] = d.get('occurs1_dlv_div')
            item['book'] = client.read('bid-price', {'exch_cd': c['ExchName'], 'sym': c['code']})
            item['book_received_at'] = client.last_received.isoformat()
            # Market-only responses can be archived locally; account quantities are allowlisted.
            oq = client.read('orderable-quantity', {'sym': c['code'], 'glb_ord_tp_cd': '2',
                              'ord_pric': str(item['book']['ask_pric_1']), 'stop_pric': ''})
            item['orderable'] = {k: oq[k] for k in ('cur_cd', 'new_buy_ord_psb_qty',
                                                    'new_sel_ord_psb_qty')}
            for daily, label in [(False, 'minute'), (True, 'daily')]:
                body = chart(client, c, day-timedelta(days=120), day, daily=daily)
                (destination / (root+'_'+label+'.json')).write_text(json.dumps(body), encoding='utf-8')
                item[label] = {'rows': quantity(body['nrec']), 'next_key': body.get('nxt_key'),
                               'received_at': client.last_received.isoformat()}
            item['status'] = 'READ_VERIFIED'
        except Exception as exc:
            item['error'] = str(exc) if isinstance(exc, (ValueError, KeyError)) else type(exc).__name__
    for root in (set(roots) if roots is not None else set(SPECS))-set(listed):
        report['contracts'][root] = {'status': 'UNSUPPORTED_MASTER'}
    (destination/'discovery.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
    return report


if __name__ == '__main__':
    import argparse
    p = argparse.ArgumentParser()
    p.add_argument('--out', required=True)
    p.add_argument('--roots', help='Comma-separated CME roots; default every known spec')
    p.add_argument('--months', default='202612', help='Comma-separated yymm candidates in preference order')
    p.add_argument('--min-days', type=int, default=7, help='Reject months whose expiry/first notice is within this many days')
    args = p.parse_args()
    roots = [x.strip() for x in args.roots.split(',') if x.strip()] if args.roots else None
    r = discover(ReadClient(), args.out, roots=roots, months=tuple(args.months.split(',')), min_days=args.min_days)
    print(json.dumps({'run_id': r['run_id'], 'authentication': r['authentication'],
                      'account': r['account'], 'usdkrw': r['usdkrw'],
                      'contracts': {k: {'status': v['status'], 'error': v.get('error'),
                          'symbol': v.get('master', {}).get('code'), 'roll': v.get('roll'),
                          'hours': (v.get('hours') or {}).get('occurs1_trd_tm_inf'),
                          'delivery': v.get('nh_delivery_division'),
                          'book': {k2: v['book'].get(k2) for k2 in ('bid_pric_1','ask_pric_1','bid_qty_1','ask_qty_1','last_pric')} if v.get('book') else None,
                          'orderable': v.get('orderable'),
                          'minute': v.get('minute'), 'daily': v.get('daily')} for k,v in r['contracts'].items()}}, indent=2))
