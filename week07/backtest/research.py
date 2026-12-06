"""Recompute frozen candidates, cached rankings, votes and prices from local inputs.

Private NH data and model/network clients are deliberately not distributed.
Run outputs containing source prices MUST stay private.
"""
import json
from decimal import Decimal
from pathlib import Path
from .common import *
from . import discover, ranking, price_baseline
from .backtest import relation
from .accounting import value
from .capital import account
from .mapping_input import bundled_mapping


def inputs_from_manifest(path):
    path = Path(path).resolve()
    manifest = read(path)
    required = {'base_daily', 'evaluation_daily', 'metadata', 'quality', 'liquidity', 'bars', 'supplement_manifest'}
    if not required <= set(manifest) or set(manifest) - required - {'mapping'}:
        raise ValueError('Expected input keys: ' + ', '.join(sorted(required)))
    if 'mapping' not in manifest:
        mapping_path, digest = bundled_mapping()
        manifest['mapping'] = {'path': str(mapping_path), 'sha256': digest}
    files = {}
    for key, item in manifest.items():
        p = Path(item['path'])
        if not p.is_absolute():
            p = path.parent / p
        if not p.is_file():
            raise FileNotFoundError(f'Missing local input: {key} ({p.name})')
        if sha(p) != item['sha256']:
            raise ValueError('Input SHA-256 mismatch: ' + key)
        files[key] = p
    return files, {key: item['sha256'] for key, item in manifest.items()}


def verify_frozen():
    bundled_mapping()
    for name, expected in read(FROZEN / 'HASHES.json').items():
        if sha(FROZEN / name) != expected:
            raise ValueError('Frozen submission input changed: ' + name)


def validate_daily(data):
    assert not data.duplicated(['ticker', 'date']).any()
    z = data[data.P1.notna()]
    observed = pd.to_datetime(z.last_timestamp, utc=True)
    cuts = pd.to_datetime(z.cutoff_utc, utc=True)
    expected = pd.DatetimeIndex(z.date).tz_localize('Asia/Seoul').tz_convert('UTC') + pd.Timedelta(hours=8, minutes=30)
    assert (cuts.to_numpy() == expected.to_numpy()).all()
    assert z.P1.between(0, 1).all()
    assert observed.notna().all() and (observed <= cuts).all()
    assert ((cuts - observed) <= pd.Timedelta(hours=24)).all()
    assert z.life_valid.all() and not z.last_repeated.eq(True).any()
    assert not z.ambiguous_last.eq(True).any()


def prepare_bars(path):
    bars = pd.read_parquet(path)
    bars['start_utc'] = pd.to_datetime(bars.start_utc, utc=True)
    bars['business_date'] = pd.to_datetime(bars.business_date)
    assert not bars.duplicated(['symbol', 'start_utc']).any()
    assert set(bars.asset) <= {'ZT', 'MES'}
    # Recompute the parent's OHLC/session validity without consuming its PnL.
    bars['valid'] = (bars.volume > 0) & (bars.low > 0) & (bars.low <= bars[['open', 'close']].min(axis=1)) & (bars.high >= bars[['open', 'close']].max(axis=1))
    local = bars.start_utc.dt.tz_convert('America/Chicago')
    bars['valid'] &= ~((local.dt.weekday == 5) | ((local.dt.weekday == 6) & (local.dt.hour < 17)) | ((local.dt.weekday == 4) & (local.dt.hour >= 16)) | (local.dt.hour == 16))
    return bars.sort_values('start_utc')


def actions(windows, ranks, data, metadata):
    panels = {t: g.set_index('date') for t, g in data.groupby('ticker')}
    rows, relations = [], []
    for date in pd.date_range(START, END):
        day = str(date.date())
        w = windows[(windows.eval_start <= day) & (windows.eval_end >= day)].iloc[0]
        dayrel = []
        for r in ranks[ranks.window.eq(w.window)].to_dict('records'):
            item = dict(date=day, window=w.window, leader=r['leader'], follower=r['follower'],
                        asset=r['asset'], rank=r['rank'], hybrid_rank=r['hybrid_rank'],
                        selected_S=r['selected_S'], selected_H=r['selected_H'],
                        **relation(r, date, panels, 'nonzero', metadata))
            relations.append(item)
            dayrel.append(item)
        for strategy in ['S', 'H-Rank', 'H-Sign', 'H-Full']:
            for asset in ['ZT', 'MES']:
                selected = [r for r in dayrel if r['asset'] == asset and r['selected_S' if strategy in ['S', 'H-Sign'] else 'selected_H']]
                column = 'stat_vote' if strategy in ['S', 'H-Rank'] else 'llm_vote'
                unknown = sum(pd.isna(r[column]) for r in selected)
                net = sum(r[column] for r in selected if pd.notna(r[column]))
                action = ('INACTIVE_K_LT10' if not w.active else 'INPUT_UNAVAILABLE' if unknown else
                          'BUY' if net > 0 else 'SELL' if net < 0 else 'WAIT')
                rows.append(dict(date=day, asset=asset, window=w.window, strategy=strategy,
                                 action=action, strict_action=action if strategy == 'S' or not w.active else 'LLM_UNVERIFIED',
                                 selected_relations=len(selected), unavailable_relations=unknown, net_votes=net))
    return pd.DataFrame(rows), pd.DataFrame(relations)


