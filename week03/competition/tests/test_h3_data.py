"""Gamma data path hardening (2026-11-13): markets survive a recorder restart, lost markets are recovered with a reason,
and a corrupt / future / duplicate line is quarantined without stopping the reader."""
from datetime import datetime, timedelta, timezone
import json

from week03.competition.event import gamma as gamma_mod
from week03.competition.research import gamma_collector as gc
from week03.competition.research import polymarket
from .test_gamma_collector import Clock, gamma_row, make, records

UTC = timezone.utc


def full_row(market_id, p, *, closed=False, active=True, end='2027-01-01T04:59:00Z', question=None):
    r = gamma_row(market_id, p, closed=closed)
    r.update(question=question or 'Iran leadership change by December 31?', active=active, archived=False, endDate=end,
             outcomes=json.dumps(['Yes', 'No']), clobTokenIds=json.dumps(['t1', 't2']))
    return r


# ---- collector: restart, expiry, recovery -------------------------------------------------------
def test_restart_keeps_markets_a_new_selection_would_drop(tmp_path, monkeypatch):
    c, clock, _ = make(tmp_path, [])
    c.select = lambda: 0
    (tmp_path / 'markets.json').write_text(json.dumps({'markets': {
        '1535973': {'roots': ['MCL'], 'topics': ['iran'], 'question': 'Iran leadership change by December 31?', 'end_date': '2027-01-01T04:59:00+00:00'},
        '4906129': {'roots': ['MCL'], 'topics': ['iran'], 'question': 'US announces end of Iranian blockade by March 31, 2027?',
                    'end_date': '2027-04-01T03:59:00+00:00'}}}))
    fresh = gc.Collector(tmp_path, opener=lambda url: b'[]', clock=clock, sleep=clock.sleep)
    assert fresh.restore() == 2 and {'1535973', '4906129'} <= set(fresh.markets)
    assert any(r['kind'] == 'restore' and r['markets'] == 2 for r in records(tmp_path))


def test_markets_leave_only_with_a_reason(tmp_path):
    c, clock, _ = make(tmp_path, [[full_row('1', 0.5, closed=True), full_row('2', 0.4, active=False)]])
    c.markets['3'] = {'roots': ['MGC'], 'question': 'old', 'end_date': '2026-11-12T07:00:00+00:00'}
    c.expire()
    c.poll()
    removed = {r['market_id']: r['reason'] for r in records(tmp_path) if r['kind'] == 'market_removed'}
    assert removed == {'3': 'EXPIRED', '1': 'CLOSED', '2': 'INACTIVE'}
    assert all(c.markets[m]['closed'] for m in ('1', '2', '3'))
    assert [i for i, m in c.markets.items() if not m.get('closed')] == []


def test_recover_markets_restores_valid_ids_from_history_only(tmp_path, monkeypatch):
    clock = Clock()
    poll = {'kind': 'poll', 'received_at': '2026-11-12T15:00:02+00:00',
            'markets': [{'id': i, 'prices': [0.5, 0.5]} for i in ('1535973', '4906129', '999', 'live')]}
    (tmp_path / 'gamma_20261113.jsonl').write_text(json.dumps(poll) + '\n{"kind":"poll","rec\n')
    (tmp_path / 'markets.json').write_text(json.dumps({'markets': {'live': {'roots': ['MGC'], 'question': 'q', 'end_date': '2027-01-01T00:00:00+00:00'}}}))
    rows = [full_row('1535973', 0.07), full_row('4906129', 0.6, question='US announces end of Iranian blockade by March 31, 2027?'),
            full_row('999', 0.5, closed=True)]
    c = gc.Collector(tmp_path, opener=lambda url: json.dumps(rows).encode(), clock=clock, sleep=clock.sleep)
    monkeypatch.setattr(polymarket, 'match_topics', lambda ms, max_per_root=8: [{**m, 'root': 'MCL', 'topic': 'iran'} for m in ms])
    report = c.recover_markets()
    assert sorted(r['market_id'] for r in report['restored']) == ['1535973', '4906129']
    assert report['not_restored'] == {'999': 'INACTIVE_CLOSED_EXPIRED_OR_EXCLUDED'} and report['already_listed'] == 1
    saved = json.loads((tmp_path / 'markets.json').read_text())['markets']
    assert {'1535973', '4906129', 'live'} <= set(saved) and saved['1535973']['recovered'] is True and saved['1535973']['roots'] == ['MCL']
    assert '999' not in saved


