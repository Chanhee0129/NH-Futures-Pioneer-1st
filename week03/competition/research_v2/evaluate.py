"""Run the whole offline comparison: live H1 vs models A, B, C, D on identical data, costs and test days.

    python -m week03.competition.research_v2.evaluate --history <dir> --discovery <discovery.json> \
        --capture <capture.jsonl> [--live-root <worktree of the running runner>] [--out <dir>]

Nothing here talks to NH or to the running runner. `--live-root` is used only to record that the
runner was left alone: process id and start time (OS process list), SHA-256 of its config and
strategy files, and directory listings (names, sizes, times). The runner's state.json and
health.json are never opened, because holding them open could block the runner's atomic rewrite.
"""
from datetime import datetime
from pathlib import Path
import argparse
import json
import os
import subprocess

from ..common import KST, ROOT, UTC, load_config, sha, stamp
from . import baseline, data, models, ofi, sim

STATIC_FILES = ('week03/competition/config/default.json', 'week03/competition/strategy/hypotheses.py',
                'week03/competition/execution/runner.py', 'week03/competition/execution/machine.py',
                'week03/competition/execution/broker.py', 'week03/competition/research/backtest.py')


def runner_snapshot(live_root):
    """Read-only evidence about the running DEMO runner. Opens only files the runner never rewrites."""
    live_root = Path(live_root)
    out = {'at': stamp(datetime.now(UTC)), 'live_root': str(live_root)}
    command = ("Get-CimInstance Win32_Process -Filter \"Name='python.exe'\" | Where-Object { $_.CommandLine -like '*week03.competition*demo*' } | "
               "ForEach-Object { '{0}|{1}|{2}' -f $_.ProcessId, $_.ParentProcessId, $_.CreationDate.ToString('o') }")
    try:
        text = subprocess.run(['powershell', '-NoProfile', '-Command', command], capture_output=True, text=True, timeout=60).stdout
        out['processes'] = [dict(zip(('pid', 'parent_pid', 'created'), line.split('|'))) for line in text.splitlines() if line.count('|') == 2]
    except Exception as exc:
        out['processes'] = None
        out['process_query_error'] = type(exc).__name__
    out['static_file_sha256'] = {name: (data.file_sha256(live_root / name) if (live_root / name).is_file() else None) for name in STATIC_FILES}
    runtime = live_root / 'week03' / 'competition' / 'runtime'
    runs = sorted(p for p in runtime.glob('demo-*') if p.is_dir()) if runtime.is_dir() else []
    if runs:
        run = runs[-1]
        out['run_dir'] = run.name
        # directory enumeration only: names, sizes and modification times, no file handles on runner state
        out['run_files'] = {e.name: {'bytes': e.stat().st_size, 'modified': datetime.fromtimestamp(e.stat().st_mtime, UTC).isoformat(timespec='seconds')}
                            for e in os.scandir(run) if e.is_file()}
        try:
            meta = json.loads((run / 'run.json').read_text(encoding='utf-8'))        # written once at start, never rewritten
            out['run_json'] = {k: meta.get(k) for k in ('run_id', 'mode', 'strategy_mode', 'config_hash', 'orders_enabled')}
        except Exception as exc:
            out['run_json'] = {'error': type(exc).__name__}
    logs = sorted(runtime.glob('live_*.log')) if runtime.is_dir() else []
    out['live_logs'] = {p.name: {'bytes': p.stat().st_size, 'modified': datetime.fromtimestamp(p.stat().st_mtime, UTC).isoformat(timespec='seconds')}
                        for p in logs}
    return out


def integrity_verdict(before, after):
    pids = lambda s: sorted((p['pid'], p['created']) for p in (s.get('processes') or []))
    same_pid = bool(pids(before)) and pids(before) == pids(after)
    files_before, files_after = before.get('run_files') or {}, after.get('run_files') or {}
    grew = [n for n in files_after if n in files_before and (files_after[n]['bytes'] > files_before[n]['bytes']
                                                             or files_after[n]['modified'] > files_before[n]['modified'])]
    shrunk = [n for n in files_before if n.endswith('.jsonl') and (n not in files_after or files_after[n]['bytes'] < files_before[n]['bytes'])]
    return {'same_process_and_start_time': same_pid, 'process_before': before.get('processes'), 'process_after': after.get('processes'),
            'static_files_unchanged': before.get('static_file_sha256') == after.get('static_file_sha256'),
            'run_config_hash_unchanged': (before.get('run_json') or {}).get('config_hash') == (after.get('run_json') or {}).get('config_hash'),
            'runner_files_still_being_written': sorted(grew), 'append_only_logs_shrunk': shrunk,
            'same_run_dir': before.get('run_dir') == after.get('run_dir')}


