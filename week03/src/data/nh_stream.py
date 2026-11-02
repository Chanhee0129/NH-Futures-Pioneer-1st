"""Read-only NH minute-bar calibration and receipt-time normalization."""
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from ..common import KST, iso, stamp, digest, session_reason
from ..execution.ledger import ExecutionError
from ..execution.nh_demo import number, quantity
from ..instruments import SPECS, feed_symbols

SYMBOLS = {'MES': 'MESZ26', 'MNQ': 'MNQZ26'}
ALL_SYMBOLS = {s:s+'Z26' for s in SPECS}
OHLC = {'open': 'occurs1_open_pric', 'high': 'occurs1_high_pric',
        'low': 'occurs1_low_pric', 'close': 'occurs1_close_pric'}


def bar_start(row):
    try:
        value = datetime.strptime(str(row['occurs1_ref_dt']) + str(row['occurs1_exch_tm']),
                                  '%Y%m%d%H%M%S').replace(tzinfo=KST)
    except (KeyError, ValueError):
        raise ExecutionError('invalid_broker_bar_timestamp') from None
    if value.second:
        raise ExecutionError('bar_not_on_minute_boundary')
    return stamp(value)


def signature(row):
    return tuple(str(row.get(k)) for k in (*OHLC.values(), 'occurs1_cum_trd_qty'))


def verify_bar_clock(records, *, capture_sha256, verified_at=None, clock_skew_seconds=2, symbols=None):
    """Observe changing current bars, minute rollovers and stable closed bars.

This is empirical evidence for the captured DEMO feed, not an exchange-wide rule.
It may only be applied to subsequent observations, never to the calibration past.
"""
    result = {'source': 'NH_DEMO_chart-minute', 'scope': 'OBSERVED_DEMO_1MIN_ONLY',
              'capture_sha256': capture_sha256, 'instruments': {}, 'status': 'NOT_VERIFIED'}
    charts = [r for r in records if r['api'] == 'chart-minute']
    if not charts:
        raise ExecutionError('no_chart_calibration')
    result['capture_end'] = iso(max(stamp(r['received_at']) for r in records))
    result['verified_at'] = iso(verified_at or datetime.now(timezone.utc))
    if stamp(result['verified_at']) < stamp(result['capture_end']):
        raise ExecutionError('calibration_before_observations')
    result['clock_skew_seconds'] = clock_skew_seconds
    for symbol, code in (symbols or SYMBOLS).items():
        rows = sorted((r for r in charts if r['symbol'] == code), key=lambda r: stamp(r['received_at']))
        mutable, stable = defaultdict(set), defaultdict(set)
        closed_seen = defaultdict(int)
        labels, mismatches, severe_mismatches = set(), 0, 0
        for snapshot in rows:
            at = stamp(snapshot['received_at'])
            body = snapshot['raw']
            if (str(body.get('sym') or '').strip() not in ('', code) or body.get('exch_cd') != 'FCME'
                    or quantity(body.get('nrec')) != len(body.get('Occurs1', []))):
                raise ExecutionError('chart_calibration_schema_mismatch')
            bars = body['Occurs1']
            if not bars:
                continue
            latest = max(bar_start(r) for r in bars)
            if latest != at.replace(second=0, microsecond=0):
                mismatches += 1
            lower = (at-timedelta(seconds=clock_skew_seconds)).replace(second=0, microsecond=0)
            upper = (at+timedelta(seconds=clock_skew_seconds)).replace(second=0, microsecond=0)
            if not lower <= latest <= upper:
                severe_mismatches += 1
            labels.add(iso(latest))
            for row in bars:
                start = bar_start(row)
                if start <= at < start + timedelta(minutes=1):
                    mutable[iso(start)].add(signature(row))
                if start + timedelta(minutes=1, seconds=2) <= at:
                    stable[iso(start)].add(signature(row))
                    closed_seen[iso(start)] += 1
        transitions = max(0, len(labels) - 1)
        changed = [k for k, v in mutable.items() if len(v) >= 2]
        stabilized = [k for k in changed if len(stable.get(k, [])) == 1 and closed_seen[k] >= 2]
        revisions = [k for k, v in stable.items() if len(v) > 1]
        ok = len(rows) >= 6 and transitions >= 2 and len(stabilized) >= 2 and not revisions and severe_mismatches == 0
        result['instruments'][symbol] = {'nh_symbol': code, 'snapshot_count': len(rows),
            'identity_basis': 'single-symbol request; blank response sym is not identity confirmation',
            'minute_transitions': transitions, 'mutable_current_bars': changed,
            'stabilized_after_close': stabilized, 'closed_bar_revisions': revisions,
            'current_label_mismatches': mismatches, 'outside_clock_tolerance': severe_mismatches,
            'status': 'OBSERVED_START_KST' if ok else 'NOT_VERIFIED'}
    if all(v['status'] == 'OBSERVED_START_KST' for v in result['instruments'].values()):
        result['status'] = 'OBSERVED_START_KST'
    result['evidence_hash'] = digest(result)
    return result