def price_orders(intents, cover):
    result = []
    cv = cover.set_index(['date', 'asset'])
    for intent in intents.to_dict('records'):
        r = dict(intent)
        r.update(cv.loc[(r['date'], r['asset'])].to_dict())
        side = {'BUY': 1, 'SELL': -1, 'WAIT': 0}.get(r['action'])
        ok = bool(r['price_pair_valid'] and side is not None)
        r.update(evaluable=ok, side=side, quantity=int(bool(side)) if side is not None else None)
        r.update({k: np.nan for k in ['A_USD', 'B_USD', 'C_USD', 'commission_USD', 'slippage_USD', 'C_entry', 'C_exit']})
        if ok:
            assert pd.Timestamp(r['entry_time']) >= cutoff(r['date']) + pd.Timedelta(minutes=5)
            assert pd.Timestamp(r['exit_time']) > pd.Timestamp(r['entry_time'])
            r.update(value(side, r['entry_open'], r['exit_open'], r['asset']))
        r['execution_state'] = ('CLOSED_NO_ENTRY' if not r['target_session'] else 'INACTIVE' if r['action'] == 'INACTIVE_K_LT10' else
                                'DECISION_UNAVAILABLE' if side is None else r['reason'] if not ok else 'WAIT' if not side else 'BAR_HYPOTHETICAL_TRADE')
        result.append(r)
    return pd.DataFrame(result)


def public_ledger(data):
    rows = []
    for r in data.to_dict('records'):
        def kst(value):
            # Public CSV labels are minute-resolution KST without an offset.
            # Only resolved trades have execution timestamps in the public CSV.
            return pd.Timestamp(value).tz_convert('Asia/Seoul').strftime('%Y-%m-%d %H:%M') if r['evaluable'] and r['action'] in ['BUY', 'SELL'] and pd.notna(value) else ''
        ticks = ((Decimal(str(r['exit_open'])) - Decimal(str(r['entry_open']))) / Decimal(str(SPECS[r['asset']]['tick']))) if r['evaluable'] and r['action'] in ['BUY', 'SELL'] else None
        if ticks is not None:
            assert ticks == ticks.to_integral_value()
        rows.append(dict(signal_date_kst=r['date'], asset=r['asset'], contract=r['contract'], strategy=NAMES[r['strategy']],
                         action=r['action'], strict_action=r['strict_action'], session_open=r['target_session'], evaluable=r['evaluable'],
                         entry_kst=kst(r['entry_time']), exit_kst=kst(r['exit_time']), move_ticks=int(ticks) if ticks is not None else None,
                         gross_usd=r['A_USD'], after_fee_usd=r['B_USD'], net_usd=r['C_USD']))
    return pd.DataFrame(rows)


def compare_public(actual, reference):
    keys = ['signal_date_kst', 'asset', 'strategy']
    assert len(actual) == len(reference) == 900
    a, b = (x.set_index(keys).sort_index() for x in [actual, reference])
    assert a.index.equals(b.index)
    for col in ['contract', 'action', 'strict_action', 'session_open', 'evaluable']:
        assert a[col].equals(b[col]), f'Public row mismatch: {col}'
    for col in ['entry_kst', 'exit_kst']:
        left = pd.to_datetime(a[col].replace('', None)).dt.tz_localize('Asia/Seoul')
        right = pd.to_datetime(b[col]).dt.tz_localize('Asia/Seoul')
        assert (left.eq(right) | (left.isna() & right.isna())).all(), col
    for col in ['move_ticks', 'gross_usd', 'after_fee_usd', 'net_usd']:
        assert np.allclose(a[col], b[col], rtol=0, atol=1e-8, equal_nan=True), col


def capital_audit(data, bars, common):
    summaries, states = [], []
    # Reuse the original conservative posthoc account audit on unchanged orders.
    for strategy in NAMES:
        selected = data[data.date.isin(common) & data.strategy.eq(strategy) & data.action.isin(['BUY', 'SELL'])]
        records = []
        for r in selected.to_dict('records'):
            e, x = pd.Timestamp(r['entry_time']), pd.Timestamp(r['exit_time'])
            b = bars[bars.symbol.eq(r['contract']) & bars.valid & bars.start_utc.ge(e) & bars.start_utc.lt(x)]
            assert len(b)
            worst = min(b.low.min(), r['exit_open']) if r['side'] == 1 else max(b.high.max(), r['exit_open'])
            sp = SPECS[r['asset']]
            contribution = min(0., r['side'] * (worst - r['C_entry']) * sp['multiplier']) - r['commission_USD'] - sp['tick_value']
            expected = sum(is_open(t, r['asset']) for t in pd.date_range(e, x - pd.Timedelta(minutes=5), freq='5min'))
            r.update(trade_id=f"{strategy}:{r['date']}:{r['asset']}", conservative_open_contribution_USD=contribution,
                     entry_notional_USD=r['entry_open'] * sp['multiplier'], unverified_open_slots=max(0, expected - len(b)))
            records.append(r)
        summary, state = account(pd.DataFrame(records), 'common15', strategy)
        summaries.append(summary)
        states.extend(state)
    return pd.DataFrame(summaries), pd.DataFrame(states)


