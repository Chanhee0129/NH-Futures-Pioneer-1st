"""Bounded pair sizing and diagnostics, not a profitability certificate.

Daily returns establish a provisional exposure hedge for the isolated API smoke
test. They do not establish a 30-minute reversion strategy. Strategy eligibility
also needs independent intraday episodes and cost-adjusted out-of-sample results.
"""
from datetime import datetime, timedelta
from itertools import combinations
import json
from math import isfinite
from pathlib import Path
from statistics import mean, stdev, variance, covariance, correlation

from .catalog import SPECS, MICRO_ROOTS
from .market import KST, session_date


def integer_allocations(notional_a, notional_b, beta, usdkrw, fx_at, now,
                        *, max_qty=30, headroom=.02):
    if (fx_at.tzinfo is None or now.tzinfo is None or
            not 0 <= (now-fx_at).total_seconds() <= 120):
        raise ValueError('FX_STALE')
    if not all(isfinite(x) and x > 0 for x in (notional_a, notional_b, beta, usdkrw)):
        raise ValueError('INVALID_EXPOSURE_INPUT')
    if not 100 <= usdkrw <= 10000 or not 1 <= max_qty <= 30 or headroom < .02:
        raise ValueError('INVALID_RISK_LIMIT')
    out = []
    for qa in range(1, max_qty+1):
        for qb in range(1, max_qty+1):
            effective = qb*notional_b/(qa*notional_a)
            error = abs(effective-beta)/beta
            gross = (qa*notional_a+qb*notional_b)*usdkrw
            if error <= .05 and gross*(1+headroom) <= 100_000_000:
                out.append({'qty_a': qa, 'qty_b': qb, 'effective_beta': effective,
                            'hedge_error': error, 'gross_notional_krw': gross})
    return sorted(out, key=lambda x: (x['qty_a']+x['qty_b'], x['gross_notional_krw']))


def fit(xs, ys):
    if len(xs) < 20 or variance(xs) <= 1e-16 or variance(ys) <= 1e-16:
        raise ValueError('DATA_INSUFFICIENT')
    beta = covariance(xs, ys)/variance(xs)
    return beta, correlation(xs, ys)**2


def daily_diagnostics(a, b, today):
    def rows(body):
        if int(body['nrec']) != len(body['Occurs1']):
            raise ValueError('INCOMPLETE_HISTORY')
        out = {}
        for r in body['Occurs1']:
            day = datetime.strptime(r['occurs1_ref_dt'], '%Y%m%d').date()
            if day >= today:  # Today's daily bar is never a completed observation.
                continue
            if day in out:
                raise ValueError('DUPLICATE_HISTORY')
            if float(r['occurs1_cum_trd_qty']) > 0:
                price = float(r['occurs1_close_pric'])
                if not isfinite(price) or price <= 0:
                    raise ValueError('INVALID_HISTORY')
                out[day] = price
        return out
    aa, bb = rows(a), rows(b)
    days = sorted(aa.keys() & bb.keys())
    # Only identical adjacent observations; do not bridge one leg's missing day.
    all_days = sorted(aa.keys() | bb.keys())
    pairs = [(before, after) for before, after in zip(all_days, all_days[1:])
             if before in days and after in days and (after-before).days <= 4]
    xs = [bb[y]/bb[x]-1 for x,y in pairs]
    ys = [aa[y]/aa[x]-1 for x,y in pairs]
    if len(xs) < 80:
        return {'status': 'DATA_INSUFFICIENT', 'samples': len(xs)}
    beta, r2 = fit(xs, ys)
    rolling = [fit(xs[i:i+20], ys[i:i+20])[0] for i in range(0, len(xs)-19, 10)]
    drift = max(abs(v-beta) for v in rolling)/abs(beta) if beta else float('inf')
    train_beta, _ = fit(xs[:60], ys[:60])
    out_residual = [y-train_beta*x for x,y in zip(xs[60:], ys[60:])]
    # This stationarity test is a diagnostic on a fixed training hedge, not a guarantee.
    from statsmodels.tsa.stattools import coint, adfuller
    import numpy as np
    levels_a = np.log([aa[d] for d in days])
    levels_b = np.log([bb[d] for d in days])
    coint_p = float(coint(levels_a, levels_b, trend='c', autolag='aic')[1])
    residual = levels_a-beta*levels_b
    adf_p = float(adfuller(residual, autolag='AIC')[1])
    return {'status': 'STABLE_EXPOSURE' if beta > 0 and drift <= .5 and r2 >= .3 else 'UNSTABLE_BETA',
            'samples': len(xs), 'first': days[0].isoformat(), 'last': days[-1].isoformat(),
            'beta': beta, 'r_squared': r2, 'rolling_20d_betas': rolling,
            'max_relative_beta_drift': drift, 'cointegration_p': coint_p, 'residual_adf_p': adf_p,
            'daily_residual_volatility': stdev(y-beta*x for x,y in zip(xs,ys)),
            'oos_daily_samples': len(out_residual), 'oos_daily_residual_std': stdev(out_residual),
            'oos_intraday_net_pnl': 'UNKNOWN', 'independent_intraday_episodes': 0,
            'strategy_status': 'DATA_INSUFFICIENT', 'strategy_reason': 'INTRADAY_OOS_NOT_VERIFIED'}


