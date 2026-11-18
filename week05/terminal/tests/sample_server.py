"""SAMPLE DATA backend for E2E tests: python -m week05.terminal.tests.sample_server

Builds a synthetic engine directory in a temp folder, keeps appending sample ticks so the
stream is alive, and serves it with sample_mode=True (every screen shows the SAMPLE DATA banner).
"""
import os
import tempfile
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import uvicorn

from week05.terminal.backend.app import create_app
from week05.terminal.backend.config import BACKEND_HOST, BACKEND_PORT, LiveRoot
from week05.terminal.tests.fixtures import append_live, build_fixture


def main():
    root = Path(tempfile.mkdtemp(prefix='thesis-sample-'))
    scene = build_fixture(root / 'live_cpi')

    def feeder():
        last = scene['at']
        while True:
            time.sleep(1.0)
            now = datetime.now(timezone.utc).replace(microsecond=0)
            if now - last >= timedelta(seconds=5):
                append_live(scene, last, now)
                last = now

    threading.Thread(target=feeder, daemon=True).start()
    app = create_app(live_root=LiveRoot(scene['root'], 'SAMPLE_FIXTURE'), db_path=root / 'events.sqlite',
                     token=os.environ.get('THESIS_TERMINAL_TOKEN'), sample_mode=True)
    uvicorn.run(app, host=BACKEND_HOST, port=BACKEND_PORT, log_level='warning', access_log=False)


if __name__ == '__main__':
    main()
