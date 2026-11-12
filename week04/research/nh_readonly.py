"""Read-only NH domestic DEMO market-data client for research.

Only the listed market-data paths can be called; there is no order, cancel or account
mutation path in this module. Responses are returned as parsed JSON; error bodies are
never kept (they may echo credentials).
"""
from __future__ import annotations

import json
from pathlib import Path
import sys
import time
from urllib import error, request

WEEK04 = Path(__file__).resolve().parents[1]
ENGINE = WEEK04 / "Opportunity Engine"
if str(ENGINE) not in sys.path:
    sys.path.insert(0, str(ENGINE))

from opportunity.environment import load_live_environment  # noqa: E402
from opportunity.nh_websocket import DEMO_HTTP, DemoSessionProvider  # noqa: E402

READ_ONLY_PATHS = frozenset({
    "/trade/v1/domestic/product-detail",
    "/trade/v1/domestic/price-all-futures",
    "/trade/v1/domestic/price",
    "/trade/v1/domestic/price-bid",
    "/trade/v1/domestic/chart-minute",
    "/trade/v1/domestic/chart-daily",
})


class ReadOnlyError(RuntimeError):
    def __init__(self, category, status=None):
        super().__init__(category)
        self.category, self.http_status = category, status


class NHReadOnly:
    def __init__(self, env_file=None, *, timeout=20.0, min_interval=0.35):
        credentials = load_live_environment(WEEK04 / ".env", env_file=env_file)
        if str(credentials.get("NH_ENV", "DEMO")).strip().upper() != "DEMO":
            raise ReadOnlyError("demo_environment_required")
        self._token = DemoSessionProvider(environ=credentials).get_access_token()
        self.timeout, self.min_interval, self._last, self.requests = timeout, min_interval, 0.0, 0

    def call(self, path, body):
        if path not in READ_ONLY_PATHS or not isinstance(body, dict):
            raise ReadOnlyError("request_not_allowed")
        wait = self.min_interval - (time.monotonic() - self._last)
        if wait > 0:
            time.sleep(wait)
        self._last = time.monotonic()
        self.requests += 1
        req = request.Request(DEMO_HTTP + path, data=json.dumps(body).encode("utf-8"), method="POST",
                              headers={"Accept": "application/json", "Content-Type": "application/json",
                                       "Authorization": "Bearer " + self._token})
        try:
            with request.urlopen(req, timeout=self.timeout) as response:
                raw = response.read(8 * 1024 * 1024)
        except error.HTTPError as exc:
            status = exc.code
            exc.close()
            raise ReadOnlyError("http_error", status) from None
        except (error.URLError, TimeoutError, OSError):
            raise ReadOnlyError("transport_error") from None
        try:
            return json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeError):
            raise ReadOnlyError("invalid_json") from None

    def rows(self, path, body):
        response = self.call(path, body)
        rows = response.get("Occurs1") if isinstance(response, dict) else None
        return rows if isinstance(rows, list) else []
