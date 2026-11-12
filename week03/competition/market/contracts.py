"""Contract identity from the NH product master and live product detail (never a string swap).

week04's `catalog.discover` resolves each CME root to the NH order symbol by reading
the NH master file, the expiry/first-notice table, product detail, trading hours,
the live book and the orderable quantity. This module turns that evidence into the
instrument records used for trading and refuses a root whose dynamically resolved
symbol differs from the one the strategy was researched on.
"""
from datetime import datetime


def instruments(discovery, config):
    """({root: instrument}, {root: [block reasons]}) from a discovery report."""
    out, blocks = {}, {}
    for root, spec in config['universe'].items():
        item = discovery['contracts'].get(root) or {}
        reasons = []
        if item.get('status') != 'READ_VERIFIED':
            blocks[root] = ['NH_DISCOVERY_' + str(item.get('status', 'MISSING')) + (':' + str(item['error']) if item.get('error') else '')]
            continue
        master = item['master']
        symbol = master['code']
        if symbol != spec['expected_symbol']:
            reasons.append('RESOLVED_SYMBOL_%s_DIFFERS_FROM_EXPECTED_%s' % (symbol, spec['expected_symbol']))
        expiry = [x for x in item['expiry'] if x.get('occurs1_sym') == symbol]
        if len(expiry) != 1:
            blocks[root] = reasons + ['EXPIRY_NOT_UNIQUE']
            continue
        dates = {k: datetime.strptime(expiry[0][f], '%Y%m%d').date()
                 for k, f in (('expiry', 'occurs1_exp_dt'), ('first_notice', 'occurs1_fst_ntf_dt'))}
        if float(master['tick']) != spec['min_tick'] or float(master['tick_value']) != spec['tick_usd']:
            reasons.append('TICK_SPEC_MISMATCH')
        hours = item['hours'].get('occurs1_trd_tm_inf')
        if hours != '08:00 ~ 07:00':
            reasons.append('TRADING_HOURS_UNVERIFIED:' + str(hours))
        out[root] = {'root': root, 'symbol': symbol, 'exchange_code': master['ExchName'], 'month': master['yymm'],
                     'tick': float(master['tick']), 'tick_value': float(master['tick_value']),
                     'multiplier': float(master['multiplier']), 'master': master,
                     'expiry': dates['expiry'], 'first_notice': dates['first_notice'],
                     'deadline': min(dates.values()),
                     'delivery': {'1': 'CASH', '2': 'PHYSICAL'}.get(item.get('nh_delivery_division'), 'UNKNOWN'),
                     'hours_kst': hours, 'role': spec['role'], 'venue': spec['exchange'], 'unit': spec['unit']}
        if reasons:
            blocks[root] = reasons
    return out, blocks


def public(instrument):
    return {k: (v.isoformat() if hasattr(v, 'isoformat') else v) for k, v in instrument.items() if k != 'master'}
