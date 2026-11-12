"""NH overseas 1-minute bars: parsing, completed-bar discipline, quality report.

Observed semantics (2026-11-12, MGCZ26/MCLF27 and the earlier M2K/MYM calibration):
`occurs1_ref_dt + occurs1_exch_tm` is the bar START in KST although the field is
named exch_tm; `occurs1_cum_trd_qty` is the per-bar volume. The newest row mutates
until its minute ends, so a bar is usable only when end + 2 s <= receipt time.
"""
from datetime import datetime, timedelta
import hashlib
import json
from pathlib import Path

from ..common import KST, UTC

FIELDS = {'open': 'occurs1_open_pric', 'high': 'occurs1_high_pric',
          'low': 'occurs1_low_pric', 'close': 'occurs1_close_pric'}
CLOSE_GRACE = timedelta(seconds=2)


def session_of(start):
    """CME Globex day in KST terms: 08:00 KST to 07:00 KST next day."""
    local = start.astimezone(KST)
    return (local - timedelta(hours=8)).date()


def parse_row(raw):
    start = datetime.strptime(raw['occurs1_ref_dt'] + raw['occurs1_exch_tm'], '%Y%m%d%H%M%S').replace(tzinfo=KST)
    if start.second:
        raise ValueError('BAR_BOUNDARY')
    values = {k: float(raw[f]) for k, f in FIELDS.items()}
    if (min(values.values()) <= 0 or values['low'] > min(values['open'], values['close'])
            or values['high'] < max(values['open'], values['close'])):
        raise ValueError('BAR_OHLC')
    return {'start': start, 'end': start + timedelta(minutes=1), 'volume': int(float(raw['occurs1_cum_trd_qty'])),
            'session': session_of(start), **values}


def parse_body(body, symbol, exchange, received):
    """Completed bars of one chart-minute response, oldest first, plus counts."""
    if body.get('sym') not in ('', symbol) or body.get('exch_cd') != exchange:
        raise ValueError('CHART_IDENTITY')
    rows = body.get('Occurs1') or []
    if int(body.get('nrec') or 0) != len(rows):
        raise ValueError('CHART_INCOMPLETE')
    out, counts = {}, {'in_progress': 0, 'future': 0, 'zero_volume': 0, 'duplicate': 0}
    digest = hashlib.sha256(json.dumps(rows, sort_keys=True).encode()).hexdigest()
    for raw in rows:
        bar = parse_row(raw)
        if bar['start'] > received + CLOSE_GRACE:
            counts['future'] += 1
            continue
        if bar['end'] + CLOSE_GRACE > received:
            counts['in_progress'] += 1
            continue
        if bar['volume'] <= 0:
            counts['zero_volume'] += 1
            continue
        if bar['start'] in out:
            counts['duplicate'] += 1
            if any(out[bar['start']][k] != bar[k] for k in ('open', 'high', 'low', 'close', 'volume')):
                raise ValueError('DUPLICATE_BAR_CONFLICT')
            continue
        bar.update(symbol=symbol, received_at=received, source_hash=digest)
        out[bar['start']] = bar
    if counts['future']:
        raise ValueError('FUTURE_BAR')
    return [out[k] for k in sorted(out)], counts


def load_history(path, symbol, exchange):
    """Bars from a week04 market_data history JSONL (one REST page per line)."""
    merged, report = {}, {'pages': 0, 'conflicts': 0, 'duplicates': 0, 'zero_volume': 0, 'raw_rows': 0}
    hasher = hashlib.sha256()
    for line in Path(path).read_text(encoding='utf-8').splitlines():
        record = json.loads(line)
        hasher.update(line.encode())
        received = datetime.fromisoformat(record['received_at'])
        bars, counts = parse_body(record['raw'], symbol, exchange, received)
        report['pages'] += 1
        report['raw_rows'] += len(record['raw'].get('Occurs1') or [])
        report['zero_volume'] += counts['zero_volume']
        for bar in bars:
            old = merged.get(bar['start'])
            if old is None:
                merged[bar['start']] = bar
            else:
                report['duplicates'] += 1
                if any(old[k] != bar[k] for k in ('open', 'high', 'low', 'close', 'volume')):
                    report['conflicts'] += 1
    report['source_hash'] = hasher.hexdigest()
    return [merged[k] for k in sorted(merged)], report


def merge(existing, new):
    """Append newly completed bars; a changed closed bar is an error, never a silent update."""
    index = {b['start']: b for b in existing}
    added = []
    for bar in new:
        old = index.get(bar['start'])
        if old is None:
            index[bar['start']] = bar
            added.append(bar)
        elif any(old[k] != bar[k] for k in ('open', 'high', 'low', 'close', 'volume')):
            raise ValueError('CLOSED_BAR_REVISION')
    return [index[k] for k in sorted(index)], added


def resample(bars, minutes=5):
    """Completed N-minute bars. A bucket closes when a bar of a later bucket exists."""
    out, bucket, key = [], [], None
    for bar in bars:
        start = bar['start'].replace(minute=bar['start'].minute - bar['start'].minute % minutes)
        if key is not None and start != key:
            out.append(_combine(bucket, key, minutes))
            bucket = []
        key = start
        bucket.append(bar)
    return out


def _combine(bucket, start, minutes):
    return {'start': start, 'end': start + timedelta(minutes=minutes), 'open': bucket[0]['open'],
            'high': max(b['high'] for b in bucket), 'low': min(b['low'] for b in bucket),
            'close': bucket[-1]['close'], 'volume': sum(b['volume'] for b in bucket), 'n': len(bucket)}


def quality(bars, start_hm=(15, 0), end_hm=(18, 0)):
    """Coverage of the KST trading window per calendar day; gaps are reported, not filled."""
    days = {}
    for bar in bars:
        local = bar['start'].astimezone(KST)
        if (local.hour, local.minute) >= start_hm and (local.hour, local.minute) < end_hm:
            days.setdefault(local.date().isoformat(), []).append(local)
    expected = (end_hm[0] - start_hm[0]) * 60 + end_hm[1] - start_hm[1]
    per_day = {d: {'bars': len(v), 'missing_minutes': expected - len(v),
                   'first': v[0].strftime('%H:%M'), 'last': v[-1].strftime('%H:%M')} for d, v in sorted(days.items())}
    return {'window_days': len(days), 'expected_bars_per_day': expected, 'per_day': per_day,
            'total_bars': len(bars),
            'first_bar': bars[0]['start'].astimezone(UTC).isoformat() if bars else None,
            'last_bar': bars[-1]['start'].astimezone(UTC).isoformat() if bars else None}
