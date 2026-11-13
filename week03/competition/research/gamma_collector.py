"""Polymarket Gamma probability recorder: builds the minute history that the blocked CLOB API would have given.

    python -m week03.competition.research.gamma_collector run [--out DIR] [--interval 60]
    python -m week03.competition.research.gamma_collector status [--out DIR]
    python -m week03.competition.research.gamma_collector analyze [--out DIR] [--history H --discovery D]

Why: clob.polymarket.com (price history) and data-api.polymarket.com answer HTTP 451 (error code
1026) from this network although Cloudflare locates it in KR, where the official docs say the API is
not restricted (see research_v2/results/20261112/polymarket_access_diagnosis.md). The lead-lag test
of research/polymarket.py therefore has no data and H3 stays EVENT_UNVERIFIED.
gamma-api.polymarket.com is served normally and returns current prices, best bid/ask and last
trade. Polling it once a minute and keeping every answer builds our own history from today on.
Nothing is bypassed: only the openly served Gamma host is used (same host allowlist as polymarket.py).

What is recorded per poll (one JSON line): the time the request was sent and the time the answer
arrived (the only honest "known at" time for a later no-lookahead test), and for each market the
outcome prices, best bid/ask, last trade price, spread, 24h volume, liquidity, Gamma's updatedAt
and closed flag. A failed poll is written as an error line; no price is ever filled in or carried
forward. The market set is chosen with polymarket.match_topics (gold: Fed/inflation/geopolitics;
oil: Iran/Hormuz/OPEC/crude) and refreshed every few hours; markets are added, never silently swapped.

This process has no NH connection, no account, no order path. It never touches the DEMO runner.
Stop it by creating the file STOP in the output folder (or with `stop`).
"""
from datetime import datetime, timedelta, timezone
from pathlib import Path
import argparse
import json
import os
import subprocess
import sys
import time

from ..common import KST, durable_json, stamp
from . import polymarket

UTC = timezone.utc
GAMMA_MARKETS = polymarket.GAMMA_BASE + '/markets'
MAX_MARKETS = 40
FIELDS = {'bestBid': 'best_bid', 'bestAsk': 'best_ask', 'lastTradePrice': 'last', 'spread': 'spread',
          'volume24hr': 'volume_24h', 'liquidityNum': 'liquidity', 'oneHourPriceChange': 'gamma_change_1h'}


def default_out():
    """Next to the main checkout (like nh-overseas-demo-state), so worktree clean-up never deletes the history."""
    here = Path(__file__).resolve()
    try:
        common = subprocess.run(['git', 'rev-parse', '--path-format=absolute', '--git-common-dir'], cwd=here.parent,
                                text=True, capture_output=True, check=True, timeout=20).stdout.strip()
        return Path(common).resolve().parent.parent / 'nh-polymarket-gamma'
    except Exception:
        return here.parents[4] / 'nh-polymarket-gamma'


def freshness(out, max_age_seconds, now=None, *, future_tolerance_seconds=5):
    """Fail-closed recorder check: ok only when status.json is readable, last_ok parses, and its age is in
    [-future_tolerance, max_age]. Anything else (missing file, bad JSON, null or unparsable last_ok, a timestamp in
    the future, a stale poll) is NOT ok. Returns a dict; never raises."""
    now = now or datetime.now(UTC)
    path = Path(out) / 'status.json'
    out_row = {'path': str(path), 'max_age_seconds': max_age_seconds, 'ok': False}
    try:
        status = json.loads(path.read_text(encoding='utf-8'))
    except FileNotFoundError:
        return {**out_row, 'reason': 'STATUS_MISSING'}
    except Exception as exc:
        return {**out_row, 'reason': 'STATUS_UNREADABLE', 'error': type(exc).__name__}
    last_ok = status.get('last_ok') if isinstance(status, dict) else None
    if not last_ok:
        return {**out_row, 'reason': 'LAST_OK_MISSING'}
    try:
        at = datetime.fromisoformat(str(last_ok).replace('Z', '+00:00'))
        if at.tzinfo is None:
            return {**out_row, 'reason': 'LAST_OK_WITHOUT_TIMEZONE', 'last_ok': last_ok}
    except ValueError:
        return {**out_row, 'reason': 'LAST_OK_UNPARSABLE', 'last_ok': last_ok}
    age = (now - at).total_seconds()
    out_row.update(last_ok=last_ok, age_seconds=round(age, 1), pid=status.get('pid'), errors=status.get('errors'))
    if age < -future_tolerance_seconds:
        return {**out_row, 'reason': 'LAST_OK_IN_FUTURE'}
    if age > max_age_seconds:
        return {**out_row, 'reason': 'STALE'}
    return {**out_row, 'ok': True, 'reason': 'FRESH'}


