"""Stage a read-only CPI export (written by the CPI ops session) for the terminal.

    python week05/terminal/scripts/stage_export.py --export <export_dir | latest_export.json> --out <stage_dir>

Never reads the live collector folder. Steps:
  1. resolve the export (latest_export.json must say CREATED_AND_HASHED)
  2. verify every file listed in EXPORT_MANIFEST.json against its sha256 (a single mismatch aborts)
  3. copy export/live -> <stage>/live_cpi, joining runtime/market_ticks_*.jsonl into runtime/market_ticks.jsonl
     and renaming runtime/engine_backup.sqlite -> runtime/engine.sqlite (the names the terminal adapter reads)
  4. write <stage>/stage_manifest.json (source label, manifest sha256, verification result)
"""
from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path


def sha(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def resolve(arg: str) -> tuple[Path, dict]:
    p = Path(arg)
    if p.is_file() and p.name == 'latest_export.json':
        info = json.loads(p.read_text(encoding='utf-8'))  # short read; the file is replaced atomically by its writer
        if info.get('status') != 'CREATED_AND_HASHED':
            sys.exit(f'export not ready: {info.get("status")}')
        path = Path(info['path'])
        if not path.is_absolute():
            path = p.parent / path
        return path, info
    return p, {'label': p.name, 'status': 'GIVEN_DIRECTLY'}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--export', required=True)
    ap.add_argument('--out', required=True)
    args = ap.parse_args()
    export, info = resolve(args.export)
    manifest_path = export / 'EXPORT_MANIFEST.json'
    manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
    files = manifest.get('files') or {}
    bad = []
    for rel, meta in files.items():
        f = export / rel
        if not f.exists():
            bad.append(f'missing:{rel}')
        elif sha(f) != meta.get('sha256'):
            bad.append(f'sha256:{rel}')
    if bad:
        sys.exit('export verification failed: ' + ', '.join(bad[:10]))

    out = Path(args.out)
    stage = out / 'live_cpi'
    if stage.exists():
        shutil.rmtree(stage)
    shutil.copytree(export / 'live', stage)
    rt = stage / 'runtime'
    slices = sorted(rt.glob('market_ticks_*.jsonl'))
    with open(rt / 'market_ticks.jsonl', 'wb') as w:
        for s in slices:
            data = s.read_bytes()
            w.write(data if data.endswith(b'\n') or not data else data + b'\n')
            s.unlink()
    if (rt / 'engine_backup.sqlite').exists():
        (rt / 'engine_backup.sqlite').replace(rt / 'engine.sqlite')
    stage_manifest = {
        'staged_at_utc': datetime.now(timezone.utc).isoformat(),
        'export_path': str(export),
        'export_label': info.get('label') or export.name,
        'export_status': info.get('status'),
        'export_manifest_sha256': sha(manifest_path),
        'export_manifest_sha256_announced': info.get('manifest_sha256'),
        'exported_at_utc': manifest.get('exported_at_utc'),
        'market_ticks_slices': [s.name for s in slices],
        'market_ticks_slice_received_at_utc': info.get('market_ticks_slice_received_at_utc'),
        'files_verified': len(files),
        'verification': 'ALL_SHA256_MATCH',
        'live_collector_folder_read': False,
    }
    (out / 'stage_manifest.json').write_text(json.dumps(stage_manifest, indent=2), encoding='utf-8')
    print(json.dumps(stage_manifest))


if __name__ == '__main__':
    main()
