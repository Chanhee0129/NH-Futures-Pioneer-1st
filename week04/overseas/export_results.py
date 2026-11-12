"""Copy shareable, identifier-free evidence into week04/results and week04/screenshots.

Order numbers, fill numbers, account identifiers and raw quotes stay in the local
git-ignored run folders. Charts are rendered from the exported aggregates only.
"""
import argparse
import glob
import json
from pathlib import Path

PRIVATE = {'order_id', 'fill_ids', 'cancel_order_id', 'baseline_order_ids', 'baseline_deposit', 'execution_hints', 'checksum'}


def scrub(value):
    if isinstance(value, dict):
        return {k: scrub(v) for k, v in value.items() if k not in PRIVATE}
    if isinstance(value, list):
        return [scrub(v) for v in value]
    return value


def export_backtest(src, dst):
    dst.mkdir(parents=True, exist_ok=True)
    result = json.loads((src/'result.json').read_text(encoding='utf-8'))
    (dst/'result.json').write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding='utf-8')
    for f in src.glob('*_trades.jsonl'):
        (dst/f.name).write_text(f.read_text(encoding='utf-8'), encoding='utf-8')
    rows = ['variant,strategy,cost_filter,trades,win_rate,net_pnl_usd,gross_pnl_usd,fees_usd,max_drawdown_usd,expectancy_usd,avg_hold_s,forced_flatten_trades,forced_flatten_pnl_usd,llm_decisions']
    for name, v in result['variants'].items():
        a = v['all']
        rows.append(','.join(str(x) for x in [name, v['strategy'], v['cost_filter'], a.get('trades', 0), a.get('win_rate', ''), a.get('net_pnl_usd', 0),
                                              a.get('gross_pnl_usd', 0), a.get('fees_usd', 0), a.get('max_drawdown_usd', 0), a.get('expectancy_per_trade_usd', ''),
                                              a.get('avg_hold_seconds', ''), a.get('forced_flatten_trades', 0), a.get('forced_flatten_pnl_usd', 0),
                                              json.dumps(v.get('llm', {}).get('decisions')) if v.get('llm') else '']))
    (dst/'summary.csv').write_text('\n'.join(rows)+'\n', encoding='utf-8')
    return result


def export_runs(root, dst):
    dst.mkdir(parents=True, exist_ok=True)
    index = []
    for folder in sorted(root.glob('smoke-*'))+sorted(root.glob('strategy-*'))+sorted(root.glob('qh_rehearsal_*')):
        item = {'run': folder.name}
        for name in ('summary.json', 'plan.json', 'public_costs.json'):
            p = folder/name
            if p.exists():
                data = scrub(json.loads(p.read_text(encoding='utf-8')))
                if name == 'public_costs.json':
                    data = {k: v for k, v in data.items() if k != 'margins'} | {'margins': {r: data['margins'][r] for r in ('M2K', 'MYM') if r in data.get('margins', {})}}
                (dst/(folder.name+'.'+name)).write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding='utf-8')
                item[name] = True
        for name in ('events', 'candidates', 'candidate_audit', 'llm_decisions', 'reviewed_candidates', 'execution', 'blocked_reasons', 'readiness'):
            p = folder/(name+'.jsonl')
            if p.exists():
                lines = [json.dumps(scrub(json.loads(l)), ensure_ascii=False) for l in p.read_text(encoding='utf-8').splitlines() if l.strip()]
                (dst/(folder.name+'.'+name+'.jsonl')).write_text('\n'.join(lines)+'\n', encoding='utf-8')
                item[name] = len(lines)
        index.append(item)
    (dst/'index.json').write_text(json.dumps(index, indent=2, ensure_ascii=False), encoding='utf-8')
    return index


def export_journals(state_root, dst):
    dst.mkdir(parents=True, exist_ok=True)
    out = []
    for p in sorted(glob.glob(str(state_root/'*'/'execution-*.json'))):
        data = scrub(json.loads(Path(p).read_text(encoding='utf-8')))
        data['orders'] = [{k: v for k, v in o.items() if k not in PRIVATE} for o in data.get('orders', [])]
        name = Path(p).stem+'.journal.json'
        (dst/name).write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding='utf-8'); out.append(name)
    return out