def run(manifest, output):
    verify_frozen()
    files, hashes = inputs_from_manifest(manifest)
    output = Path(output).resolve()
    if output.exists() and any(output.iterdir()):
        raise ValueError('Choose a new empty output directory; existing research outputs are preserved')
    # Keep raw-derived output away from public results or frozen inputs.
    public_root = Path(__file__).resolve().parents[1]
    if output == public_root or output.is_relative_to(public_root / 'results') or output.is_relative_to(public_root / 'backtest'):
        raise ValueError('Research output may contain private prices; choose .local/ or an external directory')
    output.mkdir(parents=True, exist_ok=True)
    base = pd.read_parquet(files['base_daily'])
    base = base[base.date.ge('2026-06-06')]
    data = pd.read_parquet(files['evaluation_daily'])
    for d in [base, data]:
        validate_daily(d)
    metadata = {m['ticker']: m for m in read(files['metadata'])}
    complete = pd.read_csv(files['liquidity']).groupby('ticker').history_complete.all().to_dict()
    for item in read(files['supplement_manifest']):
        if item.get('complete'):
            complete[item['ticker']] = True
    quality = pd.read_csv(files['quality'])
    mapping = pd.read_csv(files['mapping'])
    expected = pd.read_csv(FROZEN / 'CANDIDATE_RANKS.csv')
    windows = pd.read_csv(FROZEN / 'WINDOW_AUDIT.csv')
    bounds = windows[['window', 'train_start', 'train_end', 'eval_start', 'eval_end']]
    candidates, computed_windows, tests, adf = discover.run(base, data, metadata, complete, quality, mapping, bounds, expected)
    cols = ['window', 'leader', 'follower', 'lag', 'rank', 'co_movement', 'asset', 'mapping_sign']
    pd.testing.assert_frame_equal(candidates[cols].reset_index(drop=True), expected[cols].reset_index(drop=True), check_dtype=False)
    assert np.allclose(candidates.p_value, expected.p_value, rtol=1e-7, atol=1e-9)
    for c in ['L0', 'ADF', 'successful_F', 'K', 'M', 'active']:
        assert computed_windows[c].equals(windows[c]), c
    ranks = ranking.run(candidates, computed_windows)
    reference_ranks = pd.read_csv(FROZEN / 'STRATEGY_RANKS.csv')
    for c in ['rank', 'score', 'llm_sign', 'selected_S', 'selected_H', 'hybrid_rank']:
        pd.testing.assert_series_equal(ranks[c], reference_ranks[c], check_dtype=False)
    bars = prepare_bars(files['bars'])
    cover = coverage(bars)
    event_actions, relations = actions(computed_windows, ranks, data, metadata)
    price_actions = price_baseline.run(bars)  # no Kalshi data passed
    ledger = price_orders(pd.concat([price_actions, event_actions], ignore_index=True), cover)
    public = public_ledger(ledger)
    compare_public(public, pd.read_csv(public_root / 'results/signal_ledger.csv'))
    common = [d for d, g in ledger.groupby('date') if len(g) == 10 and g.evaluable.all()]
    assert len(common) == 15
    cap, states = capital_audit(ledger, bars, common)
    artifacts = {'CANDIDATE_RANKS': candidates, 'WINDOW_AUDIT': computed_windows, 'GRANGER_RESULTS': tests,
                 'ADF_RESULTS': adf, 'STRATEGY_RANKS': ranks, 'RELATION_SIGNALS': relations, 'DATA_COVERAGE': cover,
                 'PRIVATE_ORDER_LEDGER': ledger, 'signal_ledger': public, 'CAPITAL_SUMMARY': cap, 'ACCOUNT_STATES': states}
    for name, frame in artifacts.items():
        frame.to_csv(output / (name + '.csv'), index=False)
    result = dict(status='PASS', signal_days=90, rows=len(ledger), open_days=int(cover.groupby('date').target_session.all().sum()),
                  common_days=len(common), candidates=len(candidates), evaluated_llm_inputs=15, llm_calls=0, nh_calls=0,
                  frozen_model_and_candidates_match=True, public_rows_match=900,
                  source_prices_distributed=False, frozen_checkpoint_sha256=hashes,
                  mapping_bundled=files['mapping'].resolve() == bundled_mapping()[0],
                  mapping_path='week07/FOLLOWER_FUTURES_MAPPING.csv' if files['mapping'].resolve() == bundled_mapping()[0] else 'explicit manifest override',
                  posthoc_llm=True, per_strategy_initial_USD=100000, integer_quantity=1, margin_assumption_USD=25000,
                  historical_NH_margin_verified=False, costs='per-side commissions + one adverse tick each leg',
                  common_net_USD=ledger[ledger.date.isin(common)].groupby('strategy').C_USD.sum().to_dict())
    (output / 'VALIDATION.json').write_text(json.dumps(result, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return result
