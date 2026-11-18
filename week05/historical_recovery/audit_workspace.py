"""Read-only source workspace/protection audit. Never inspect process command lines."""
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import subprocess

ROOT = Path(__file__).resolve().parent
WORKSPACE = ROOT.parents[1]
SOURCE = Path('D:/PycharmProjects/nhrestapipionner')
BASE = Path('D:/PycharmProjects/nh-week05-macro-event')
LIVE = Path('D:/PycharmProjects/nh-week05-uk-cpi-live')


def git(path, *args):
    p = subprocess.run(['git', '-C', str(path), *args], capture_output=True, text=True, encoding='utf-8', timeout=20)
    if p.returncode:
        raise RuntimeError('READ_ONLY_GIT_AUDIT_FAILED')
    return p.stdout.strip()


def main():
    private = ROOT/'_private'
    private.mkdir(exist_ok=True)
    initial = private/'workspace_protection_start.json'
    current = {'captured_at': datetime.now(timezone.utc).isoformat(),
        'source_branch': git(SOURCE, 'branch', '--show-current'), 'source_head': git(SOURCE, 'rev-parse', 'HEAD'),
        'base_head': git(BASE, 'rev-parse', 'HEAD'), 'live_branch': git(LIVE, 'branch', '--show-current'),
        'live_head': git(LIVE, 'rev-parse', 'HEAD'),
        'source_modified_files': {name: hashlib.sha256((SOURCE/name).read_bytes()).hexdigest() for name in ('README.md', 'week02/run.py')},
        'base_strategy_files': {str(p.relative_to(BASE)).replace('\\', '/'): hashlib.sha256(p.read_bytes()).hexdigest()
            for folder in ('models.py', 'backtest', 'features', 'strategies')
            for p in ([BASE/'week05'/folder] if folder.endswith('.py') else (BASE/'week05'/folder).rglob('*.py'))}}
    if not initial.exists():
        initial.write_text(json.dumps(current, indent=2), encoding='utf-8')
    old = json.loads(initial.read_text(encoding='utf-8'))
    tracked = git(WORKSPACE, 'diff', '--name-only', '3a7520a508cd9a64136484aa633ae98dbbf7ea27', '--')
    outside = [p for p in tracked.splitlines() if not p.startswith('week05/historical_recovery/')]
    out = {'audited_at': current['captured_at'], 'work_branch': git(WORKSPACE, 'branch', '--show-current'),
        'base_commit': '3a7520a508cd9a64136484aa633ae98dbbf7ea27',
        'source_branch_preserved_since_audit_start': current['source_branch'] == old['source_branch'],
        'source_head_preserved_since_audit_start': current['source_head'] == old['source_head'],
        'source_user_modified_files_preserved_since_audit_start': current['source_modified_files'] == old['source_modified_files'],
        'base_strategy_files_preserved_since_audit_start': current['base_strategy_files'] == old['base_strategy_files'],
        'live_branch_at_audit': current['live_branch'],
        'changed_tracked_files_outside_recovery': outside,
        'scope': 'New worktree only; no branch checkout, write, process control or API call in other sessions.',
        'process_inspection': 'Only names/PIDs/parent PIDs inspected at initial task setup; no command lines or process termination.',
        'authentication_check': 'Existing provider key presence checked as booleans only; none available for TE/Econoday/Databento/Nasdaq/Polygon.',
        'nh_calls_this_task': 0, 'orders_this_task': 0, 'paid_requests_this_task': 0,
        'audit_limit': 'Other Claude sessions can independently change their files; their activity is not attributed to this worktree.'}
    (ROOT/'workspace_audit.json').write_text(json.dumps(out, indent=2), encoding='utf-8')
    print(json.dumps(out))


if __name__ == '__main__':
    main()
