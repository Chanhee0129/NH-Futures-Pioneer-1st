"""2026-11-13 pre-contest fixes: the H3 recorder check fails closed, and Claude PARTIAL answers no longer burn the call budget."""
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
import json
import shutil
import subprocess
import sys

import pytest

from week03.competition.common import read_jsonl
from week03.competition.event import runner as er, transmission as tm
from week03.competition.research import gamma_collector as gc
from .fakes import Clock

UTC = timezone.utc
NOW = datetime(2026, 11, 13, 5, 0, tzinfo=UTC)
PS1 = Path(__file__).resolve().parents[1] / 'scripts' / 'competition_day.ps1'
REPO = Path(__file__).resolve().parents[3]


def status(folder, **body):
    folder.mkdir(parents=True, exist_ok=True)
    (folder / 'status.json').write_text(json.dumps(body), encoding='utf-8')


# ---- recorder freshness (fail closed) ------------------------------------------------------------
@pytest.mark.parametrize('setup, reason', [
    (lambda f: None, 'STATUS_MISSING'),
    (lambda f: (f.mkdir(parents=True, exist_ok=True), (f / 'status.json').write_text('{"last_ok": "2026-', encoding='utf-8')), 'STATUS_UNREADABLE'),
    (lambda f: status(f, last_ok=None), 'LAST_OK_MISSING'),
    (lambda f: status(f, polls=3), 'LAST_OK_MISSING'),
    (lambda f: status(f, last_ok='yesterday'), 'LAST_OK_UNPARSABLE'),
    (lambda f: status(f, last_ok='2026-11-13T04:59:30'), 'LAST_OK_WITHOUT_TIMEZONE'),
    (lambda f: status(f, last_ok=(NOW + timedelta(seconds=60)).isoformat()), 'LAST_OK_IN_FUTURE'),
    (lambda f: status(f, last_ok=(NOW - timedelta(seconds=181)).isoformat()), 'STALE'),
    (lambda f: status(f, last_ok=(NOW - timedelta(hours=7)).isoformat()), 'STALE'),       # the 2026-11-13 02:53 stop
])
def test_recorder_check_fails_closed(tmp_path, setup, reason):
    setup(tmp_path / 'g')
    r = gc.freshness(tmp_path / 'g', 180, NOW)
    assert r['ok'] is False and r['reason'] == reason


def test_recorder_check_passes_a_fresh_poll(tmp_path):
    for age in (0, 59.9, 180):
        status(tmp_path, last_ok=(NOW - timedelta(seconds=age)).isoformat(), pid=1, errors=0)
        r = gc.freshness(tmp_path, 180, NOW)
        assert r['ok'] is True and r['reason'] == 'FRESH' and r['age_seconds'] == pytest.approx(age, abs=0.1)
    status(tmp_path, last_ok=(NOW + timedelta(seconds=3)).isoformat())        # small clock skew is tolerated
    assert gc.freshness(tmp_path, 180, NOW)['ok'] is True


def test_check_command_exit_codes(tmp_path, capsys):
    assert gc.main(['check', '--out', str(tmp_path / 'missing'), '--max-age', '180']) == 3
    status(tmp_path, last_ok=datetime.now(UTC).isoformat())
    assert gc.main(['check', '--out', str(tmp_path), '--max-age', '180']) == 0
    status(tmp_path, last_ok=(datetime.now(UTC) - timedelta(seconds=600)).isoformat())
    assert gc.main(['check', '--out', str(tmp_path), '--max-age', '180']) == 3
    assert json.loads(capsys.readouterr().out.strip().splitlines()[-1])['reason'] == 'STALE'


def test_competition_script_uses_the_exit_code_not_an_int_cast():
    text = PS1.read_text(encoding='utf-8')
    assert 'gamma_collector check --max-age 180' in text and '$recorderExit -ne 0' in text
    assert '[int]$status' not in text and "d['last_ok']" not in text


@pytest.mark.skipif(shutil.which('powershell') is None, reason='Windows PowerShell not available')
def test_competition_script_check_block_really_throws_in_powershell(tmp_path):
    """Runs the script's own check lines (pointed at a temp folder) in Windows PowerShell 5.1."""
    lines = PS1.read_text(encoding='utf-8').splitlines()
    start = next(i for i, l in enumerate(lines) if 'gamma_collector check --max-age 180' in l)
    block = '\n'.join(lines[start:start + 3]).replace('--max-age 180', '--max-age 180 --out "%s"' % (tmp_path / 'g'))
    script = tmp_path / 'probe.ps1'

    def run():
        script.write_text("$ErrorActionPreference = 'Stop'\n$py = '%s'\n%s\nWrite-Output 'H3_ALLOWED'\n" % (sys.executable, block), encoding='utf-8')
        return subprocess.run(['powershell', '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', str(script)], cwd=REPO,
                              capture_output=True, text=True, timeout=120)
    missing = run()
    assert missing.returncode != 0 and 'H3_ALLOWED' not in missing.stdout and 'not fresh' in (missing.stdout + missing.stderr)
    (tmp_path / 'g').mkdir()
    (tmp_path / 'g' / 'status.json').write_text('{"last_ok": null}', encoding='utf-8')
    assert 'H3_ALLOWED' not in run().stdout
    status(tmp_path / 'g', last_ok=datetime.now(UTC).isoformat())
    fresh = run()
    assert fresh.returncode == 0 and 'H3_ALLOWED' in fresh.stdout


