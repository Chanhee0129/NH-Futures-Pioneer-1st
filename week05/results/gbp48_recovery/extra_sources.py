"""Bounded inspection of non-live archives; no service calls or credential reads."""
import csv
from datetime import datetime
import io
import json
from pathlib import Path
import re
import sqlite3
import subprocess
import zipfile
from zoneinfo import ZoneInfo

from .contracts import UTC, WINDOWS, instant


def audit_other_sources(events, original, shared, prior, evidence):
    starts = {x for e in events for x in WINDOWS[-1].starts(e['release_datetime_utc'])}
    sources = []
    for name in ('inherited', 'fresh'):
        p = evidence.snapshot(shared/'week05/runtime'/name/'websocket_market.jsonl', 'nh/'+name+'_websocket_market.jsonl')
        count = hits = books = 0
        times = []
        for line in p.read_text(encoding='utf-8').splitlines():
            row = json.loads(line)
            body = row.get('message', {}).get('body', {})
            if body.get('sym') not in ('6BZ26', 'M6BZ26'):
                continue
            time = instant(row['received_at'])
            times.append(time)
            count += 1
            if time.replace(second=0, microsecond=0) in starts:
                hits += 1
                books += int(row.get('message', {}).get('header', {}).get('action_code') == 'FB')
        sources.append({'source': str(p.name), 'kind': 'NH_ARCHIVED_WS', 'gbp_messages': count,
                        'first_receipt': min(times) if times else None, 'last_receipt': max(times) if times else None,
                        'target_window_messages': hits, 'target_window_books': books,
                        'availability_basis': 'Original receipt timestamp; no present-day quote backprojection'})
    # Existing authorized sample only. Neither a purchase nor a new download.
    sample = evidence.snapshot(prior/'_private/market_sources/firstrate_b6_free.zip', 'providers/firstrate_b6_free.zip',
                               owner='INHERITED_RECOVERY_A37AA99_SAMPLE_DOWNLOAD')
    with zipfile.ZipFile(sample) as z:
        member = next(n for n in z.namelist() if n.endswith('B6_1min_sample.csv'))
        rows = list(csv.reader(io.StringIO(z.read(member).decode('utf-8-sig'))))
        if rows and rows[0][0].lower() == 'timestamp':
            rows = rows[1:]
        times = [datetime.fromisoformat(r[0]).replace(tzinfo=ZoneInfo('America/New_York')).astimezone(UTC) for r in rows]
        sources.append({'source': member, 'kind': 'INHERITED_FIRSTRATE_SAMPLE', 'rows': len(rows),
                        'first_utc': min(times), 'last_utc': max(times), 'target_window_rows': sum(t in starts for t in times),
                        'contract_identity_verified': False, 'price_adjustment_verified': False,
                        'timezone_basis': 'Existing sample README US Eastern; bar label START',
                        'status': 'OUTSIDE_FROZEN48; NO_CONTRACT_ID; NOT_ADMITTED'})
    for name in ('sample_1min.csv', 'sample_observations.csv'):
        p = evidence.snapshot(original/'week05/data_feasibility/results'/name, 'nh/'+name)
        with p.open(encoding='utf-8-sig') as f:
            rows = list(csv.DictReader(f))
        selected = [r for r in rows if r.get('symbol', '').startswith(('6B', 'M6B'))]
        times = [instant(r['timestamp_utc']) for r in selected if r.get('timestamp_utc')]
        sources.append({'source': name, 'kind': 'DERIVED_CSV_DUPLICATE_OF_INSPECTED_RAW', 'gbp_rows': len(selected),
                        'symbols': sorted({r['symbol'] for r in selected}), 'first_utc': min(times) if times else None,
                        'last_utc': max(times) if times else None, 'admission': 'RAW_RESPONSE_AUDIT_OWNS_DEDUPLICATION'})
    command = ['rg', '--files', '--hidden', '--no-ignore', '-g', '*.sqlite', '-g', '*.db',
               '-g', '!**/test*/**', '-g', '!**/pytest*/**', '-g', '!**/worktrees/**',
               '-g', '!**/.claude/**', '-g', '!**/.venv/**', '-g', '!**/node_modules/**', str(original)]
    names = subprocess.run(command, capture_output=True, text=True, check=False).stdout.splitlines()
    for index, name in enumerate(names):
        path = Path(name)
        item = {'source': str(path.relative_to(original)), 'kind': 'SQLITE_DISCOVERY', 'bytes': path.stat().st_size}
        if 'live' in str(path).lower() or Path(str(path)+'-wal').exists():
            item['status'] = 'SKIPPED_POTENTIALLY_ACTIVE_OR_WAL_STORE'
        elif path.stat().st_size > 2*1024*1024:
            item['status'] = 'SKIPPED_SIZE_BUDGET_OUTSIDE_WEEK05; NOT_CLAIMED_EXHAUSTIVE'
        else:
            snap = evidence.snapshot(path, f'archives/store_{index}.sqlite')
            con = sqlite3.connect(snap.as_uri()+'?mode=ro&immutable=1', uri=True)
            con.set_progress_handler(lambda: 1, 100000)  # hard instruction budget; tiny archived stores only
            try:
                tables = {r[0] for r in con.execute("select name from sqlite_master where type='table'")}
                matches = []
                if 'records' in tables:
                    for payload, in con.execute('select payload from records limit 1000'):
                        matches.extend(re.findall(r'(?<!\w)(?:6B|M6B)[FGHJKMNQUVXZ]\d{2}(?!\w)', payload or ''))
                item.update(status='BOUNDED_READ_ONLY_PAYLOAD_SYMBOL_SCAN', table_names=sorted(tables),
                            max_records_scanned=1000, gbp_symbols_found=sorted(set(matches)))
            except sqlite3.DatabaseError as exc:
                item.update(status='QUERY_BUDGET_OR_SCHEMA_LIMIT', error_type=type(exc).__name__)
            finally:
                con.close()
        sources.append(item)
    return {'sources': sources, 'scope': 'Week05 raw responses/CSV/JSONL and existing provider sample; bounded older SQLite discovery',
            'excluded_scope': 'live_cpi, live-named/WAL stores, test fixtures, nested unrelated worktrees and large non-Week05 databases',
            'global_filesystem_exhaustiveness_claim': False, 'new_external_data_downloads': 0, 'new_nh_requests': 0}
