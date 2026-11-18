"""Frozen window contracts and fail-closed quality rules (no market I/O)."""
from __future__ import annotations

from collections import defaultdict
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
import math
from zoneinfo import ZoneInfo

UTC = timezone.utc
LONDON = ZoneInfo('Europe/London')
KST = ZoneInfo('Asia/Seoul')


def instant(value):
    result = datetime.fromisoformat(value.replace('Z', '+00:00')) if isinstance(value, str) else value
    if result.tzinfo is None:
        raise ValueError('NAIVE_TIMESTAMP')
    return result.astimezone(UTC)


@dataclass(frozen=True)
class WindowContract:
    contract_id: str
    first_minute: int
    end_minute_exclusive: int
    purpose: str
    source: str

    @property
    def required_bars(self):
        return self.end_minute_exclusive - self.first_minute

    def starts(self, event_time):
        t = instant(event_time)
        return [t + timedelta(minutes=m) for m in range(self.first_minute, self.end_minute_exclusive)]

    def description(self):
        return {**asdict(self), 'required_bars': self.required_bars,
                'bar_interval': '[start,start+1minute)', 'labels': 'UTC minute starts',
                'completion_required': True, 'interpolation_allowed': False}


CANONICAL = 'GBP48_EXECUTION_95_V1'
WINDOWS = (
    WindowContract('W05_DESCRIPTION_64_V1', -30, 34, 'Legacy ex-post response only',
                   'week05/backtest/study.py:price_response'),
    WindowContract('W05_FEASIBILITY_90_V1', -30, 60, 'Legacy recovery diagnostics; never trading eligibility',
                   'week05/data/feasibility/validate_event_windows.py:window_coverage'),
    WindowContract(CANONICAL, -30, 65, 'Canonical common cohort for all trading comparisons',
                   'week05/backtest/engine.py:replay'),
)


def valid_bar(row):
    try:
        o, h, l, c = (float(row[k]) for k in ('open', 'high', 'low', 'close'))
        v = row.get('volume')
        return (all(math.isfinite(x) for x in (o, h, l, c)) and 0 < l <= min(o, c) <= max(o, c) <= h
                and v is not None and math.isfinite(float(v)) and float(v) > 0)
    except (ValueError, TypeError, KeyError):
        return False


def deduplicate(observations):
    groups = defaultdict(list)
    for row in observations:
        groups[(row['symbol'], row['start'])].append(row)
    clean, diagnostics = {}, defaultdict(lambda: defaultdict(int))
    for key, versions in groups.items():
        sym, _ = key
        stats = diagnostics[sym]
        stats['unique_timestamps'] += 1
        stats['duplicate_observations'] += len(versions) - 1
        complete = [r for r in versions if instant(r['downloaded_at']) >= instant(r['start']) + timedelta(minutes=1)]
        if not complete:
            stats['incomplete_timestamps'] += 1
            continue
        if len({tuple(r.get(k) for k in ('open', 'high', 'low', 'close', 'volume')) for r in complete}) > 1:
            stats['conflicting_closed_timestamps'] += 1
            continue
        row = min(complete, key=lambda r: instant(r['downloaded_at']))
        stats['zero_volume_timestamps'] += int(row.get('volume') == 0)
        stats['missing_volume_timestamps'] += int(row.get('volume') is None)
        stats['negative_volume_timestamps'] += int(isinstance(row.get('volume'), (int, float)) and row['volume'] < 0)
        prices = [row.get(k) for k in ('open', 'high', 'low', 'close')]
        stats['nonpositive_price_timestamps'] += int(any(isinstance(x, (int, float)) and x <= 0 for x in prices))
        stats['nonfinite_price_timestamps'] += int(any(not isinstance(x, (int, float)) or not math.isfinite(x) for x in prices))
        if not valid_bar(row):
            stats['invalid_or_nonpositive_volume_timestamps'] += 1
            continue
        # Historical download time remains the local receipt/availability time.
        row = dict(row, received_at=row['downloaded_at'], available_at=row['downloaded_at'],
                   market_available_at=None, market_availability_status='UNPROVEN_HISTORICAL_RECEIPT')
        clean[key] = row
        stats['valid_complete_bars'] += 1
        stats['range_over_5pct_diagnostic'] += int((row['high']-row['low'])/row['open'] > .05)
        stats['off_tick_price_diagnostic'] += int(any(abs(x/.0001-round(x/.0001)) > 1e-6 for x in prices))
    for stats in diagnostics.values():
        for field in ('incomplete_timestamps','conflicting_closed_timestamps','invalid_or_nonpositive_volume_timestamps',
                      'zero_volume_timestamps','negative_volume_timestamps','missing_volume_timestamps',
                      'nonpositive_price_timestamps','nonfinite_price_timestamps','range_over_5pct_diagnostic',
                      'off_tick_price_diagnostic'):
            stats.setdefault(field, 0)
    return clean, {k: dict(v) for k, v in diagnostics.items()}