def run(args):
    config = load_config()
    now = datetime.now(UTC)
    out = Path(args.out) if args.out else ROOT / 'research_v2' / 'results' / now.astimezone(KST).strftime('%Y%m%d')
    out.mkdir(parents=True, exist_ok=True)
    before = runner_snapshot(args.live_root) if args.live_root else None
    if before:
        (out / 'runner_integrity_before.json').write_text(json.dumps(before, indent=2), encoding='utf-8')
    bars, config = data.load_bars(args.history, args.discovery, args.roots, config)
    report = {'generated': stamp(now), 'min_train_days': args.min_train_days, 'config_logical_hash': sha(config),
              'inputs': {'history': {r: bars[r]['report']['source_hash'] for r in bars},
                         'capture_sha256': data.file_sha256(args.capture) if args.capture else None},
              'roots': {}}
    for root, d in bars.items():
        inst, rows = d['inst'], d['rows']
        h1_forced, h1_gated, h1_choices, oos_days, forced_list = baseline.h1_walk_forward(root, d, config, args.min_train_days)
        reproduction = baseline.compare_with_stored(root, forced_list)
        h1_signals, h1_default_trades = baseline.h1_default(root, d, config)
        h1_exit = config['strategy']['exit']
        summarize = lambda trades: sim.summarize(trades, oos_days, baseline_by_day=h1_forced)
        section = {'days': len(d['days']), 'oos_days': len(oos_days), 'oos_first': oos_days[0].isoformat(), 'oos_last': oos_days[-1].isoformat(),
                   'round_trip_cost_usd': sim.round_trip_cost(config, root, inst), 'h1_reproduction': reproduction,
                   'strategies': {}, 'classification': {}}
        s = section['strategies']
        s['H0_no_trade'] = {'days': len(oos_days), 'trades': 0, 'net_usd': 0.0, 'mean_net_usd': None, 'max_drawdown_usd': 0.0}
        s['H1_live_walk_forward'] = sim.summarize(h1_forced, oos_days)
        s['H1_default_params'] = summarize({day: h1_default_trades[day] for day in oos_days})
        proxy = models.bvc_proxy(root, d, config, args.min_train_days)
        s['A_bvc_proxy_forced'] = {**summarize(proxy['forced']), 'label': proxy['label']}
        s['A_bvc_proxy_gated'] = {**summarize(proxy['gated']), 'label': proxy['label']}
        ledgers = {'H1_live_walk_forward': h1_forced, 'A_bvc_proxy_forced': proxy['forced']}
        for horizon in models.HORIZONS:
            b = models.logistic_direction(root, d, config, horizon, args.min_train_days)
            s['%s_logit_forced' % b['name']] = summarize(b['forced'])
            s['%s_logit_gated' % b['name']] = {**summarize(b['gated']), 'gate_days_traded': b['gate_days_traded']}
            section['classification'][b['name']] = {**b['classification'], 'purged_training_samples': b['purged_training_samples'],
                                                    'choices_tail': b['choices'][-3:]}
            ledgers['%s_logit_forced' % b['name']] = b['forced']
        regimes = models.regime_models(root, d, config, args.min_train_days, h1_signals, h1_exit)
        for kind, c in regimes.items():
            s['%s_h1_forced' % c['name']] = summarize(c['forced'])
            s['%s_h1_gated' % c['name']] = {**summarize(c['gated']), 'gate_days_traded': c['gate_days_traded']}
            section['classification'][c['name']] = {'momentum_diagnostics': c['momentum_diagnostics'], 'state_estimate': c['state_estimate'],
                                                    'choices_tail': c['choices'][-3:]}
            ledgers['%s_h1_forced' % c['name']] = c['forced']
        meta = models.meta_labeling(root, d, config, args.min_train_days, h1_signals, h1_exit)
        s['D_meta_h1'] = {**summarize(meta['trades']), 'primary_signals_oos': meta['primary_signals_oos'],
                          'accepted_signals_oos': meta['accepted_signals_oos']}
        section['classification']['D_META'] = {**meta['classification'], 'primary_signals_all_days': meta['primary_signals_all_days'],
                                               'choices_tail': meta['choices'][-3:]}
        ledgers['D_meta_h1'] = meta['trades']
        for name, by_day in ledgers.items():
            with (out / ('ledger_%s_%s.jsonl' % (root, name))).open('w', encoding='utf-8', newline='\n') as f:
                for day in oos_days:
                    for t in by_day.get(day, []):
                        f.write(json.dumps(t) + '\n')
        report['roots'][root] = section
    insts = {r: bars[r]['inst'] for r in bars}
    report['A_order_flow'] = ofi.analyze(args.capture, insts) if args.capture else {r: {'ofi_status': 'UNAVAILABLE', 'reason': 'no capture given'} for r in insts}
    report['A_history_status'] = {'ofi_over_research_days': 'UNAVAILABLE', 'quote_imbalance_over_research_days': 'UNAVAILABLE',
                                  'reason': 'the minute history is OHLCV only; no bid/ask prices or sizes were recorded for those days'}
    report['limitations'] = [
        'The test days (MGC 14, MCL 9) were already used to judge H1 and four entry candidates; they are development data, not a pristine holdout.',
        'No untouched holdout exists: NH returned 22/17 window days in total. A real test needs new sessions (2026-11-13 onward).',
        'Many variants were tried on the same days (3 horizons x forced/gated, 2 regime models, meta-labelling, a proxy); the intervals are not corrected for that.',
        'Spread is a fixed assumption (MGC 3 ticks, MCL 2 ticks) because no historical quotes exist; slippage is 1 tick per side.',
        'Meta-labelling trains on a few dozen to ~110 H1 signals; the estimates are noisy by construction.',
        'OFI/QI cannot be validated: one 300-second quote capture exists.']
    if before:
        after = runner_snapshot(args.live_root)
        (out / 'runner_integrity_after.json').write_text(json.dumps(after, indent=2), encoding='utf-8')
        report['runner_integrity'] = integrity_verdict(before, after)
    (out / 'report.json').write_text(json.dumps(report, indent=2, default=str), encoding='utf-8')
    (out / 'comparison.md').write_text(markdown(report), encoding='utf-8', newline='\n')
    return report, out


