"""Read-only overseas DEMO transport using Week03's fixed-host HTTP adapter.

The legacy MCL order method and historical one-unit MES proof do not authorize
two-leg index orders. This client rejects every order/cancel endpoint.
"""
from datetime import datetime, timezone
import re
import time

from week03.archive.src.execution.nh_demo import NHBrokerDemo, READ_NAMES, quantity
from week03.archive.src.instruments import SPECS

UTC = timezone.utc
EXTENDED_READ_NAMES = READ_NAMES | {"chart-daily", "order-error"}


class OverseasError(ValueError):
    pass


class ReadClient(NHBrokerDemo):
    def __init__(self, *, credentials_path=None, wire=None, clock=None, audit=None):
        super().__init__(enable_demo_orders=False, environment="DEMO", credentials_path=credentials_path,
                         contract={"nh_symbol": "MESZ26", **SPECS["MES"]}, wire=wire)
        self.clock = clock or (lambda: datetime.now(UTC))
        self.audit = audit
        self.authentication = {"environment": "DEMO", "credential_scope": "paper.overseas",
                               "token_obtained": False}
        self.calls = 0

    def _call(self, name, payload):
        if name not in EXTENDED_READ_NAMES | {"token", "price"}:
            raise OverseasError("read_only_endpoint_required")
        if name != "token" and not self._token:
            raise OverseasError("authentication_required")
        wait = 0.4-(time.monotonic()-self._last_call)
        if wait > 0:
            self.sleep(wait)
        self._last_call = time.monotonic()
        path = "/auth-service/v1/token" if name == "token" else "/trade/v1/overseas/"+name
        self.last_sent = self.clock().isoformat()
        record = {"api": name, "sent_at": self.last_sent, "orders_sent": 0}
        self.calls += 1
        try:
            status, body = self._wire(path, payload, self._token)
            self.last_received = self.clock()
            record.update(received_at=self.last_received.isoformat(), http_status=status)
            if not isinstance(body, dict):
                raise OverseasError("invalid_response_shape")
            codes = {k: str(body[k]).strip() for k in ("errorCode", "msg_cd", "err_cd")
                     if body.get(k) is not None}
            if any(c and not re.fullmatch(r"[A-Za-z0-9_-]{1,24}", c) for c in codes.values()):
                raise OverseasError("invalid_response_code")
            record["codes"] = codes
            failed = any(c not in ("", "EGW002") and not (c.isdigit() and int(c) == 0) for c in codes.values())
            if status != 200 or failed:
                raise OverseasError("overseas_api_rejected")
            record["status"] = "OK"
            return body
        except Exception as exc:
            record.update(status="FAILED", error_type=type(exc).__name__)
            if isinstance(exc, OverseasError):
                raise
            raise OverseasError("overseas_transport_failed") from None
        finally:
            from week04.trading.riskcollector.store import redact
            record = redact(record, self._secrets)
            self.last_diagnostic = record
            if self.audit:
                self.audit(record)

    def connect(self):
        body = self._call("token", {"grant_type": "client_credentials", "appkey": self._key, "appsecret": self._secret})
        token = body.get("access_token")
        if (not isinstance(token, str) or not token or any(c.isspace() for c in token)
                or str(body.get("token_type", "")).lower() != "bearer"
                or ("scopes" in body and body["scopes"] != "S")):
            raise OverseasError("overseas_demo_token_unverified")
        self._token = token
        self._secrets.append(token)
        self.authentication.update(token_obtained=True, bearer_confirmed=True,
                                   demo_scope_confirmed=body.get("scopes") == "S",
                                   expires_in=body.get("expires_in") if isinstance(body.get("expires_in"), (int,float)) else None)

    def read(self, name, payload):
        if name == "token":
            raise OverseasError("use_connect_for_token")
        return self._call(name, payload)

    def rows(self, name, payload):
        result, seen = [], set()
        for _ in range(20):
            body = self.read(name, payload)
            count = quantity(body.get("nrec"))
            rows = body.get("Occurs1", [] if count == 0 else None)
            if not isinstance(rows, list) or count != len(rows) or any(not isinstance(r, dict) for r in rows):
                raise OverseasError("incomplete_snapshot")
            result.extend(rows)
            cursor = str(body.get("nxt_key") or "").strip()
            if not cursor or set(cursor) <= {"0"}:
                return result
            if cursor in seen:
                raise OverseasError("pagination_cycle")
            seen.add(cursor)
            payload = {**payload, "nxt_key": cursor}
        raise OverseasError("pagination_limit")

    def chart(self, code, start, end, count=300):
        return self.read("chart-minute", {"exch_cd": "FCME", "sym": code,
            "inq_strt_dt": start.strftime("%Y%m%d"), "inq_ed_dt": end.strftime("%Y%m%d"),
            "strt_tm": "000000", "ed_tm": "235959", "req_qty": str(count),
            "dcnt": "1", "cidx_yn": "0", "nxt_key": "99999999"})
