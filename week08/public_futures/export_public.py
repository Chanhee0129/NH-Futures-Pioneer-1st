"""Read-only, allowlist exporter. Never import the trading application or call a broker.

Only this module's dist output is deployable. Source documents, SQLite, credentials,
market quotes, probabilities, prompts and raw LLM responses never enter dist.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import math
import os
import re
import shutil
import sqlite3
import tempfile
from contextlib import closing
from datetime import datetime, timezone, timedelta
from decimal import Decimal
from pathlib import Path

HERE = Path(__file__).resolve().parent
WORKSPACE = HERE.parent
_config_path=HERE/'private/source_config.json'
_config=json.loads(_config_path.read_text(encoding='utf-8')) if _config_path.exists() else {}
DEFAULT_SOURCE = Path(os.environ.get('FAG_SOURCE_DIR') or _config.get('source','__configure_FAG_SOURCE_DIR__'))
REPORT_PATH = Path(os.environ.get('FAG_REPORT_FILE') or _config.get('report','__optional_reconciled_report__'))
KST = timezone(timedelta(hours=9))
ASSETS = {'MES', 'ZT'}
ACTIONS = {'BUY', 'SELL', 'WAIT', 'UNDETERMINED', 'INACTIVE', 'PENDING'}
STRATEGIES = {'per_product', 'global'}
EVENT_LABELS = {
    'FILLED': '체결 확인', 'EXIT_FILLED': '청산 확인',
    'WAIT': '관망', 'ENTRY_BLOCKED': '진입 조건 미충족', 'EXIT_BLOCKED': '청산 조건 대기',
    'ACCEPTED': '접수 확인 · 체결과 구분', 'ORDER_UNKNOWN': '접수 미확정',
    'ORDER_NOT_SENT': '전송 전 차단', 'ORDER_RECOVERY_UNRESOLVED': '접수 대조 미완료',
    'ADMIN_UNCERTAINTY_WAIVER': '운영자 예외 승인 · 원접수 미확정',
    'ADMIN_EXECUTION_RESULT': '운영자 승인 실행 결과', 'REJECTED': '거절',
    'CANCELLED': '취소 확인', 'SIGNAL_FROZEN': '판단 기록', 'REVIEW': '독립 근거 검토',
}
PUBLIC_REFERENCE_USD = 100000  # A chosen presentation benchmark, NOT account equity.


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)


def digest(value):
    return hashlib.sha256(canonical(value).encode('utf-8')).hexdigest()


def read(path, default=None):
    return json.loads(path.read_text(encoding='utf-8-sig')) if path.exists() else default


def number(value):
    if value is None or isinstance(value, bool) or value == '':
        return None
    n = float(value)
    if not math.isfinite(n):
        raise ValueError('Non-finite source number')
    return n


def integer(value):
    n = number(value)
    if n is None or n != int(n):
        raise ValueError('Expected integer')
    return int(n)


def date(value):
    value = str(value)
    if not re.fullmatch(r'20\d\d-\d{2}-\d{2}', value):
        raise ValueError('Invalid date')
    return datetime.strptime(value, '%Y-%m-%d').date().isoformat()


def timestamp(value):
    d = datetime.fromisoformat(str(value).replace('Z', '+00:00'))
    if d.tzinfo is None:
        raise ValueError('Timestamp requires timezone')
    return d.astimezone(KST).isoformat(timespec='seconds')


def enum(value, choices):
    if value not in choices:
        raise ValueError('Unexpected source enumeration')
    return value


def contract(value):
    if not re.fullmatch(r'[A-Z0-9]{1,12}[FGHJKMNQUVXZ]\d{2}', str(value)):
        raise ValueError('Unexpected contract')
    return value


def source_hashes(source):
    paths = list(source.glob('*.py')) + list(source.glob('*.json'))
    paths += list((source/'web').glob('*')) + list((source/'frozen').glob('*'))
    return {str(p.relative_to(source)): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in paths if p.is_file()}


def read_ledger(source):
    """Copy a stable DB+WAL pair; SQLite can write shared memory only in our temp dir."""
    db = source/'runtime/ledger.sqlite3'
    if not db.is_file():
        raise FileNotFoundError('Operational ledger is missing; refusing stale fallback')
    for _ in range(5):
        paths = [db, Path(str(db)+'-wal')]
        before = {p.name: p.read_bytes() for p in paths if p.exists()}
        after = {p.name: p.read_bytes() for p in paths if p.exists()}
        if before != after:
            continue
        with tempfile.TemporaryDirectory(prefix='fag-readonly-') as temp:
            dest = Path(temp)/db.name
            for name, blob in before.items():
                (Path(temp)/name).write_bytes(blob)
            with closing(sqlite3.connect(dest.as_uri()+'?mode=ro', uri=True)) as con:
                con.row_factory = sqlite3.Row
                if con.execute('PRAGMA quick_check').fetchone()[0] != 'ok':
                    raise ValueError('Ledger integrity check failed')
                events = [dict(seq=r['seq'], at=r['at'], kind=r['kind'], body=json.loads(r['body']))
                          for r in con.execute('SELECT seq,at,kind,body FROM events ORDER BY seq')]
                intents = [dict(state=r['state'], body=json.loads(r['body']))
                           for r in con.execute('SELECT state,body FROM intents')]
                positions = [json.loads(r['body']) for r in con.execute('SELECT body FROM positions')]
            return events, intents, positions, hashlib.sha256(b''.join(before[k] for k in sorted(before))).hexdigest()
    raise RuntimeError('Ledger changed during read; retry next synchronization')


def public_trades(events, intents, report):
    """Pair confirmed fills only. Accepted/unknown order intents are never executions."""
    held, trades = {}, []
    for e in events:
        b = e['body']
        if e['kind'] == 'FILLED' and b.get('kind_of_order') == 'ENTRY':
            a=b['asset']
            if not re.fullmatch('[A-Z0-9]{1,12}',a):raise ValueError('Invalid asset')
            candidates = [i['body'] for i in intents if i['state'] == 'FILLED'
                          and i['body'].get('kind') == 'ENTRY' and i['body'].get('asset') == a
                          and i['body'].get('date') == b.get('date')]
            if len(candidates) != 1 or a in held:
                raise ValueError('Ambiguous execution pairing; fail closed')
            i = candidates[0]
            if contract(i['contract'])[:-3]!=a:raise ValueError('Contract does not match asset')
            trade = dict(id=f'T{len(trades)+1:03d}', asset=a, contract=contract(i['contract']),
                         direction='BUY' if i['direction'] == 1 else 'SELL',
                         quantity=integer(b['quantity']), entry_at=timestamp(e['at']),
                         entry_price=number(b['price']), exit_at=None, exit_price=None,
                         time_basis='운영 원장 체결 확인 시각', status='OPEN', gross_usd=None,
                         fees_usd=None, net_usd=None, fee_status='UNCONFIRMED',
                         exception=bool(i.get('admin_approval_id')))
            held[a] = trade
            trades.append(trade)
        elif e['kind'] == 'EXIT_FILLED':
            a=b['asset']
            if not re.fullmatch('[A-Z0-9]{1,12}',a):raise ValueError('Invalid asset')
            if a not in held:
                raise ValueError('Unpaired exit; refusing misleading performance')
            t = held.pop(a)
            t.update(exit_at=timestamp(e['at']), exit_price=number(b['price']), status='CLOSED',
                     gross_usd=number(b['gross']), fees_usd=number(b.get('commission')),
                     net_usd=number(b.get('net')))
            if t['fees_usd'] is not None and t['net_usd'] is not None:
                t['fee_status'] = 'CONFIRMED'
    # Optional previously reconciled report: match asset, both dates, both prices and gross.
    # This only fills verified historical fees; never assumes a future exit fee.
    for t in trades:
        for r in report.get('trades', []):
            if not (r.get('asset') == t['asset'] and r.get('entry') and r['entry'][:10] == t['entry_at'][:10]):
                continue
            if abs(number(r['entry_price']) - t['entry_price']) > .00001:
                continue
            if t['status'] == 'CLOSED' and r.get('exit') and r['exit'][:10] == t['exit_at'][:10]:
                if (abs(number(r['exit_price'])-t['exit_price']) < .00001
                        and r.get('gross') is not None and abs(number(r['gross'])-t['gross_usd']) < .001
                        and r.get('net') is not None and r.get('fees') is not None):
                    t.update(fees_usd=number(r['fees']), net_usd=number(r['net']), fee_status='RECONCILED_REPORT')
    return trades


def performance(trades, days):
    out = []
    for day in days:
        closed = [t for t in trades if t['exit_at'] and t['exit_at'][:10] <= day]
        gross = sum(Decimal(str(t['gross_usd'])) for t in closed)
        missing = sum(t['net_usd'] is None for t in closed)
        net = None if missing else sum(Decimal(str(t['net_usd'])) for t in closed)
        out.append(dict(date=day, gross_usd=round(float(gross), 4),
                        net_usd=None if net is None else round(float(net), 4),
                        return_pct=round(float(gross)/PUBLIC_REFERENCE_USD*100, 6),
                        closed=len(closed), fees_unconfirmed=missing))
    return out


def export(source=DEFAULT_SOURCE, output=None):
    output = output or HERE/'dist'
    source = source.resolve()
    before = source_hashes(source)
    events, intents, positions, ledger_hash = read_ledger(source)
    notes = read(HERE/'reviewed_notes.json')
    ranks = read(source/'frozen/ranks.json', [])
    selected = [r for r in ranks if r.get('per_product_selected')]
    relations = []
    for r in selected:
        n = notes.get(r['relation_id'])
        if not n or n['response_sha256'] != digest(r['llm_response']):
            continue  # New unreviewed explanations remain explicitly unknown in history.
        relations.append(dict(id=n['id'], asset=enum(r['asset'], ASSETS), leader=n['leader'],
                              follower=n['follower'], summary=n['summary'], caveat=n['caveat'],
                              statistical_rank=integer(r['rank']), global_rank=integer(r['global_rank']),
                              product_rank=integer(r['product_rank']), strength=n['strength'],
                              statistical_sign=enum(integer(r['co_movement']), {-1, 1}),
                              mapping_sign=enum(integer(r['mapping_sign']), {-1, 1}),
                              llm_sign=enum(r['llm_response']['sign'], {'negative','positive'}),
                              statistical_caveat='관계의 선정 순위는 통계적 유의성이나 인과관계의 입증을 의미하지 않습니다. 표 합계는 동결된 운영 규칙의 계산 결과입니다.'))
    # Current signals only. Old retrospective replays remain separately labeled.
    day_data = []
    for p in sorted((source/'runtime/signals').glob('*.json')):
        s = read(p)
        day = date(s['date'])
        decisions = [dict(asset=enum(d['asset'], ASSETS), strategy=enum(d['strategy'], STRATEGIES),
                          action=enum(d['action'], ACTIONS), votes=integer(d['net']) if d.get('net') is not None else None)
                     for d in s['decisions']]
        votes = [dict(id=notes[r['relation_id']]['id'], vote=integer(r['vote']) if r.get('vote') is not None else None)
                 for r in s['relations'] if r['relation_id'] in notes]
        day_data.append(dict(date=day, cutoff=timestamp(s['cutoff']), decisions=decisions, votes=votes,
                             review_available={a:bool(read(source/f'runtime/reviews/{day}_{a}.json',{}).get('parsed')) for a in sorted(ASSETS)}))
    report = read(REPORT_PATH, {})
    trades = public_trades(events, intents, report)
    from history_public import build_history, merge_archive, save_archive, reason, EXTRA_EVENTS
    history,reviews,previous=build_history(source,events,notes)
    labels={**EVENT_LABELS,**EXTRA_EVENTS}
    public_events = [dict(at=timestamp(e['at']), date=date(e['body'].get('date') or timestamp(e['at'])[:10]),
                          asset=e['body'].get('asset') if e['body'].get('asset') in ASSETS else None,
                          kind=e['kind'], label=labels[e['kind']],reason=reason(e['body'].get('reason')))
                     for e in events if e['kind'] in labels]
    days = sorted({d['date'] for d in day_data} | {t['entry_at'][:10] for t in trades}
                  | {t['exit_at'][:10] for t in trades if t['exit_at']})
    if not days:
        raise ValueError('No operational dates')
    for day in days:
        if not any(d['date'] == day for d in day_data):
            day_data.append(dict(date=day, cutoff=None, decisions=[], votes=[], review_available={}))
    theory = []
    for r in read(source/'runtime/virtual_ledgers.json', []):
        theory.append(dict(date=date(r['date']), asset=enum(r['asset'], ASSETS),
                           strategy=enum(r['strategy'], STRATEGIES), action=enum(r['action'], ACTIONS),
                           closed=r.get('status')=='CLOSED', net_usd=number(r.get('net'))))
    public_positions = [dict(asset=enum(p['asset'], ASSETS), direction='BUY' if p['direction']==1 else 'SELL',
                             quantity=integer(p['quantity'])) for p in positions]
    payload = dict(schema_version=3, mode='NH_DEMO', source_updated_at=max(timestamp(e['at']) for e in events),
                   published_at=datetime.now(KST).isoformat(timespec='seconds'), dates=days,
                   days=sorted(day_data,key=lambda d:d['date']), relations=relations, trades=trades,
                   events=public_events, positions=public_positions, theory=theory,
                   performance=performance(trades, days), reference_usd=PUBLIC_REFERENCE_USD,
                   source_disclosure='NH 모의계좌의 실제 체결 확인 기록. 실계좌 성과와 구분합니다.',
                   market_data_disclosure='시장 호가·분봉·확률 시계열·계약 원문은 미공개. 체결 가격은 본 프로젝트 거래 기록입니다.')
    payload.update(history=history,reviews=reviews,policy_history=[
        dict(date='2026-12-06',at=None,version='운영 전 동결',summary='후보·LLM 응답을 운영 전에 동결했습니다. v5.1 연구 엔진과 별도인 3일 모의운영 기록입니다.',source='동결 manifest 및 운영 변경 문서'),
        dict(date='2026-12-08',at=None,version='유연 진입 v3',summary='08:30 최초 판단을 보존하고 미확인 입력·청산 지연 시 재판단을 별도 저장합니다. 후보·LLM·통계 부호는 유지했습니다. 변경 적용의 정확한 시각은 미확인입니다.',source='운영 변경 문서'),
        dict(date='2026-12-08',at=None,version='주문 복구 revision 3.2',summary='09:07 주문 오류 후 전송 증빙 보존과 대조를 보완했습니다. 미확정 주문 재송신을 금지하며 정확한 배포 시각은 미확인입니다.',source='운영 변경 문서'),
    ])
    operation = read(source/'runtime/operation_public.json', {})
    if operation.get('entry_dates') == ['2026-12-11'] and operation.get('exit_date') == '2026-12-14':
        registered_at = timestamp(operation['at'])
        payload['policy_history'].append(dict(date=registered_at[:10], at=registered_at,
            version='12월 11일 운영 일정',
            summary='Strategy 1 revision 3.5의 동결 후보·선정·방향·위험관리 규칙을 유지합니다. 12/11 08:30 판단, 08:35~09:10 조건부 진입, 보유분은 12/14 08:35 청산 예정입니다. 종료된 관계는 대체하지 않습니다.',
            source='독립 운영 설정 및 코드·동결 자료 SHA256 검증'))
    merge_archive(payload,previous)
    from network_public import attach_networks
    payload['networks']=attach_networks(source,notes,payload['history'],previous)
    for d in payload['dates']:
        if not any(x['date']==d for x in payload['days']):payload['days'].append(dict(date=d,cutoff=None,decisions=[],votes=[],review_available={}))
    payload['days'].sort(key=lambda x:x['date'])
    payload['performance']=performance(payload['trades'],payload['dates'])
    from incidents_public import build_incidents
    payload['incidents']=build_incidents(payload,previous,source)
    payload['dates']=sorted(set(payload['dates'])|{i['date'] for i in payload['incidents'] if i['scope']=='OPERATIONS'})
    for d in payload['dates']:
        if not any(x['date']==d for x in payload['days']):payload['days'].append(dict(date=d,cutoff=None,decisions=[],votes=[],review_available={}))
    payload['days'].sort(key=lambda x:x['date'])
    payload['performance']=performance(payload['trades'],payload['dates'])
    # Explanation work runs only in this read-only publisher, never in orders.
    from thesis_public import attach_explanations
    try:
        explanation_failures=attach_explanations(payload,previous,source)
    except (OSError,ValueError,KeyError,TypeError):
        payload['explanations']=previous.get('explanations',[])
        explanation_failures=['provenance_unavailable']
    payload['source_updated_at']=max([payload['source_updated_at']]+[h['recorded_at'] for h in history]+[i['last_at'] for i in payload['incidents'] if i['last_at']])
    # Final gate validates exact schema before writing any public files.
    from validate_public import validate_payload, validate_bundle
    validate_payload(payload)
    output.mkdir(parents=True, exist_ok=True)
    for name in ['index.html','app.js','research.js','research.css','history.js','personal.js','nh.js','date-picker.js','theme.js','theme.css','style.css','social-preview.png','_headers','_routes.json','404.html']:
        shutil.copyfile(HERE/'web'/name,output/name)
    (output/'data').mkdir(exist_ok=True)
    (output/'data/public.json').write_text(canonical(payload)+'\n',encoding='utf-8')
    text = io.StringIO(newline='')
    fields = ['id','asset','direction','quantity','entry_at','entry_price','exit_at','exit_price','status','gross_usd','fees_usd','net_usd','fee_status']
    writer = csv.DictWriter(text, fields, extrasaction='ignore')
    writer.writeheader()
    writer.writerows(payload['trades'])
    (output/'data/trades.csv').write_text('\ufeff'+text.getvalue(),encoding='utf-8')
    validate_bundle(output)
    if source_hashes(source) != before:
        raise RuntimeError('Operational source changed during export; publication paused')
    save_archive(payload)
    evidence = dict(at=payload['published_at'], source=str(source), ledger_sha256=ledger_hash,
                    protected_source_hashes=before, trade_count=len(trades), event_count=len(public_events),
                    content_sha256=digest({k:v for k,v in payload.items() if k!='published_at'}),
                    public_sha256=hashlib.sha256((output/'data/public.json').read_bytes()).hexdigest(),
                    latest=payload['performance'][-1], protected_sources_unchanged=True)
    (HERE/'private').mkdir(exist_ok=True)
    (HERE/'private/explanation_status.json').write_text(canonical(dict(failed=explanation_failures,records=len(payload['explanations']))),encoding='utf8')
    (HERE/'private/export_evidence.json').write_text(json.dumps(evidence,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps({k:evidence[k] for k in ['trade_count','event_count','latest','protected_sources_unchanged']},ensure_ascii=False))
    return payload


if __name__ == '__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--source', type=Path, default=DEFAULT_SOURCE)
    args=parser.parse_args()
    export(args.source)
