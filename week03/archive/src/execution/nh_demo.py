"""NH overseas DEMO transport: fixed host, one MCL contract, no order retries.

Request fields: official NH SDK docs/API.md. Response fields: local overseas
reference, checked against the actual response by the round-trip verifier.
Historical MES fake-wire tests remain supported; network index orders are disabled.
"""
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
import hashlib
import json
import os
from pathlib import Path
import re
import time
from urllib import request, parse, error
import yaml
from .ledger import ExecutionError
from ..instruments import SPECS

DEMO_HOST = 'https://apidemo.futures.co.kr'
SYMBOL = 'MESZ26'
READ_NAMES = frozenset({'deposit', 'open-interest', 'order-history',
                        'orderable-quantity', 'bid-price', 'market-operations', 'chart-minute',
                        'product-detail', 'product-expiry'})
SENSITIVE = re.compile(r'app.?key|app.?secret|token|authorization|ac_no|account|cust|password|secret', re.I)


def now():
    return datetime.now(timezone.utc)


def number(value):
    try:
        result = Decimal(str(value).strip().replace(',', ''))
    except InvalidOperation:
        raise ExecutionError('invalid_broker_number') from None
    if not result.is_finite():
        raise ExecutionError('non_finite_broker_number')
    return result


def quantity(value):
    result = number(value)
    if result < 0 or result != int(result):
        raise ExecutionError('invalid_broker_quantity')
    return int(result)


def order_id(value):
    value = str(value or '').strip()
    if not value.isdigit() or int(value) <= 0:
        raise ExecutionError('invalid_broker_order_id')
    return str(int(value))


def safe_data(value, secrets=()):
    if isinstance(value, dict):
        return {k: '[REDACTED]' if SENSITIVE.search(str(k)) else safe_data(v, secrets)
                for k, v in value.items()}
    if isinstance(value, list):
        return [safe_data(v, secrets) for v in value]
    if isinstance(value, str):
        for secret in secrets:
            if secret:
                value = value.replace(secret, '[REDACTED]')
    return value


class Rejected(ExecutionError):
    """A definite broker business rejection; never interpreted as a fill."""


class UnknownOrder(ExecutionError):
    """The request may have reached the server. Query, never repeat the send."""


