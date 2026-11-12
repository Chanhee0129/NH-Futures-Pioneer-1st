"""Evidence images for screenshots/: research curves, intraday profile, session chart, text renders.

    python -m week03.competition.research.charts --research week03/competition/results/research_20261112 \
        [--run <runtime run id> ...] [--text name=path.json ...]
"""
from datetime import datetime
from pathlib import Path
import argparse
import json
import textwrap

from ..common import KST, ROOT, RUNTIME, mask, read_jsonl

SCREENSHOTS = ROOT / 'screenshots'


def _plt():
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    return plt


def research_charts(directory):
    plt = _plt()
    directory = Path(directory)
    report = json.loads((directory / 'report.json').read_text(encoding='utf-8'))
    fig, axes = plt.subplots(1, 2, figsize=(13, 4.6))
    for key, cell in report['cells'].items():
        trades = [json.loads(line) for line in (directory / ('oos_trades_' + key.replace(':', '_') + '.jsonl')).read_text().splitlines()]
        equity, total = [0.0], 0.0
        for t in trades:
            total += t['net_usd']
            equity.append(total)
        axes[0].plot(equity, label='%s  %s  n=%d  %.0f USD' % (key, cell['status'], len(trades), total))
    axes[0].axhline(0, color='black', linewidth=.6)
    axes[0].set_title('Out-of-sample walk-forward, net of fees/spread/slippage (1 contract)')
    axes[0].set_xlabel('OOS trade number')
    axes[0].set_ylabel('cumulative net USD')
    axes[0].legend(fontsize=8)
    labels, means, lows, highs = [], [], [], []
    for key, cell in report['cells'].items():
        m = cell['oos_walk_forward_forced']
        if m.get('ci95'):
            labels.append(key)
            means.append(m['mean_net_usd'])
            lows.append(m['mean_net_usd'] - m['ci95'][0])
            highs.append(m['ci95'][1] - m['mean_net_usd'])
    axes[1].errorbar(range(len(labels)), means, yerr=[lows, highs], fmt='o', capsize=5)
    axes[1].axhline(0, color='black', linewidth=.6)
    axes[1].set_xticks(range(len(labels)))
    axes[1].set_xticklabels(labels)
    axes[1].set_title('Mean net USD per OOS trade with 95%% interval (edge: %s)' % report['edge_status'])
    fig.tight_layout()
    fig.savefig(SCREENSHOTS / 'research_oos_walk_forward.png', dpi=130)
    plt.close(fig)

    fig, axes = plt.subplots(1, 2, figsize=(13, 4.2))
    for ax, (root, study) in zip(axes, report['studies'].items()):
        buckets = list(study['profile_15min'])
        ax.bar(buckets, [study['profile_15min'][b]['volume'] for b in buckets], color='#9ecae1', label='mean volume / minute')
        ax.set_ylabel('contracts per minute')
        ax.tick_params(axis='x', rotation=60)
        twin = ax.twinx()
        twin.plot(buckets, [study['profile_15min'][b]['abs_ret_bp'] for b in buckets], color='#d62728', marker='o', label='mean |1-min return| (bp)')
        twin.set_ylabel('basis points')
        ratio = study['london_hour_volatility_ratio_17_18_vs_15_17']
        ax.set_title('%s 15-18 KST profile; vol(17-18)/vol(15-17) = %.2f (t vs 1 = %s)' % (root, ratio['mean'], ratio.get('t_vs_null')))
    fig.tight_layout()
    fig.savefig(SCREENSHOTS / 'research_intraday_profile.png', dpi=130)
    plt.close(fig)

    fig, ax = plt.subplots(figsize=(13, 4.2))
    names = ['extra_slippage_ticks_0', 'extra_slippage_ticks_1', 'extra_slippage_ticks_2', 'extra_slippage_ticks_3',
             'delay_seconds_1', 'delay_seconds_3', 'delay_seconds_10', 'delay_seconds_20', 'min_next_bar_volume_5',
             'min_next_bar_volume_10', 'fee_x2']
    width = .2
    for i, (key, cell) in enumerate(report['cells'].items()):
        ax.bar([x + i * width for x in range(len(names))], [cell['stress'][n]['net_usd'] for n in names], width, label=key)
    ax.set_xticks([x + 1.5 * width for x in range(len(names))])
    ax.set_xticklabels([n.replace('_', '\n') for n in names], fontsize=7)
    ax.axhline(0, color='black', linewidth=.6)
    ax.set_ylabel('OOS net USD')
    ax.set_title('Cost and latency stress on the walk-forward selection')
    ax.legend(fontsize=8)
    fig.tight_layout()
    fig.savefig(SCREENSHOTS / 'research_stress.png', dpi=130)
    plt.close(fig)
    return ['research_oos_walk_forward.png', 'research_intraday_profile.png', 'research_stress.png']


