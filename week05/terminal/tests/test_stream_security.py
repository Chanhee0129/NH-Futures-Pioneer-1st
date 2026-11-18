"""Event stream reliability (sequence, de-dup, resume, restart) and the security boundary."""
import hashlib
import json
import re
import socket
import threading
import time
from datetime import timedelta
from pathlib import Path

import httpx
import pytest
import uvicorn
from fastapi.testclient import TestClient

from week05.terminal.backend.app import create_app
from week05.terminal.backend.bus import EventBus
from week05.terminal.backend.config import TERMINAL_DIR, LiveRoot
from week05.terminal.tests.conftest import TOKEN, get
from week05.terminal.tests.fixtures import append_live

GET_ROUTES = ['/api/status', '/api/system/health', '/api/instruments', '/api/market/snapshot', '/api/market/candles',
              '/api/events', '/api/strategies', '/api/signals', '/api/theses', '/api/theses/TH-UKCPI-2026-10',
              '/api/decisions', '/api/orders', '/api/fills', '/api/positions', '/api/pnl', '/api/risk/events',
              '/api/replay', '/api/research/summary', '/api/evidence', '/api/evidence?thesis_id=TH-UKCPI-2026-10']


# ---------------------------------------------------------------- event bus
def test_sequence_is_monotonic_and_uid_publishing_is_idempotent(tmp_path):
    bus = EventBus(tmp_path / 'b.sqlite')
    a = bus.publish('llm_decision', {'n': 1}, uid='dec:1')
    b = bus.publish('llm_decision', {'n': 1}, uid='dec:1')
    c = bus.publish('market_tick', {'n': 2})
    assert a['seq'] == 1 and b is None and c['seq'] == 2 and bus.deduplicated == 1
    with pytest.raises(ValueError):
        bus.publish('place_order', {})


def test_resume_from_cursor_returns_only_missed_events(tmp_path):
    bus = EventBus(tmp_path / 'b.sqlite')
    for i in range(10):
        bus.publish('market_tick', {'i': i}, instrument='6BZ26' if i % 2 else 'M6BZ26')
    events, resync, scanned = bus.since(6)
    assert [e['seq'] for e in events] == [7, 8, 9, 10] and resync is False and scanned == 10
    only, _, scanned = bus.since(0, channels={'llm_decision'})
    assert only == [] and scanned == 10  # filtered-out events still advance the cursor
    sym, _, _ = bus.since(0, instrument='6BZ26')
    assert [e['payload']['i'] for e in sym] == [1, 3, 5, 7, 9]


def test_cursor_outside_retention_forces_resync(tmp_path):
    bus = EventBus(tmp_path / 'b.sqlite', ring_size=5)
    for i in range(30):
        bus.publish('market_tick', {'i': i})
    bus.db.execute('DELETE FROM stream_events WHERE seq <= 20')
    bus.db.commit()
    assert bus.since(3)[1] is True          # gap: client must reload the REST snapshot
    assert bus.since(999)[1] is True        # cursor from another store generation
    events, resync, _ = bus.since(22)
    assert resync is False and [e['seq'] for e in events] == list(range(23, 31))


def test_store_survives_restart_and_does_not_republish(scene, tmp_path):
    def boot():
        return create_app(live_root=LiveRoot(scene['root'], 'SAMPLE_FIXTURE'), token=TOKEN,
                          db_path=tmp_path / 'events.sqlite', start_poller=False, sample_mode=True)
    with TestClient(boot()) as c1:
        first = c1.app.state.bus.seq
        entity = [e for e in c1.app.state.bus.ring if e['uid']]
        assert first > 0 and entity
    with TestClient(boot()) as c2:
        bus = c2.app.state.bus
        assert bus.deduplicated >= len(entity)                       # every entity event recognised as already stored
        assert [e for e in bus.ring if e['uid']] == entity           # history restored from disk, unchanged
        assert all(e['channel'] == 'system_health' for e in bus.ring if e['seq'] > first)
        headers = {'x-terminal-token': TOKEN}
        assert len(c2.get('/api/decisions', headers=headers).json()['data']) == 6


@pytest.fixture()
def app(scene, tmp_path):
    # real HTTP tests need the background poller that tails the engine files
    return create_app(live_root=LiveRoot(scene['root'], 'SAMPLE_FIXTURE'), token=TOKEN,
                      db_path=tmp_path / 'events.sqlite', start_poller=True, sample_mode=True)


@pytest.fixture()
def http_server(app):
    sock = socket.socket()
    sock.bind(('127.0.0.1', 0))
    port = sock.getsockname()[1]
    sock.close()
    import week05.terminal.backend.app as appmod
    appmod.ALLOWED_HOSTS.add(f'127.0.0.1:{port}')
    server = uvicorn.Server(uvicorn.Config(app, host='127.0.0.1', port=port, log_level='error'))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    for _ in range(100):
        if server.started:
            break
        time.sleep(0.05)
    yield f'http://127.0.0.1:{port}'
    server.should_exit = True
    thread.join(timeout=5)
    appmod.ALLOWED_HOSTS.discard(f'127.0.0.1:{port}')


def read_events(base, scene, cursor=None, last_event_id=None, want=1, feed=True):
    headers = {'x-terminal-token': TOKEN}
    if last_event_id is not None:
        headers['last-event-id'] = str(last_event_id)
    url = f'{base}/api/stream?channels=market_tick' + (f'&cursor={cursor}' if cursor is not None else '')
    got, hello = [], None
    with httpx.stream('GET', url, headers=headers, timeout=10) as r:
        assert r.status_code == 200 and r.headers['content-type'].startswith('text/event-stream')
        name = None
        for line in r.iter_lines():
            if line.startswith('event: '):
                name = line[7:]
            elif line.startswith('data: '):
                data = json.loads(line[6:])
                if name == 'hello':
                    hello = data
                    if feed:
                        scene['at'] += timedelta(seconds=30)
                        append_live(scene, scene['at'] - timedelta(seconds=30), scene['at'])
                elif name == 'market_tick':
                    got.append(data)
                    if len(got) >= want:
                        break
    return hello, got