class NoRedirect(request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def validate_order(payload, symbol=SYMBOL):
    expected = {'qt_div_cd', 'sym', 'trd_div_cd', 'glb_ord_tp_cd', 'ord_qty',
                'ord_pric', 'stop_pric', 'org_ord_no'}
    if symbol not in ('MESZ26','MCLZ26') or set(payload) != expected or payload['sym'] != symbol:
        raise ExecutionError('only_configured_contract_allowed')
    if payload['ord_qty'] != '1' or payload['trd_div_cd'] not in ('1', '2'):
        raise ExecutionError('only_one_contract_allowed')
    if payload['glb_ord_tp_cd'] != '1' or payload['ord_pric'] != '0' or payload['stop_pric'] != '':
        raise ExecutionError('only_validation_market_orders_allowed')
    if payload['qt_div_cd'] == '1' and payload['org_ord_no'] == '0':
        return
    if payload['qt_div_cd'] == '3':
        order_id(payload['org_ord_no'])
        return
    raise ExecutionError('unsupported_demo_order_action')


class NHBrokerDemo:
    """Only paper.overseas credentials are used. No configurable destination URL."""
    def __init__(self, *, enable_demo_orders=False, environment='DEMO',
                 credentials_path=None, audit_path=None, wire=None, sleep=time.sleep, contract=None):
        if environment != 'DEMO':
            raise ExecutionError('real_account_orders_forbidden')
        contract = contract or {'nh_symbol':'MCLZ26', **SPECS['MCL']}
        self.symbol = contract.get('nh_symbol')
        root = next((s for s in ('MCL','MES') if self.symbol == s+'Z26'), None)
        if root is None or any(contract.get(k) != SPECS[root][k] for k in ('tick','tick_value','multiplier')):
            raise ExecutionError('unsupported_or_invalid_demo_contract')
        self.contract = dict(contract)
        self._legacy_test_wire = wire is not None
        path = Path(credentials_path or Path.home() / 'NHFutures/config/config.yaml')
        config = yaml.safe_load(path.read_text(encoding='utf-8-sig'))
        paper = config.get('paper') or {}
        if str(paper.get('base_url') or DEMO_HOST).rstrip('/') != DEMO_HOST:
            raise ExecutionError('demo_host_mismatch')
        selected = paper.get('overseas') or {}
        self._key = str(selected.get('app_key') or '').strip()
        self._secret = str(selected.get('app_secret') or '').strip()
        if not self._key or not self._secret:
            raise ExecutionError('overseas_demo_credentials_missing')
        self.identity = hashlib.sha256(self._key.encode()).hexdigest()
        self.enabled = enable_demo_orders is True
        self.audit_path = Path(audit_path) if audit_path else None
        self._wire = wire or self._http
        self.sleep = sleep
        self._token = None
        self._secrets = [self._key, self._secret]
        self._last_call = 0.0
        self.last_received = None
        self.last_sent = None

    def _http(self, path, payload, token):
        headers = {'Accept': 'application/json'}
        if path == '/auth-service/v1/token':
            body = parse.urlencode(payload).encode()
            headers['Content-Type'] = 'application/x-www-form-urlencoded'
        else:
            headers.update({'Content-Type': 'application/json', 'Authorization': 'Bearer ' + token})
            body = json.dumps(payload).encode()
        req = request.Request(DEMO_HOST + path, data=body, headers=headers, method='POST')
        try:
            response = request.build_opener(NoRedirect()).open(req, timeout=8)
        except error.HTTPError as exc:
            response = exc
        with response:
            data = response.read(2_000_001)
            if len(data) > 2_000_000:
                raise ExecutionError('response_too_large')
            return response.status, json.loads(data.decode('utf-8-sig'))

    def _log(self, value):
        if self.audit_path:
            self.audit_path.parent.mkdir(parents=True, exist_ok=True)
            with self.audit_path.open('a', encoding='utf-8', newline='\n') as f:
                f.write(json.dumps(safe_data(value, self._secrets), ensure_ascii=False) + '\n')
                f.flush()
                os.fsync(f.fileno())

    def _call(self, name, payload):
        if name not in READ_NAMES | {'token', 'order'}:
            raise ExecutionError('endpoint_not_allowlisted')
        if name == 'order':
            if not self.enabled:
                raise ExecutionError('explicit_demo_flag_required')
            if self.symbol != 'MCLZ26' and not self._legacy_test_wire:
                raise ExecutionError('legacy_index_orders_disabled')
            validate_order(payload, self.symbol)
        path = '/auth-service/v1/token' if name == 'token' else '/trade/v1/overseas/' + name
        wait = .4 - (time.monotonic() - self._last_call)
        if wait > 0:
            self.sleep(wait)
        sent = now().isoformat()
        self.last_sent = sent
        self._last_call = time.monotonic()
        try:
            status, body = self._wire(path, payload, self._token)
        except Exception as exc:
            self._log({'api': name, 'sent_at': sent, 'error_type': type(exc).__name__})
            raise (UnknownOrder if name == 'order' else ExecutionError)('transport_response_unknown') from None
        self.last_received = now()
        if isinstance(body, dict):
            for k, v in body.items():
                if SENSITIVE.search(k) and isinstance(v, str) and v:
                    self._secrets.append(v)
        self._log({'api': name, 'host': DEMO_HOST, 'request': payload,
                   'sent_at': sent, 'received_at': self.last_received.isoformat(),
                   'http_status': status, 'response': body})
        if not isinstance(body, dict):
            raise (UnknownOrder if name == 'order' else ExecutionError)('invalid_response_shape')
        codes = [str(body.get(k) or '').strip() for k in ('errorCode', 'msg_cd', 'err_cd')]
        failed = [c for c in codes if c not in ('', 'EGW002') and not (c.isdigit() and int(c) == 0)]
        if failed:
            # Gateway/backend errors do not prove the order was never accepted.
            business_code = str(body.get('err_cd') or '').strip()
            definite_business_error = business_code.isdigit() and int(business_code) != 0
            cls = UnknownOrder if name == 'order' and not definite_business_error else Rejected
            raise cls('broker_code:' + re.sub(r'[^a-zA-Z0-9_-]', '', failed[0])[:24])
        if not 200 <= status < 300:
            raise (UnknownOrder if name == 'order' else ExecutionError)('http_status:' + str(status))
        return body

    def connect(self):
        result = self._call('token', {'grant_type': 'client_credentials',
                                     'appkey': self._key, 'appsecret': self._secret})
        token = result.get('access_token')
        if not token or str(result.get('token_type') or 'Bearer').lower() != 'bearer':
            raise ExecutionError('demo_auth_failed')
        self._token = str(token)
        self._secrets.append(self._token)

    def read(self, name, payload):
        if name not in READ_NAMES:
            raise ExecutionError('not_a_read_endpoint')
        if not self._token:
            raise ExecutionError('authentication_required')
        for attempt in range(3):
            try:
                return self._call(name, payload)
            except Rejected as exc:
                if any(c in str(exc) for c in ('EGW018', 'EGW024', 'EGW052')) and attempt == 0:
                    self.connect()
                elif any(c in str(exc) for c in ('EGW020', 'EGW032', 'EGW033', 'EGW036', 'EGW037')) and attempt < 2:
                    self.sleep(attempt + 1)
                else:
                    raise
            except ExecutionError:
                if attempt == 2:
                    raise
                self.sleep(attempt + 1)
        raise ExecutionError('read_retries_exhausted')

    def rows(self, name, payload):
        result, seen = [], set()
        for _ in range(20):
            body = self.read(name, payload)
            n = quantity(body.get('nrec'))
            rows = body.get('Occurs1', [])
            if not isinstance(rows, list) or len(rows) != n or any(not isinstance(r, dict) for r in rows):
                raise ExecutionError('incomplete_broker_snapshot')
            result.extend(rows)
            key = str(body.get('nxt_key') or '').strip()
            if not key or set(key) <= {'0'}:
                return result
            if key in seen:
                raise ExecutionError('pagination_loop')
            seen.add(key)
            payload = {**payload, 'nxt_key': key}
        raise ExecutionError('pagination_limit')

    def orders(self, pending=False):
        return self.rows('order-history', {'nxt_key': '', 'inq_div': '3' if pending else '0',
                                           'prd_cd': '', 'trd_div_cd': '0'})

    def positions(self):
        return self.rows('open-interest', {'nxt_key': ''})

    def reader(self):
        return NHReadPort(self)

    def order(self, side, *, cancel_id=None):
        if side not in (1, -1) or isinstance(side, bool) or not self._token:
            raise ExecutionError('invalid_order_side_or_auth')
        body = self._call('order', {'qt_div_cd': '3' if cancel_id else '1', 'sym': self.symbol,
            'trd_div_cd': '1' if side == 1 else '2', 'glb_ord_tp_cd': '1', 'ord_qty': '1',
            'ord_pric': '0', 'stop_pric': '', 'org_ord_no': str(cancel_id or '0')})
        try:
            return order_id(body.get('ord_no'))
        except ExecutionError:
            raise UnknownOrder('ack_without_valid_order_number') from None


class NHReadPort:
    """Restricted method surface for feeds sharing the authenticated DEMO session."""
    enabled = False

    def __init__(self, api):
        self.__api = api

    @property
    def last_received(self):
        return self.__api.last_received

    def read(self, name, payload):
        return self.__api.read(name, payload)  # read() itself excludes the order endpoint