def test_recover_markets_refuses_while_a_recorder_holds_the_lock(tmp_path):
    from week03.run import process_lock
    with process_lock(tmp_path / 'collector.lock'):
        try:
            gc.main(['recover-markets', '--out', str(tmp_path)])
            raised = False
        except ValueError:
            raised = True
    assert raised


# ---- reader: quarantine instead of a dead feed -------------------------------------------------
def poll_line(at, p, market='M'):
    return json.dumps({'kind': 'poll', 'received_at': at.isoformat(), 'markets': [{'id': market, 'prices': [p, 1 - p], 'closed': False, 'active': True}]})


def test_corrupt_line_is_quarantined_and_later_lines_are_still_read(tmp_path):
    t0 = datetime(2026, 11, 12, 6, 0, 2, tzinfo=UTC)
    lines = [poll_line(t0 + timedelta(minutes=i), 0.5) for i in range(10)]
    lines[4] = '{"kind":"poll","received_at":"2026-11-12T06:04'                    # complete line, broken JSON
    lines.append(poll_line(t0 + timedelta(hours=10), 0.5))                         # in the future of the reader clock
    lines.append(poll_line(t0 + timedelta(minutes=9), 0.5))                        # duplicate
    lines.append(json.dumps({'kind': 'poll', 'received_at': (t0 + timedelta(minutes=10)).isoformat(), 'markets': [{'id': 'M', 'prices': [1.7, 0]}]}))
    (tmp_path / 'gamma_20261112.jsonl').write_text('\n'.join(lines) + '\n')
    r = gamma_mod.GammaReader(tmp_path, clock=lambda: t0 + timedelta(minutes=30))
    assert r.refresh() == 10                                                       # 9 good polls + the bad-probability poll
    assert r.counts['quarantined'] == 2 and r.counts['duplicate_or_older'] == 1 and r.counts['invalid_probability'] == 1
    assert [q['reason'].split(':')[0] for q in r.quarantine] == ['JSONDecodeError', 'ValueError']
    assert 'RECEIVED_AT_IN_FUTURE' in r.quarantine[1]['reason'] and r.quarantine[0]['after'] == (t0 + timedelta(minutes=3)).isoformat()
    now = t0 + timedelta(minutes=9, seconds=5)
    assert r.latest('M', now)['t'] == t0 + timedelta(minutes=9)                    # reading went on after the bad line
    assert r.change('M', now, 5) is None                                           # 06:04 -> 06:09 window contains the bad line
    assert r.change('M', t0 + timedelta(minutes=2, seconds=5), 2) is not None       # windows before it are complete
    with (tmp_path / 'gamma_20261112.jsonl').open('a') as f:
        f.write(poll_line(t0 + timedelta(minutes=11), 0.5) + '\n')
    assert r.refresh() == 1                                                        # the reader is not stuck


def test_quarantine_before_any_good_line_does_not_poison_later_windows(tmp_path):
    t0 = datetime(2026, 11, 12, 6, 0, 2, tzinfo=UTC)
    (tmp_path / 'gamma_20261112.jsonl').write_text('not json\n' + '\n'.join(poll_line(t0 + timedelta(minutes=i), 0.5 + i / 100) for i in range(8)) + '\n')
    r = gamma_mod.GammaReader(tmp_path, clock=lambda: t0 + timedelta(hours=1))
    r.refresh()
    assert r.counts['quarantined'] == 1 and r.change('M', t0 + timedelta(minutes=7, seconds=5), 5)['delta'] > 0
