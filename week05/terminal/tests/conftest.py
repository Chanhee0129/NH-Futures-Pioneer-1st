import warnings
from datetime import datetime, timezone

import pytest

warnings.filterwarnings('ignore', category=DeprecationWarning)

from fastapi.testclient import TestClient  # noqa: E402

from week05.terminal.backend.app import create_app  # noqa: E402
from week05.terminal.backend.config import LiveRoot  # noqa: E402
from week05.terminal.tests.fixtures import build_fixture  # noqa: E402

TOKEN = 'test-token-0123456789'
AT = datetime(2026, 11, 18, 7, 25, 0, tzinfo=timezone.utc)  # Wed 16:25 KST, CME FX session open


@pytest.fixture()
def scene(tmp_path, monkeypatch):
    monkeypatch.setenv('THESIS_RUNTIME_DIR', str(tmp_path / 'rt'))
    import week05.terminal.backend.config as config
    import week05.terminal.backend.live as live
    monkeypatch.setattr(config, 'RUNTIME_DIR', tmp_path / 'rt')
    monkeypatch.setattr(live, 'RUNTIME_DIR', tmp_path / 'rt')
    return build_fixture(tmp_path / 'live_cpi', at=AT)


@pytest.fixture()
def app(scene, tmp_path):
    app = create_app(live_root=LiveRoot(scene['root'], 'SAMPLE_FIXTURE'), token=TOKEN,
                     db_path=tmp_path / 'events.sqlite', start_poller=False, sample_mode=True)
    app.state.src.clock = lambda: AT  # the fixture's "now"
    return app


@pytest.fixture()
def client(app):
    with TestClient(app, headers={'x-terminal-token': TOKEN}) as c:
        c.app = app
        yield c


def get(client, path):
    r = client.get(path)
    assert r.status_code == 200, (path, r.status_code, r.text[:300])
    body = r.json()
    for key in ('status', 'source', 'as_of', 'data'):
        assert key in body, f'{path}: envelope lacks {key}'
    return body
