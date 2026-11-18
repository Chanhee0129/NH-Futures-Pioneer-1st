"""Export staging: only verified exports are used, and the staged copy matches what the adapter reads."""
import hashlib
import json
import subprocess
import sys
from pathlib import Path

import pytest

from week05.terminal.backend.config import TERMINAL_DIR

SCRIPT = TERMINAL_DIR / 'scripts' / 'stage_export.py'


def make_export(root: Path) -> Path:
    exp = root / 'export_20261118T080300Z'
    live = exp / 'live'
    (live / 'runtime').mkdir(parents=True)
    (live / 'results' / 'model_calls').mkdir(parents=True)
    files = {
        'live/event_manifest.json': b'{"event_id": "E"}',
        'live/decision_log.jsonl': b'{"call_id": "a"}\n',
        'live/runtime/market_ticks_0600_0700Z.jsonl': b'{"n": 1}\n',
        'live/runtime/market_ticks_0700_0805Z.jsonl': b'{"n": 2}\n',
        'live/runtime/engine_backup.sqlite': b'SQLite format 3\x00',
    }
    for rel, data in files.items():
        (exp / rel).write_bytes(data)
    manifest = {'exported_at_utc': '2026-11-18T08:03:00Z',
                'files': {rel: {'sha256': hashlib.sha256(d).hexdigest(), 'bytes': len(d)} for rel, d in files.items()}}
    (exp / 'EXPORT_MANIFEST.json').write_text(json.dumps(manifest), encoding='utf-8')
    (root / 'latest_export.json').write_text(json.dumps({
        'status': 'CREATED_AND_HASHED', 'label': exp.name, 'path': str(exp),
        'market_ticks_slice_received_at_utc': ['2026-11-18T06:00:00Z', '2026-11-18T08:05:00Z']}), encoding='utf-8')
    return exp


def run(*args):
    return subprocess.run([sys.executable, str(SCRIPT), *map(str, args)], capture_output=True, text=True)


def test_verified_export_is_staged_with_adapter_file_names(tmp_path):
    make_export(tmp_path)
    out = tmp_path / 'stage'
    r = run('--export', tmp_path / 'latest_export.json', '--out', out)
    assert r.returncode == 0, r.stderr
    rt = out / 'live_cpi' / 'runtime'
    assert (rt / 'market_ticks.jsonl').read_bytes() == b'{"n": 1}\n{"n": 2}\n'   # slices joined in time order
    assert not list(rt.glob('market_ticks_*.jsonl'))
    assert (rt / 'engine.sqlite').exists() and not (rt / 'engine_backup.sqlite').exists()
    sm = json.loads((out / 'stage_manifest.json').read_text(encoding='utf-8'))
    assert sm['verification'] == 'ALL_SHA256_MATCH' and sm['files_verified'] == 5
    assert sm['export_label'] == 'export_20261118T080300Z' and sm['live_collector_folder_read'] is False


def test_tampered_export_is_refused(tmp_path):
    exp = make_export(tmp_path)
    (exp / 'live' / 'decision_log.jsonl').write_bytes(b'{"call_id": "forged"}\n')
    r = run('--export', exp, '--out', tmp_path / 'stage')
    assert r.returncode != 0 and 'sha256:live/decision_log.jsonl' in (r.stderr + r.stdout)
    assert not (tmp_path / 'stage' / 'live_cpi').exists()


def test_unfinished_export_is_refused(tmp_path):
    make_export(tmp_path)
    p = tmp_path / 'latest_export.json'
    info = json.loads(p.read_text(encoding='utf-8'))
    info['status'] = 'WRITING'
    p.write_text(json.dumps(info), encoding='utf-8')
    r = run('--export', p, '--out', tmp_path / 'stage')
    assert r.returncode != 0 and 'not ready' in (r.stderr + r.stdout)