def markdown(report):
    lines = []
    for root, section in report['roots'].items():
        lines += ['### %s (OOS %d days, %s ~ %s, round-trip cost %.0f USD)' % (root, section['oos_days'], section['oos_first'],
                                                                              section['oos_last'], section['round_trip_cost_usd']), '',
                  '| strategy | trades | win rate | mean net | total net | max DD | 95% total (day bootstrap) | vs H1 total | 95% diff | > H0 | > H1 |',
                  '| --- | ---: | ---: | ---: | ---: | ---: | --- | ---: | --- | --- | --- |']
        for name, m in section['strategies'].items():
            lines.append('| %s | %s | %s | %s | %s | %s | %s | %s | %s | %s | %s |' % (
                name, m.get('trades'), m.get('win_rate'), m.get('mean_net_usd'), m.get('net_usd'), m.get('max_drawdown_usd'),
                m.get('ci95_total_net_day_bootstrap'), m.get('net_minus_H1_usd', ''), m.get('ci95_net_minus_H1_day_bootstrap', ''),
                '= H0' if m.get('equals_H0_no_trades') else m.get('better_than_H0', ''),
                '= H0' if m.get('equals_H0_no_trades') else m.get('better_than_H1', '')))
        lines += ['', '| model | n | accuracy | 95% (day bootstrap) | balanced acc | precision up | Brier | Brier @0.5 | break-even acc | train acc | majority-class acc |',
                  '| --- | ---: | ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |']
        for name, c in section['classification'].items():
            if 'accuracy' in c:
                lines.append('| %s | %s | %s | %s | %s | %s | %s | %s | %s | %s | %s |' % (
                    name, c['n'], c['accuracy'], c.get('accuracy_ci95_day_bootstrap'), c.get('balanced_accuracy'), c.get('precision_up'),
                    c['brier'], c['brier_of_constant_0.5'], c.get('break_even_accuracy_at_costs', ''),
                    c.get('mean_training_accuracy', ''), c.get('accuracy_of_training_majority_class', '')))
        lines.append('')
    return '\n'.join(lines) + '\n'


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('--history', required=True, help='directory with MGC.jsonl / MCL.jsonl (read only)')
    p.add_argument('--discovery', required=True, help='discovery.json (read only)')
    p.add_argument('--capture', help='capture.jsonl with FB/FA quote records (read only)')
    p.add_argument('--live-root', help='worktree of the running runner, for the integrity record only')
    p.add_argument('--out')
    p.add_argument('--roots', default='MGC,MCL')
    p.add_argument('--min-train-days', type=int, default=8)
    report, out = run(p.parse_args(argv))
    print(json.dumps({'out': str(out), 'h1_reproduction': {r: s['h1_reproduction']['status'] for r, s in report['roots'].items()},
                      'runner_integrity': report.get('runner_integrity')}, indent=1, default=str))
    print(markdown(report))


if __name__ == '__main__':
    main()