def analyze_discovery(directory):
    directory = Path(directory)
    report = json.loads((directory/'discovery.json').read_text())
    at = datetime.fromisoformat(report['at'])
    # Offline sizing is explicitly as-of the capture, never reused as a live order approval.
    fx_at = datetime.fromisoformat(report['fx_asof'])
    decision_time = max(at, fx_at)
    roots = report['contracts']
    requested = [('MYM','M2K'), ('MES','MYM'), ('M6E','M6B'), ('MNQ','MES'), ('MCL','QM'),
                 ('MCL','NG'), ('MCL','QG'), ('MGC','SI'), ('MGC','MHG'), ('MES','MNQ')]
    fx = [r for r in roots if r in SPECS and SPECS[r][4] == 'FG2']
    base = list(dict.fromkeys(requested+list(combinations(fx,2))))
    # Return OLS is directional. Enumerate both primary/hedge assignments before
    # ranking by contract count/notional, never by observed profit or signal Z.
    pairs = base+[(b,a) for a,b in base if (b,a) not in base]
    output = []
    for a,b in pairs:
        r = {'pair': [a,b], 'scope': 'READ_ONLY_SCREEN', 'smoke_status': 'BLOCKED',
             'strategy_status': 'DATA_INSUFFICIENT', 'blockers': []}
        output.append(r)
        if any(roots.get(k,{}).get('status') != 'READ_VERIFIED' for k in (a,b)):
            r['blockers'].append('PRODUCT_UNVERIFIED');continue
        d = daily_diagnostics(json.loads((directory/(a+'_daily.json')).read_text()),
                              json.loads((directory/(b+'_daily.json')).read_text()),session_date(at))
        r['quant'] = d
        if 'beta' not in d:
            r['blockers'].append('DATA_INSUFFICIENT');continue
        na, nb = [float(roots[k]['book']['last_pric'])*SPECS[k][0] for k in (a,b)]
        if not d['beta'] > 0:
            # A non-positive hedge ratio is not a spread pair; record it, never size it.
            r['blockers'].append('NONPOSITIVE_BETA');continue
        allocations = integer_allocations(na, nb, d['beta'], report['usdkrw'], fx_at, decision_time)
        r['minimum_1_each_gross_krw'] = (na+nb)*report['usdkrw']
        r['allocations'] = allocations
        if not allocations:r['blockers'].append('NO_INTEGER_HEDGE_UNDER_CAP')
        if d['status'] != 'STABLE_EXPOSURE':r['blockers'].append(d['status'])
        if allocations:
            best = allocations[0]
            q = [best['qty_a'], best['qty_b']]
            r['round_trip_public_tariff_usd'] = sum(2*n*(2 if k in MICRO_ROOTS else 8) for k,n in zip((a,b),q))
            r['spread_crossing_usd'] = sum(n*SPECS[k][0]*(float(roots[k]['book']['ask_pric_1'])-
                float(roots[k]['book']['bid_pric_1'])) for k,n in zip((a,b),q))
            # Not a probability estimate: report an explicit 1% unhedged price shock.
            r['single_leg_1pct_stress_usd'] = max(na*q[0], nb*q[1])*.01
            if any(min(float(roots[k]['book'][s+'_qty_1']) for s in ('bid','ask')) < n for k,n in zip((a,b),q)):
                r['blockers'].append('TOP_OF_BOOK_QUANTITY')
        if not r['blockers']:r['smoke_status']='ELIGIBLE_FOR_FRESH_PRECHECK'
    result = {'run_id': report['run_id'], 'asof': decision_time.isoformat(), 'pairs': output,
              'orders_sent': 0, 'all_strategy_status': 'DATA_INSUFFICIENT'}
    (directory/'pair_selection.json').write_text(json.dumps(result, indent=2, allow_nan=False),encoding='utf-8')
    return result


if __name__ == '__main__':
    import argparse
    p=argparse.ArgumentParser();p.add_argument('directory');a=p.parse_args()
    r=analyze_discovery(a.directory)
    for x in r['pairs']:
        print(json.dumps({'pair':x['pair'],'beta':x.get('quant',{}).get('beta'),
              'drift':x.get('quant',{}).get('max_relative_beta_drift'),
              'status':x['smoke_status'],'blockers':x['blockers'],'allocation':x.get('allocations',[])[:1]}))