def _float(value):
    try:
        return None if value in (None, '') else float(value)
    except (TypeError, ValueError):
        return None


def compact(raw):
    """The fields we keep from one Gamma market row (prices as floats, nothing derived)."""
    prices = [_float(p) for p in polymarket._json_list(raw.get('outcomePrices'))]
    row = {'id': str(raw.get('id')), 'prices': prices, 'updated_at': raw.get('updatedAt'),
           'closed': raw.get('closed') is True, 'active': raw.get('active') is True}
    for source, name in FIELDS.items():
        row[name] = _float(raw.get(source))
    return row


class Collector:
    def __init__(self, out, *, interval=60, refresh_hours=6, opener=None, clock=None, sleep=time.sleep, max_markets=MAX_MARKETS):
        self.out = Path(out)
        self.interval, self.refresh = interval, timedelta(hours=refresh_hours)
        self.opener, self.clock, self.sleep = opener, clock or (lambda: datetime.now(UTC)), sleep
        self.max_markets = max_markets
        self.markets = {}                     # market_id -> {'roots', 'topics', 'question', 'outcomes', 'end_date', 'added_at'}
        self.last_selection = None
        self.polls = self.errors = 0
        self.last_ok = self.last_error = None
        self.started = None
        self.restored = 0

    # ---- market selection -----------------------------------------------------------------
    def restore(self):
        """Keep the markets of an earlier run. The top-N ranking changes from hour to hour, so a restarted recorder used
        to drop valid markets (2026-11-13: 15 -> 13). Markets leave only for a recorded reason (closed, inactive, expired)."""
        path = self.out / 'markets.json'
        try:
            saved = json.loads(path.read_text(encoding='utf-8')).get('markets') or {}
        except FileNotFoundError:
            return 0
        except Exception as exc:
            self._log('restore_error', {'error': '%s: %s' % (type(exc).__name__, str(exc)[:200])})
            return 0
        for market_id, entry in saved.items():
            if market_id not in self.markets and len(self.markets) < self.max_markets:
                self.markets[market_id] = dict(entry)
                self.restored += 1
        self._log('restore', {'markets': self.restored, 'open': sum(1 for m in self.markets.values() if not m.get('closed'))})
        return self.restored

    def recover_markets(self):
        """Re-add every market id that ever appeared in this folder's polls, if Gamma still reports it usable
        (active, open, unexpired, matching a topic). Run while no recorder is running. Returns a report."""
        now = self.clock()
        seen = set()
        for path in sorted(self.out.glob('gamma_*.jsonl')):
            for line in path.read_text(encoding='utf-8').splitlines():
                try:
                    rec = json.loads(line)
                except ValueError:
                    continue
                if rec.get('kind') == 'poll':
                    seen.update(str(m.get('id')) for m in rec.get('markets') or [] if m.get('id'))
        self.restore()
        missing = sorted(seen - set(self.markets))
        report = {'ids_in_history': len(seen), 'already_listed': len(seen & set(self.markets)), 'missing': missing, 'restored': [], 'not_restored': {}}
        if missing:
            url = GAMMA_MARKETS + '?' + '&'.join('id=' + i for i in missing) + '&limit=%d' % (len(missing) + 5)
            payload, _ = polymarket._get(url, self.opener)
            rows = {str(r.get('id')): r for r in payload if isinstance(r, dict)}
            for market_id in missing:
                raw = rows.get(market_id)
                norm = polymarket._normalize_market(raw, None, now.isoformat(), url, now) if raw else None
                if norm is None:
                    report['not_restored'][market_id] = 'NOT_RETURNED' if raw is None else 'INACTIVE_CLOSED_EXPIRED_OR_EXCLUDED'
                    continue
                matched = polymarket.match_topics([norm], max_per_root=self.max_markets)
                if not matched:
                    report['not_restored'][market_id] = 'NO_TOPIC_MATCH'
                    continue
                entry = self.markets[market_id] = {'roots': [], 'topics': [], 'question': norm['question'], 'outcomes': norm['outcomes'],
                                                   'end_date': norm['end_date'], 'event_slug': norm.get('event_slug'),
                                                   'added_at': now.isoformat(), 'recovered': True}
                for m in matched:
                    for key, value in (('roots', m.get('root')), ('topics', m.get('topic'))):
                        if value and value not in entry[key]:
                            entry[key].append(value)
                report['restored'].append({'market_id': market_id, 'question': norm['question'], 'roots': entry['roots'],
                                           'liquidity': norm.get('liquidity'), 'end_date': norm['end_date']})
        self.expire()
        durable_json(self.out / 'markets.json', {'updated': stamp(now), 'markets': self.markets, 'selection_errors': 0,
                                                 'source': 'recover_markets (ids from recorded polls, metadata from Gamma)'})
        self._log('recover_markets', {k: v for k, v in report.items() if k != 'missing'})
        return report

    def retire(self, market_id, reason, **fields):
        """Stop polling one market and say why. Its recorded history is kept and never joined to another id."""
        entry = self.markets[market_id]
        if entry.get('closed'):
            return
        entry.update(closed=True, removed_reason=reason, removed_at=self.clock().isoformat())
        self._log('market_removed', {'market_id': market_id, 'question': entry.get('question'), 'reason': reason, **fields})

    def expire(self):
        now = self.clock()
        for market_id, entry in list(self.markets.items()):
            end = entry.get('end_date')
            try:
                end_dt = datetime.fromisoformat(str(end).replace('Z', '+00:00')) if end else None
            except ValueError:
                end_dt = None
            if end_dt is not None and end_dt.tzinfo is not None and end_dt <= now:
                self.retire(market_id, 'EXPIRED', end_date=end)
    def select(self):
        now = self.clock()
        errors = []
        try:
            markets = polymarket.fetch_markets(now, opener=self.opener, errors=errors)
            matched = polymarket.match_topics(markets, max_per_root=8)
        except Exception as exc:
            self._log('selection_error', {'error': '%s: %s' % (type(exc).__name__, str(exc)[:200])})
            self.last_selection = now                 # retry at the next refresh, keep the current set
            return 0
        added = 0
        for m in matched:
            entry = self.markets.get(m['market_id'])
            if entry is None:
                if len(self.markets) >= self.max_markets:
                    continue
                entry = self.markets[m['market_id']] = {'roots': [], 'topics': [], 'question': m['question'],
                                                        'outcomes': m.get('outcomes'), 'end_date': m.get('end_date'),
                                                        'event_slug': m.get('event_slug'), 'added_at': now.isoformat()}
                added += 1
            for key, value in (('roots', m.get('root')), ('topics', m.get('topic'))):
                if value and value not in entry[key]:
                    entry[key].append(value)
        self.last_selection = now
        self.expire()
        durable_json(self.out / 'markets.json', {'updated': stamp(now), 'markets': self.markets,
                                                 'selection_errors': len(errors), 'source': 'polymarket.fetch_markets + match_topics'})
        self._log('selection', {'markets': len(self.markets), 'added': added, 'fetch_errors': len(errors)})
        return added

    # ---- one poll ---------------------------------------------------------------------------
    def poll(self):
        ids = [i for i, m in self.markets.items() if not m.get('closed')]
        if not ids:
            return None
        url = GAMMA_MARKETS + '?' + '&'.join('id=' + i for i in ids) + '&limit=%d' % (len(ids) + 5)
        sent = self.clock()
        self.polls += 1
        try:
            payload, body = polymarket._get(url, self.opener)
            received = self.clock()
            if not isinstance(payload, list):
                raise polymarket.PolymarketError('unexpected Gamma response shape')
            rows = [compact(r) for r in payload if isinstance(r, dict) and str(r.get('id')) in self.markets]
        except Exception as exc:
            self.errors += 1
            self.last_error = {'at': self.clock().isoformat(), 'error': '%s: %s' % (type(exc).__name__, str(exc)[:200])}
            self._log('poll_error', {'sent_at': sent.isoformat(), **self.last_error})
            return None
        for r in rows:                                           # stop asking for resolved markets; history is kept
            if r['closed']:
                self.retire(r['id'], 'CLOSED')
            elif r.get('active') is False:
                self.retire(r['id'], 'INACTIVE')
        returned = {r['id'] for r in rows}
        record = {'kind': 'poll', 'sent_at': sent.isoformat(), 'received_at': received.isoformat(),
                  'latency_ms': round((received - sent).total_seconds() * 1000), 'requested': len(ids),
                  'returned': len(rows), 'missing': sorted(set(ids) - returned), 'body_sha256_16': polymarket.evidence_id(body)[:16],
                  'markets': rows}
        self._append(received, record)
        self.last_ok = received.isoformat()
        return record

    def _append(self, at, record):
        path = self.out / ('gamma_%s.jsonl' % at.astimezone(KST).strftime('%Y%m%d'))
        with path.open('a', encoding='utf-8', newline='\n') as f:
            f.write(json.dumps(record, ensure_ascii=False, separators=(',', ':')) + '\n')

    def _log(self, kind, fields):
        now = self.clock()
        self._append(now, {'kind': kind, 'at': now.isoformat(), **fields})

    def status(self):
        return {'pid': os.getpid(), 'started': self.started, 'at': stamp(self.clock()), 'interval_seconds': self.interval,
                'markets': len(self.markets), 'open_markets': sum(1 for m in self.markets.values() if not m.get('closed')),
                'restored_markets': self.restored,
                'polls': self.polls, 'errors': self.errors, 'last_ok': self.last_ok, 'last_error': self.last_error,
                'last_selection': self.last_selection.isoformat() if self.last_selection else None, 'out': str(self.out)}

    # ---- main loop --------------------------------------------------------------------------
    def run(self, *, until=None, max_polls=None):
        self.out.mkdir(parents=True, exist_ok=True)
        self.started = self.clock().isoformat()
        stop = self.out / 'STOP'
        self._log('start', {'pid': os.getpid(), 'interval_seconds': self.interval, 'python': sys.version.split()[0]})
        self.restore()
        polls = 0
        while not stop.exists() and (until is None or self.clock() < until):
            if self.last_selection is None or self.clock() - self.last_selection >= self.refresh:
                self.select()
            self.poll()
            polls += 1
            durable_json(self.out / 'status.json', self.status())
            if max_polls is not None and polls >= max_polls:
                break
            # next minute boundary + 2 s, so each record sits just after a completed futures bar
            now = self.clock()
            target = now.replace(second=0, microsecond=0) + timedelta(seconds=self.interval + 2)
            while (target - self.clock()).total_seconds() > 0 and not stop.exists():
                self.sleep(min(1.0, (target - self.clock()).total_seconds()))
        self._log('stop', {'reason': 'STOP file' if stop.exists() else 'until/max_polls', 'polls': self.polls, 'errors': self.errors})
        durable_json(self.out / 'status.json', {**self.status(), 'stopped': self.clock().isoformat()})