def session_chart(run_id):
    """Closes seen by the live loop, with signals and (masked) fills of one run."""
    plt = _plt()
    directory = RUNTIME / run_id
    signals = read_jsonl(directory / 'signals.jsonl')
    summary = json.loads((directory / 'summary.json').read_text(encoding='utf-8')) if (directory / 'summary.json').is_file() else {}
    roots = sorted({s['root'] for s in signals if 'root' in s})
    if not roots:
        return None
    fig, axes = plt.subplots(len(roots), 1, figsize=(13, 3.6 * len(roots)), squeeze=False)
    for ax, root in zip(axes[:, 0], roots):
        rows = [s for s in signals if s.get('root') == root]
        times = [datetime.fromisoformat(str(s['bar_end'])).astimezone(KST) for s in rows]
        closes = [s.get('close') or s.get('reference_price') for s in rows]
        ax.plot(times, closes, color='#444', linewidth=1, label=root + ' 1-minute close (completed bars)')
        for s, t, c in zip(rows, times, closes):
            if s.get('hypothesis') in ('H1', 'H2'):
                actionable = s.get('decision') in ('LONG', 'SHORT')
                ax.scatter([t], [c], marker='^' if s.get('direction') == 'LONG' else 'v', s=70,
                           color=('#2ca02c' if s.get('direction') == 'LONG' else '#d62728') if actionable else '#bbbbbb',
                           zorder=3)
                ax.annotate(s['hypothesis'] + ('' if actionable else ' wait'), (t, c), fontsize=7, xytext=(3, 6), textcoords='offset points')
        for t in summary.get('trades', []):
            if t.get('root') == root and t.get('entry_price') is not None:
                opened = datetime.fromisoformat(t['opened_at']).astimezone(KST)
                closed = datetime.fromisoformat(t['closed_at']).astimezone(KST)
                ax.plot([opened, closed], [t['entry_price'], t['exit_price']], color='#1f77b4', linewidth=2.5,
                        label='%s %s %s -> %s (%s) net %s USD' % (t['purpose'], t['direction'], t['entry_price'], t['exit_price'],
                                                                 t['exit_reason'], t['net_usd']))
        ax.set_title('%s  run %s  mode %s' % (root, run_id, summary.get('mode')))
        ax.legend(fontsize=7, loc='best')
    fig.tight_layout()
    name = 'session_' + run_id + '.png'
    fig.savefig(SCREENSHOTS / name, dpi=130)
    plt.close(fig)
    return name


def text_image(name, value, title):
    """Render a (masked) JSON document or text as an image, for terminal-style evidence."""
    plt = _plt()
    text = value if isinstance(value, str) else json.dumps(mask(value), indent=2, ensure_ascii=True, default=str)
    lines = []
    for line in text.splitlines():
        lines += textwrap.wrap(line, 150, subsequent_indent='    ') or ['']
    lines = lines[:150]
    fig = plt.figure(figsize=(13, max(2.0, 0.19 * (len(lines) + 3))))
    fig.text(0.01, 0.99, title + '\n' + '\n'.join(lines), family='monospace', fontsize=7.5, va='top')
    fig.savefig(SCREENSHOTS / (name + '.png'), dpi=130)
    plt.close(fig)
    return name + '.png'


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('--research')
    p.add_argument('--run', action='append', default=[])
    p.add_argument('--text', action='append', default=[], help='name=path to a JSON or text file to render')
    args = p.parse_args(argv)
    SCREENSHOTS.mkdir(parents=True, exist_ok=True)
    made = []
    if args.research:
        made += research_charts(args.research)
    for run in args.run:
        made.append(session_chart(run))
        summary = RUNTIME / run / 'summary.json'
        if summary.is_file():
            made.append(text_image('summary_' + run, json.loads(summary.read_text(encoding='utf-8')), 'summary.json of ' + run))
    for item in args.text:
        name, path = item.split('=', 1)
        raw = Path(path).read_text(encoding='utf-8')
        try:
            value = json.loads(raw)
        except ValueError:
            value = raw
        made.append(text_image(name, value, name + '  (' + path + ')'))
    print(json.dumps({'screenshots': [m for m in made if m]}))


if __name__ == '__main__':
    main()