def missing_runs(starts):
    starts = sorted(starts)
    runs = []
    for value in starts:
        if runs and value == runs[-1][1]:
            runs[-1][1] = value + timedelta(minutes=1)
        else:
            runs.append([value, value + timedelta(minutes=1)])
    return [{'start': a.isoformat(), 'end_exclusive': b.isoformat(), 'minutes': int((b-a).total_seconds()/60)}
            for a, b in runs]


def quarterly_candidate(product, event_time):
    """Calendar search candidate only. Never infer volume leadership or NH tradability."""
    day = instant(event_time).astimezone(LONDON).date()
    for year in (day.year, day.year + 1):
        for month, code in ((3, 'H'), (6, 'M'), (9, 'U'), (12, 'Z')):
            first = day.replace(year=year, month=month, day=1)
            third_wednesday = first + timedelta(days=(2-first.weekday()) % 7 + 14)
            termination = third_wednesday - timedelta(days=2)
            if day < termination:
                return {'symbol': f'{product}{code}{year % 100:02d}',
                        'rule_expiry_candidate': termination.isoformat(),
                        'expiry_verified': False, 'active_contract_verified': False,
                        'roll_date': None, 'roll_verified': False,
                        'candidate_policy': 'Nearest unexpired quarterly; holiday exceptions and volume roll unverified'}
    raise ValueError('NO_CANDIDATE')


def cohort_blockers(*, present, expected, contract_verified, label_verified,
                    schedule_available_at, decision_time, feature_available_at,
                    first_actual_verified=False, actual_available_at=None,
                    consensus_verified=False, consensus_available_at=None, event_time=None):
    reasons = []
    if present != expected:
        reasons.append('BLOCKED_MISSING_BARS')
    if not contract_verified:
        reasons.append('BLOCKED_CONTRACT')
    decision = instant(decision_time)
    if (not label_verified or schedule_available_at is None or instant(schedule_available_at) > decision
            or feature_available_at is None or instant(feature_available_at) > decision):
        reasons.append('BLOCKED_PIT')
    price = not reasons
    surprise_reasons = list(reasons)
    if not first_actual_verified or actual_available_at is None or instant(actual_available_at) > decision:
        if 'BLOCKED_PIT' not in surprise_reasons:
            surprise_reasons.append('BLOCKED_PIT')
    if (not consensus_verified or consensus_available_at is None or event_time is None
            or instant(consensus_available_at) >= instant(event_time)):
        surprise_reasons.append('BLOCKED_CONSENSUS')
    return price, not surprise_reasons, reasons, surprise_reasons


def chronological_split(events):
    days = sorted({instant(e['release_datetime_utc']).astimezone(LONDON).date().isoformat() for e in events})
    a, b = int(len(days)*.6), int(len(days)*.8)
    mapping = {d: 'train' if i < a else 'validation' if i < b else 'sealed_test' for i, d in enumerate(days)}
    return {e['event_id']: mapping[instant(e['release_datetime_utc']).astimezone(LONDON).date().isoformat()] for e in events}
