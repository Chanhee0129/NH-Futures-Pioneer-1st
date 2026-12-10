"""Locate and verify the bundled frozen mapping without optional dependencies."""
import hashlib
import json
from pathlib import Path

BACKTEST = Path(__file__).resolve().parent
MAPPING_FILE = BACKTEST.parent / 'FOLLOWER_FUTURES_MAPPING.csv'


def bundled_mapping():
    specification = json.loads((BACKTEST / 'INPUTS.example.json').read_text(encoding='utf-8'))['mapping']
    path = (BACKTEST / specification['path']).resolve()
    if path != MAPPING_FILE.resolve():
        raise ValueError('Bundled mapping must resolve to week07/FOLLOWER_FUTURES_MAPPING.csv')
    if not path.is_file():
        raise FileNotFoundError('Missing bundled mapping: ' + path.name)
    expected = specification['sha256']
    if hashlib.sha256(path.read_bytes()).hexdigest() != expected:
        raise ValueError('Bundled mapping SHA-256 mismatch')
    return path, expected