# ---- Claude transmission: cache, retry, budget ---------------------------------------------------------
def view(asset='MGC', **over):
    v = {'asset': asset, 'relevance': 'DIRECT', 'direction': 'SHORT', 'transmission_clear': True, 'thesis': 't', 'counter_thesis': 'c',
         'supporting_evidence': [{'evidence_id': 'market:question', 'statement': 's'}], 'uncertainty': 'MEDIUM', 'validity_window_minutes': 120}
    v.update(over)
    return v


class Transport:
    model_version = 'fake'

    def __init__(self, views=None, fail=False, market=None):
        self.views, self.fail, self.market, self.calls = views, fail, market, 0

    def complete(self, stage, system, payload, model, *, timeout=None):
        self.calls += 1
        if self.fail:
            raise TimeoutError('provider down')
        views = self.views if self.views is not None else [view(a) for a in payload['assets_requested']]
        return {'market_id': self.market or payload['market_id'], 'as_of': payload['as_of'], 'views': [dict(v) for v in views]}


def drive(analyst, clock, market, assets, minutes, step=60):
    """The runner asks every loop; run any queued job synchronously. Returns the request statuses."""
    seen = []
    for _ in range(int(minutes * 60 / step)):
        s = analyst.request(market, {'question': 'q'}, {'p': .5}, assets)
        seen.append(s)
        if s == 'QUEUED':
            job = analyst.jobs.get_nowait()
            analyst.run_one(*job)
        clock.advance(step)
    return seen


def test_partial_answer_is_cached_until_it_expires_like_the_11_12_live_run():
    """11/12: market 2696747 (MGC + MCL, MGC always INDIRECT) took 43 of 60 calls. Now one call per validity window."""
    clock = Clock()
    t = Transport(views=[view('MGC', relevance='INDIRECT'), view('MCL', validity_window_minutes=60)])
    a = tm.TransmissionAnalyst(t, clock=clock, start=False, max_calls=60)
    seen = drive(a, clock, '2696747', ['MGC', 'MCL'], minutes=68)
    assert t.calls == 2 and seen.count('QUEUED') == 2                          # t=0 and after the 60-minute MCL view expired
    assert a.status['2696747'] == 'PARTIAL'
    assert a.view('2696747', 'MGC', clock())[1] == 'LLM_RELEVANCE_INDIRECT'
    assert a.view('2696747', 'MCL', clock())[0]['direction'] == 'SHORT'


def test_incomplete_answer_backs_off_then_stops_retrying():
    clock = Clock()
    t = Transport(views=[view('MGC')])                                        # MCL requested but never answered
    a = tm.TransmissionAnalyst(t, clock=clock, start=False)
    seen = drive(a, clock, 'M1', ['MGC', 'MCL'], minutes=120)
    assert t.calls == 3                                                        # t=0, +10 min, +30 min, then the limit
    assert 'RETRY_BACKOFF' in seen and seen[-1] == 'RETRY_LIMIT'
    assert a.usage()['retry_limited_markets'] == ['M1']
    assert a.view('M1', 'MGC', clock())[0] is not None and a.view('M1', 'MCL', clock())[1] == 'LLM_VIEW_MISSING'


def test_failed_calls_back_off_instead_of_retrying_every_minute():
    clock = Clock()
    t = Transport(fail=True)
    a = tm.TransmissionAnalyst(t, clock=clock, start=False)
    drive(a, clock, 'M2', ['MGC'], minutes=180)
    assert t.calls == 3 and a.failures == 3 and a.view('M2', 'MGC', clock()) == (None, 'LLM_FAILED')


def test_answer_about_another_market_is_never_usable():
    clock = Clock()
    a = tm.TransmissionAnalyst(Transport(market='OTHER'), clock=clock, start=False)
    row = a.run_one('M3', {'question': 'q'}, {'p': .5}, ['MGC'])
    assert row['usable_assets'] == [] and 'MARKET_ID_MISMATCH' in row['problems']
    assert a.view('M3', 'MGC', clock())[1] == 'LLM_MARKET_ID_MISMATCH'
    assert a.retry['M3']['attempts'] == 1


def test_budget_exhaustion_is_recorded_once_and_cached_views_still_serve():
    clock = Clock()
    a = tm.TransmissionAnalyst(Transport(), clock=clock, start=False, max_calls=2)
    for m in ('A', 'B'):
        drive(a, clock, m, ['MGC'], minutes=1)
    assert a.request('C', {'question': 'q'}, None, ['MGC']) == 'CALL_BUDGET_EXHAUSTED'
    first = a.budget_exhausted_at
    clock.advance(60)
    assert a.request('D', {'question': 'q'}, None, ['MGC']) == 'CALL_BUDGET_EXHAUSTED' and a.budget_exhausted_at == first
    assert a.request('A', {'question': 'q'}, None, ['MGC']) == 'CACHED'
    u = a.usage()
    assert u['calls'] == 2 and u['max_calls'] == 2 and u['budget_exhausted_at'] == first.isoformat()


def test_runner_logs_budget_exhaustion_once_per_market(tmp_path):
    clock = Clock()
    a = tm.TransmissionAnalyst(Transport(), clock=clock, start=False, max_calls=0)
    reader = SimpleNamespace(markets={'A': {'roots': ['MGC']}, 'B': {'roots': ['MGC', 'MCL']}}, latest=lambda m, now: None)
    fake = SimpleNamespace(clock=clock, reader=reader, analyst=a, insts={'MGC': {}}, dir=tmp_path, logged_request_states=set())
    for _ in range(5):
        er.Run.request_views(fake)
        clock.advance(60)
    rows = read_jsonl(tmp_path / 'transmission.jsonl')
    assert [(r['kind'], r['market_id']) for r in rows] == [('call_budget_exhausted', 'A'), ('call_budget_exhausted', 'B')]