# ---- reading the history back -----------------------------------------------------------------
def load_series(out, *, price='first_outcome'):
    """{market_id: [{'t': epoch seconds of RECEIPT, 'p': probability}]} from every recorded poll.

    `t` is when the answer arrived here, never Gamma's updatedAt, so a later test can only use
    what was actually known at that moment. price='mid' uses (best_bid + best_ask) / 2 instead.
    """
    series = {}
    for path in sorted(Path(out).glob('gamma_*.jsonl')):
        for line in path.read_text(encoding='utf-8').splitlines():
            rec = json.loads(line)
            if rec.get('kind') != 'poll':
                continue
            t = datetime.fromisoformat(rec['received_at']).timestamp()
            for m in rec['markets']:
                if price == 'mid' and m.get('best_bid') is not None and m.get('best_ask') is not None:
                    p = (m['best_bid'] + m['best_ask']) / 2
                else:
                    p = m['prices'][0] if m.get('prices') and m['prices'][0] is not None else None
                if p is not None:
                    series.setdefault(m['id'], []).append({'t': t, 'p': p})
    return series


def describe(series, *, window=(15, 18)):
    """How much each market actually moves, overall and inside the KST trading window."""
    out = {}
    for market_id, points in series.items():
        changes = [abs(b['p'] - a['p']) for a, b in zip(points, points[1:]) if b['p'] != a['p']]
        inside = [p for p in points if window[0] <= datetime.fromtimestamp(p['t'], KST).hour < window[1]]
        inside_changes = sum(1 for a, b in zip(inside, inside[1:]) if b['p'] != a['p'])
        out[market_id] = {'points': len(points), 'first': datetime.fromtimestamp(points[0]['t'], UTC).isoformat(),
                          'last': datetime.fromtimestamp(points[-1]['t'], UTC).isoformat(),
                          'changes': len(changes), 'share_of_minutes_with_change': round(len(changes) / max(1, len(points) - 1), 4),
                          'median_abs_change_pp': round(100 * sorted(changes)[len(changes) // 2], 3) if changes else None,
                          'window_points': len(inside), 'window_changes': inside_changes,
                          'last_probability': points[-1]['p']}
    return out


def analyze(out, history=None, discovery=None):
    series = load_series(out)
    markets = json.loads((Path(out) / 'markets.json').read_text(encoding='utf-8'))['markets'] if (Path(out) / 'markets.json').is_file() else {}
    report = {'at': stamp(datetime.now(UTC)), 'markets': {}}
    stats = describe(series)
    bars = {}
    if history and discovery:
        from types import SimpleNamespace
        from ..common import load_config
        from . import backtest
        loaded = backtest.load(SimpleNamespace(history=str(history), discovery=str(discovery), roots='MGC,MCL'), load_config())
        bars = {root: [{'start': r['start'].isoformat(), 'close': r['close']} for r in d['rows']] for root, d in loaded.items()}
    for market_id, s in stats.items():
        info = markets.get(market_id, {})
        entry = {'question': info.get('question'), 'roots': info.get('roots'), **s, 'lead_lag': {}}
        for root in info.get('roots') or []:
            if root in bars:
                result = polymarket.lead_lag(series[market_id], bars[root])
                entry['lead_lag'][root] = {k: result.get(k) for k in ('status', 'samples', 'nonzero_changes', 'best_lag', 'corr', 'p_adj', 'reason')}
        report['markets'][market_id] = entry
    if not bars:
        report['lead_lag'] = 'NOT_RUN: give --history/--discovery with NH minute bars that overlap the recorded period'
    return report


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('command', choices=('run', 'status', 'stop', 'analyze', 'check', 'recover-markets'))
    p.add_argument('--max-age', type=float, default=180, help='check: largest accepted age of the last successful poll (s)')
    p.add_argument('--out', help='output folder (default: nh-polymarket-gamma next to the main checkout)')
    p.add_argument('--interval', type=int, default=60)
    p.add_argument('--refresh-hours', type=float, default=6)
    p.add_argument('--history')
    p.add_argument('--discovery')
    args = p.parse_args(argv)
    out = Path(args.out) if args.out else default_out()
    if args.command == 'run':
        if not 30 <= args.interval <= 600:
            p.error('interval must be 30..600 seconds')
        from week03.run import process_lock
        out.mkdir(parents=True, exist_ok=True)
        if (out / 'STOP').exists():
            (out / 'STOP').unlink()                     # a previous stop request must not end the new run
        with process_lock(out / 'collector.lock'):        # one collector per folder
            Collector(out, interval=args.interval, refresh_hours=args.refresh_hours).run()
        return 0
    if args.command == 'recover-markets':
        from week03.run import process_lock
        with process_lock(out / 'collector.lock'):        # refuses while a recorder holds the lock
            print(json.dumps(Collector(out).recover_markets(), indent=1, ensure_ascii=False))
        return 0
    if args.command == 'check':
        result = freshness(out, args.max_age)
        print(json.dumps(result))
        return 0 if result['ok'] else 3
    if args.command == 'stop':
        out.mkdir(parents=True, exist_ok=True)
        (out / 'STOP').write_text(datetime.now(UTC).isoformat(), encoding='utf-8')
        print(json.dumps({'stop_requested': str(out / 'STOP')}))
        return 0
    if args.command == 'status':
        path = out / 'status.json'
        status = json.loads(path.read_text(encoding='utf-8')) if path.is_file() else None
        if status and status.get('last_ok'):
            status['seconds_since_last_ok'] = round((datetime.now(UTC) - datetime.fromisoformat(status['last_ok'])).total_seconds(), 1)
        print(json.dumps({'out': str(out), 'status': status, 'files': sorted(x.name for x in out.glob('gamma_*.jsonl'))}, indent=1))
        return 0
    print(json.dumps(analyze(out, args.history, args.discovery), indent=1, ensure_ascii=False))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
