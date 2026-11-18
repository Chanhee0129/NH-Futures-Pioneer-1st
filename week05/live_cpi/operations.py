"""Descriptive quote reactions and a reproducible, frozen source bundle."""
from dataclasses import asdict
from datetime import timedelta
import hashlib
import json
import math
from pathlib import Path
from week05.models import instant
from week05.live_cpi.sources import RELEASE, now, append, write_json


class PriceObservations:
    def __init__(self,root):
        self.root=Path(root);self.path=self.root/'runtime'/'quote_reaction_state.json'
        self.state=json.loads(self.path.read_text(encoding='utf-8')) if self.path.exists() else {'baseline':{},'horizons':{}}
    def update(self,book,at):
        at=instant(at);changed=False
        if at<RELEASE:
            for symbol,q in book.quotes.items():
                if q.valid(at):self.state['baseline'][symbol]=json.loads(json.dumps(asdict(q),default=str));changed=True
        else:
            for minutes in (0,3,5,15,30):
                target=RELEASE+timedelta(minutes=minutes)
                if at<target or str(minutes) in self.state['horizons']:continue
                rows={}
                for symbol in ('M6BZ26','6BZ26'):
                    baseline=self.state['baseline'].get(symbol);q=book.quotes.get(symbol)
                    baseline_valid=bool(baseline and 0<=(RELEASE-instant(baseline['received_at'])).total_seconds()<=3 and
                                        0<=(RELEASE-instant(baseline['observed_at'])).total_seconds()<=3)
                    valid=baseline_valid and q is not None and q.valid(at) and (at-target).total_seconds()<=3
                    rows[symbol]={'status':'OBSERVED_QUOTES' if valid else 'MISSING_OR_STALE_QUOTE',
                        'target_at':target.isoformat(),'observed_at':at.isoformat(),'baseline':baseline,
                        'quote':asdict(q) if q else None,
                        'log_mid_return':math.log(((q.bid+q.ask)/2)/((baseline['bid']+baseline['ask'])/2)) if valid else None,
                        'use':'DESCRIPTIVE_ONLY_NOT_A_COMPLETED_BAR_OR_TRADING_SIGNAL'}
                self.state['horizons'][str(minutes)]=json.loads(json.dumps(rows,default=str));changed=True
                append(self.root/'event_capture.jsonl',{'kind':'QUOTE_REACTION','minutes':minutes,'measurements':rows})
        if changed:write_json(self.path,self.state)
        return self.state


def source_files(repo):
    repo=Path(repo)
    files=list((repo/'week05').rglob('*.py'))+list((repo/'week05'/'llm').glob('*.json'))
    files += [repo/'riskcollector'/'codex_provider.py',repo/'riskcollector'/'store.py']
    return sorted(p for p in files if 'runtime' not in p.parts and '__pycache__' not in p.parts)


def build_hashes(root):
    repo=Path(root).resolve().parents[1]
    # Git may check existing Week05 files out as CRLF on Windows. Hash the same text on every OS.
    return {p.relative_to(repo).as_posix():hashlib.sha256(p.read_bytes().replace(b'\r\n',b'\n')).hexdigest() for p in source_files(repo)}


def seal_build(root):
    root=Path(root);value={'sealed_at':now().isoformat(),'freeze_at':'2026-11-18T06:30:00Z',
                         'files':build_hashes(root),'source_hash_encoding':'UTF-8 bytes with CRLF normalized to LF',
                         'strategy_parameters_may_not_change':True}
    path=root/'results'/'release_build.json'
    if now()>=instant(value['freeze_at']):raise ValueError('AFTER_FREEZE_NO_NEW_BUILD')
    write_json(path,value);return value


def verify_build(root):
    path=Path(root)/'results'/'release_build.json'
    if not path.exists():raise ValueError('RELEASE_BUILD_NOT_SEALED')
    expected=json.loads(path.read_text(encoding='utf-8'))
    if expected['files']!=build_hashes(root):raise ValueError('RELEASE_BUILD_CHANGED')
    return expected