def normalize_bars(body, symbol, received_at, evidence):
    check = dict(evidence)
    expected = check.pop('evidence_hash', None)
    if digest(check) != expected or evidence.get('status') != 'OBSERVED_START_KST':
        raise ExecutionError('bar_clock_not_verified')
    if stamp(received_at) < stamp(evidence['verified_at']):
        raise ExecutionError('future_calibration_evidence_not_available')
    if symbol not in evidence.get('instruments', {}):
        raise ExecutionError('bar_evidence_wrong_instrument')
    if (evidence['instruments'][symbol]['nh_symbol'] != ALL_SYMBOLS[symbol]
            or str(body.get('sym') or '').strip() not in ('', ALL_SYMBOLS[symbol]) or body.get('exch_cd') != 'FCME'):
        raise ExecutionError('bar_symbol_mismatch')
    rows = body.get('Occurs1', [])
    if quantity(body.get('nrec')) != len(rows):
        raise ExecutionError('chart_row_count_mismatch')
    events, excluded = [], 0
    for row in sorted(rows, key=bar_start):
        start = bar_start(row)
        end = start + timedelta(minutes=1)
        if end + timedelta(seconds=2) > stamp(received_at):
            excluded += 1
            continue
        values = {k: float(number(row.get(field))) for k, field in OHLC.items()}
        if (any(v <= 0 or number(v) % Decimal(str(SPECS[symbol]['tick'])) for v in values.values()) or
                values['low'] > min(values['open'], values['close']) or
                values['high'] < max(values['open'], values['close'])):
            raise ExecutionError('invalid_broker_bar_prices')
        event = {'kind': 'bar', 'symbol': symbol, 'nh_symbol': ALL_SYMBOLS[symbol],
            'start': iso(start), 'end': iso(end), 'observed_at': iso(end),
            'received_at': iso(received_at), **values, 'volume': quantity(row.get('occurs1_cum_trd_qty')),
            'complete': True, 'timestamp_semantics_verified': True,
            'clock_evidence_hash': expected, 'source': 'NH_DEMO_chart-minute', 'data_kind': 'REAL'}
        event['symbol_identity_basis'] = 'single-symbol request' if not str(body.get('sym') or '').strip() else 'response_echo'
        event['id'] = digest([symbol, event['start'], values, event['volume']])
        events.append(event)
    return events, excluded


def normalize_quote(body, symbol, received_at, config, *, broker_session_verified=False):
    at = stamp(received_at)
    if body.get('sym') != ALL_SYMBOLS[symbol] or str(body.get('biz_dt')) != at.astimezone(KST).strftime('%Y%m%d'):
        raise ExecutionError('quote_symbol_or_business_date_mismatch')
    try:
        observed = datetime.strptime(str(body['biz_dt']) + str(body['qt_rcv_tm']),
                                     '%Y%m%d%H%M%S').replace(tzinfo=KST)
    except (KeyError, ValueError):
        raise ExecutionError('quote_timestamp_missing') from None
    event = {'kind': 'quote', 'symbol': symbol, 'nh_symbol': ALL_SYMBOLS[symbol],
        'bid': float(number(body.get('bid_pric_1'))), 'ask': float(number(body.get('ask_pric_1'))),
        'observed_at': iso(observed), 'received_at': iso(at),
        'session_open': broker_session_verified and session_reason(at, config, event_required=False) is None,
        'source': 'NH_DEMO_bid-price', 'data_kind': 'REAL'}
    event['id'] = digest(event)
    return event


class NHReadFeed:
    """A read-only collector cannot hold a broker with order permission enabled."""
    def __init__(self, api, config, evidence, *, session_verified=lambda at: False):
        if api.enabled:
            raise ExecutionError('shadow_requires_orders_disabled')
        self.api, self.config, self.evidence = api, config, evidence
        self.session_verified = session_verified
        self.seen_bars = {}
        self.excluded_incomplete = 0
        self.duplicate_closed_bars = 0

    def sample(self):
        events = []
        seen = dict(self.seen_bars)
        for symbol in feed_symbols(self.config):
            code = ALL_SYMBOLS[symbol]
            day = datetime.now(KST).strftime('%Y%m%d')
            raw = self.api.read('chart-minute', {'exch_cd': 'FCME', 'sym': code,
                'inq_strt_dt': day, 'inq_ed_dt': day, 'strt_tm': '000000', 'ed_tm': '235959',
                'req_qty': '25', 'dcnt': '1', 'cidx_yn': '0', 'nxt_key': '99999999'})
            bars, excluded = normalize_bars(raw, symbol, self.api.last_received, self.evidence)
            self.excluded_incomplete += excluded
            for bar in bars:
                key = (symbol, bar['end'])
                if key in seen:
                    if seen[key] != bar['id']:
                        raise ExecutionError('closed_bar_revision')
                    self.duplicate_closed_bars += 1
                    continue
                events.append(bar)
                seen[key] = bar['id']
            raw = self.api.read('bid-price', {'exch_cd': 'FCME', 'sym': code})
            events.append(normalize_quote(raw, symbol, self.api.last_received, self.config,
                broker_session_verified=self.session_verified(self.api.last_received)))
        self.seen_bars = seen
        return events
