"""Shared inputs for the quant sizing study: recorded bars, walk-forward OOS signals, the 2026-11-12 replay, NH facts."""
from argparse import Namespace
from pathlib import Path
import json
import os

from ...common import REPO, ROOT, load_config
from ...research import backtest as bt
from ..final.study import rehearsal_items
from ..run import combine, forced_rows, items

HERE = Path(__file__).resolve().parent
SNAPSHOT = HERE.parent / 'final' / 'results' / 'nh_snapshot_20261112.json'


def data_dir(explicit=None):
    """Recorded NH data (git-ignored). --data, then NH_OVERSEAS_DATA, then this checkout's week04/data/overseas_validation."""
    for candidate in (explicit, os.environ.get('NH_OVERSEAS_DATA'), REPO / 'week04' / 'data' / 'overseas_validation'):
        if candidate and Path(candidate).is_dir():
            return Path(candidate)
    raise FileNotFoundError('recorded NH data not found: pass --data or set NH_OVERSEAS_DATA')


def load(data=None):
    """Everything the study needs, built once."""
    base = data_dir(data)
    args = Namespace(discovery=str(base / 'discovery_20261112_mgcmcl' / 'discovery.json'), history=str(base / 'history_20261112_mgcmcl'),
                     evening=str(base / 'history_20261112_mgcmcl_evening'), roots='MGC,MCL')
    config = load_config()
    snap = json.loads(SNAPSHOT.read_text(encoding='utf-8'))
    data_ = bt.load(args, config)
    edge = json.loads((ROOT / 'results' / 'research_20261112' / 'edge.json').read_text(encoding='utf-8'))
    scores = {r: edge['cells'][r + ':H1']['score'] for r in data_}
    roles = {r: config['universe'][r]['role'] for r in data_}
    per_root, picks = {}, {}
    for root, d in data_.items():
        picks[root] = forced_rows(root, d, config, 8)
        fill = bt.Fill(config, root)
        per_root[root] = {pk['day']: items(root, d, fill, pk) for pk in picks[root]}
    reh_items, extended, reh_roots = rehearsal_items(data_, config, args, scores, roles)
    scopes = {'COMBINED_OOS': combine(per_root, scores, roles), 'MGC_OOS': per_root['MGC'], 'MCL_OOS': per_root['MCL'],
              'REHEARSAL_20261112': reh_items, 'REHEARSAL_MGC': reh_roots['MGC']}
    return {'config': config, 'snapshot': snap, 'data': data_, 'args': args, 'base': base, 'scores': scores, 'roles': roles,
            'picks': picks, 'per_root': per_root, 'scopes': scopes, 'extended': extended}