def charts(result, runs_dir, shots):
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    shots.mkdir(parents=True, exist_ok=True)
    fig, ax = plt.subplots(figsize=(10, 5))
    for name, v in result['variants'].items():
        trades = [json.loads(l) for l in (runs_dir/(name+'_trades.jsonl')).read_text(encoding='utf-8').splitlines() if l.strip()]
        taken = [t for t in trades if t.get('taken')]
        cum = [0.0]
        for t in taken:
            cum.append(cum[-1]+t['net_usd'])
        ax.step(range(len(cum)), cum, where='post', label=f"{name} ({len(taken)} trades, {cum[-1]:+.1f} USD)")
        if v.get('llm'):
            would = [t for t in trades if not t.get('taken')]
            c2 = [0.0]
            for t in would:
                c2.append(c2[-1]+t['net_usd'])
            ax.step(range(len(c2)), c2, where='post', linestyle=':', label=f"{name}: vetoed trades if taken ({c2[-1]:+.1f} USD)")
    ax.axhline(0, color='k', lw=.5); ax.set_xlabel('trade #'); ax.set_ylabel('cumulative net PnL (USD, after fees/friction)')
    ax.set_title(f"KST 15:00-18:00 walk-forward, {result['day_count']} days {result['days'][0]}..{result['days'][-1]}, {result['symbols'][0]}/{result['symbols'][1]}")
    ax.legend(fontsize=8); fig.tight_layout(); fig.savefig(shots/'backtest_equity_curves.png', dpi=130); plt.close(fig)
    fig, ax = plt.subplots(figsize=(10, 4))
    days = result['days']; stats = result['day_stats']
    ax.bar(range(len(days)), [stats[d]['entry_band_bars'] for d in days], color='tab:gray', label='bars with 2<=|Z|<3.5')
    ax2 = ax.twinx(); ax2.plot(range(len(days)), [stats[d]['z_max'] for d in days], 'r.-', label='Z max'); ax2.plot(range(len(days)), [stats[d]['z_min'] for d in days], 'b.-', label='Z min')
    ax.set_xticks(range(len(days))); ax.set_xticklabels([d[5:] for d in days], rotation=45, fontsize=8); ax.set_ylabel('entry-band bars'); ax2.set_ylabel('Z extremes')
    ax.set_title('Signal Z per day in the KST 15:00-18:00 window (warm-up from 13:30)'); fig.legend(loc='upper left', fontsize=8); fig.tight_layout()
    fig.savefig(shots/'backtest_daily_z.png', dpi=130); plt.close(fig)


def text_capture(path, title, text, shots):
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    lines = text.splitlines()[:60]
    fig = plt.figure(figsize=(11, .28*len(lines)+1)); fig.text(.01, .98, title, fontsize=10, weight='bold', va='top', family='monospace')
    fig.text(.01, .93, '\n'.join(lines), fontsize=7.5, va='top', family='monospace'); fig.savefig(shots/path, dpi=130); plt.close(fig)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--backtest', required=True); p.add_argument('--runs', default='week04/data/overseas_validation')
    p.add_argument('--state-root', default=None); p.add_argument('--results', default='week04/results'); p.add_argument('--screenshots', default='week04/screenshots')
    a = p.parse_args()
    results, shots = Path(a.results), Path(a.screenshots)
    result = export_backtest(Path(a.backtest), results/'backtest_window_20261112')
    index = export_runs(Path(a.runs), results/'demo_runs_20261112')
    from .demo_run import STATE_ROOT
    journals = export_journals(Path(a.state_root) if a.state_root else STATE_ROOT, results/'demo_runs_20261112')
    charts(result, results/'backtest_window_20261112', shots)
    for item in index:
        f = results/'demo_runs_20261112'/(item['run']+'.summary.json')
        if f.exists() and (item['run'].startswith('smoke') or item['run'].startswith('strategy')):
            text_capture(item['run']+'.summary.png', 'rendered capture of '+item['run']+'/summary.json (NH DEMO)', f.read_text(encoding='utf-8'), shots)
    print(json.dumps({'backtest_variants': list(result['variants']), 'runs': [i['run'] for i in index], 'journals': journals}, indent=2))


if __name__ == '__main__':
    main()