def test_sse_delivers_live_events_and_resumes_with_last_event_id(http_server, scene, app):
    hello, first = read_events(http_server, scene, want=2)
    assert hello['cursor'] == hello['seq'] and len(first) == 2
    assert first[0]['seq'] < first[1]['seq'] and first[0]['payload']['instrument'] in ('6BZ26', 'M6BZ26')
    # the client "disconnects"; more ticks arrive while it is away
    scene['at'] += timedelta(seconds=30)
    append_live(scene, scene['at'] - timedelta(seconds=30), scene['at'])
    time.sleep(1.2)
    missed_until = app.state.bus.seq
    assert missed_until > first[-1]['seq']
    _, resumed = read_events(http_server, scene, last_event_id=first[0]['seq'], want=1, feed=False)
    assert resumed[0]['seq'] == first[1]['seq']        # resumes exactly after the last id it saw: no gap, no repeat
    _, replayed = read_events(http_server, scene, cursor=first[-1]['seq'], want=1, feed=False)
    assert first[-1]['seq'] < replayed[0]['seq'] <= missed_until  # events missed during the outage are replayed


def test_sse_requires_token_and_rejects_unknown_channel(http_server):
    assert httpx.get(f'{http_server}/api/stream').status_code == 401
    r = httpx.get(f'{http_server}/api/stream?channels=orders_write', headers={'x-terminal-token': TOKEN})
    assert r.status_code == 400


# ---------------------------------------------------------------- security
def test_unauthenticated_access_is_blocked(app):
    with TestClient(app) as anon:
        assert anon.get('/api/health').json() == {'ok': True}      # liveness only, no data
        for route in GET_ROUTES + ['/api/stream']:
            assert anon.get(route).status_code == 401, route
            assert anon.get(route, headers={'x-terminal-token': 'wrong'}).status_code == 401, route
            assert anon.get(route, headers={'x-terminal-token': TOKEN + 'x'}).status_code == 401, route


def test_api_is_read_only(client):
    for route in GET_ROUTES + ['/api/orders/new', '/api/stream']:
        for method in ('post', 'put', 'patch', 'delete'):
            r = getattr(client, method)(route.split('?')[0])
            assert r.status_code == 405 and r.json()['error'] == 'READ_ONLY_TERMINAL', (method, route)


def test_foreign_host_header_is_rejected(client):
    assert client.get('/api/status', headers={'host': 'evil.example.com'}).status_code == 403
    assert client.get('/api/status', headers={'host': '127.0.0.1:9999'}).status_code == 403


def test_responses_carry_no_token_or_account_secret(client):
    secret = re.compile(r'ac_no|acnt_no|account_no|app_?key|app_?secret|appsecret|access_token|authorization|password|x-terminal-token', re.I)
    for route in GET_ROUTES:
        text = client.get(route).text
        assert TOKEN not in text, route
        assert not secret.search(text), (route, secret.search(text).group(0))


def test_reading_never_modifies_engine_files(client, scene):
    def digest():
        h = hashlib.sha256()
        for p in sorted(Path(scene['root']).rglob('*')):
            if p.is_file():
                h.update(p.name.encode() + p.read_bytes())
        return h.hexdigest()
    before = digest()
    for _ in range(3):                      # several "tabs" loading every screen
        for route in GET_ROUTES:
            assert client.get(route).status_code == 200
        client.app.state.src.poll()
    assert digest() == before
    assert len(get(client, '/api/orders')['data']['orders']) == 3  # reads and refreshes create no orders


def test_backend_has_no_order_or_network_capability():
    forbidden = re.compile(r'\bimport (requests|httpx|aiohttp|websockets?|urllib)|from (requests|httpx|aiohttp|websockets?|urllib)'
                           r'|week05\.execution|week05\.llm|NHBroker|DemoClient|os\.kill|\.submit\(|place_order')
    for path in (TERMINAL_DIR / 'backend').glob('*.py'):
        src = path.read_text(encoding='utf-8')
        code = '\n'.join(l for l in src.splitlines() if not l.lstrip().startswith(('#', '"""')) and 'os.kill(pid, 0)' not in l)
        m = forbidden.search(code)
        assert not m, f'{path.name}: {m.group(0)}'
        if path.name != 'config.py':
            assert 'subprocess' not in code, path.name
    assert 'mode=ro' not in (TERMINAL_DIR / 'backend' / 'live.py').read_text(encoding='utf-8')  # journal is copied, never opened


def test_browser_code_never_sees_the_token():
    frontend = TERMINAL_DIR / 'frontend'
    route = (frontend / 'app' / 'api' / '[...path]' / 'route.ts').read_text(encoding='utf-8')
    assert re.findall(r'export async function (\w+)', route) == ['GET']
    assert "'x-terminal-token'" in route and 'NEXT_PUBLIC' not in route
    for path in list(frontend.glob('app/**/*.tsx')) + list(frontend.glob('components/*.tsx')) + list(frontend.glob('lib/*.ts')):
        text = path.read_text(encoding='utf-8')
        assert 'THESIS_TERMINAL_TOKEN' not in text and 'x-terminal-token' not in text and '.runtime' not in text, path.name
        assert not re.search(r"method:\s*'(POST|PUT|PATCH|DELETE)'", text), path.name
