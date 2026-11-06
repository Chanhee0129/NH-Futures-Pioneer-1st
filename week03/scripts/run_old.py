"""정치 기대 기반 MCL 실험. 이 파일 하나와 파이썬 표준 라이브러리만 필요하다.

기본 모드는 공개 확률 수집이다. --mode demo에서만 NH 해외 모의 주문을 낸다.
실전 서버, CLOB/과거 자료, VPN/프록시 설정은 사용하지 않는다.
선택적 llm_shadow.py는 기록을 읽는 별도 프로세스이며 주문 권한이 없다.
모든 명령어 시각은 한국시간이며 프로그램·컴퓨터가 켜져 있어야 동작한다.
"""
from __future__ import annotations

import argparse
from contextlib import contextmanager
import csv
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import getpass
import hashlib
import json
import math
import os
from pathlib import Path
import queue
import re
import threading
import time
from urllib import error, request
import uuid

"""Standalone NH overseas DEMO client fragment. No orders run on import."""
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
import gzip
import hashlib
import io
import json
import re
import socket
import time
from urllib import error, parse, request


NH_DEMO_HOST = "https://apidemo.futures.co.kr"
NH_SYMBOL = "MCLZ26"
NH_KST = timezone(timedelta(hours=9))
NH_UTC = timezone.utc
NH_READ_NAMES = frozenset({"deposit", "open-interest", "order-history",
    "orderable-quantity", "bid-price", "market-operations", "product-expiry"})


class BrokerError(Exception):
    def __init__(self, message, *, code=None):
        super().__init__(message)
        self.code = code


class BrokerRejected(BrokerError):
    """The broker returned a definite numeric business rejection."""


class OrderUnknown(BrokerError):
    """A write may have reached the broker. Reconcile; never send it again."""


def nh_decimal(value):
    try:
        result = Decimal(str(value).strip().replace(",", ""))
    except (InvalidOperation, ValueError):
        raise BrokerError("invalid_broker_number") from None
    if not result.is_finite():
        raise BrokerError("nonfinite_broker_number")
    return result


def nh_quantity(value):
    result = nh_decimal(value)
    if result < 0 or result != result.to_integral_value():
        raise BrokerError("invalid_broker_quantity")
    return int(result)


def nh_order_id(value):
    value = str(value or "").strip()
    if not value.isdigit() or int(value) <= 0:
        raise BrokerError("invalid_broker_order_number")
    return str(int(value))


def nh_at(value):
    if isinstance(value, datetime):
        result = value
    else:
        result = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    if result.tzinfo is None:
        raise BrokerError("timezone_required")
    return result.astimezone(NH_UTC)


def parse_fill(row, side, submitted_at, received_at):
    """Confirm exactly one unit; zero average can use the single-unit last fill.

    Missing/conflicting price or time does not erase the confirmed exposure.
    Those fields remain None so the caller can flatten rather than invent data.
    """
    if (side not in (-1, 1) or isinstance(side, bool)
            or str(row.get("occurs1_sym", "")).strip() != NH_SYMBOL
            or str(row.get("occurs1_trd_tp", "")).strip() != ("1" if side == 1 else "2")
            or nh_quantity(row.get("occurs1_ord_qty")) != 1):
        raise BrokerError("fill_order_identity_mismatch")
    filled = nh_quantity(row.get("occurs1_exec_qty"))
    remaining = nh_quantity(row.get("occurs1_ord_rem_qty"))
    if filled > 1 or remaining > 1 or filled + remaining > 1:
        raise BrokerError("inconsistent_one_contract_fill")
    if filled != 1 or remaining != 0:
        return None
    values = {}
    bad_price = False
    for label, field in (("average", "occurs1_ord_avg_pric"), ("last", "occurs1_exec_pric")):
        raw = row.get(field)
        if raw in (None, ""):
            values[label] = None
            continue
        try:
            value = nh_decimal(raw)
            if value == 0:
                values[label] = None
            elif value < 0 or value % Decimal("0.01"):
                values[label] = None
                bad_price = True
            else:
                values[label] = value
        except BrokerError:
            values[label] = None
            bad_price = True
    avg, last = values["average"], values["last"]
    price = avg if avg is not None else last
    if bad_price or (avg is not None and last is not None and avg != last):
        price = None
    raw_time = str(row.get("occurs1_exec_tm") or "").strip()
    executed = None
    try:
        candidate = datetime.strptime(raw_time, "%Y%m%d%H%M%S").replace(tzinfo=NH_KST)
        if nh_at(submitted_at) - timedelta(seconds=1) <= candidate <= nh_at(received_at) + timedelta(seconds=2):
            executed = candidate.astimezone(NH_UTC).isoformat()
    except (ValueError, TypeError):
        pass
    oid = nh_order_id(row.get("occurs1_ord_no"))
    return {"order_id": oid, "quantity": 1,
            "price": float(price) if price is not None else None, "time": executed,
            "price_source": ("occurs1_ord_avg_pric" if avg is not None else "occurs1_exec_pric_single_unit") if price is not None else "NOT_VERIFIED",
            "confirmation_id": oid + ":cumqty:1", "native_execution_id": None,
            "broker_execution_time_raw": raw_time,
            "received_at": nh_at(received_at).isoformat(),
            "broker_order_status": str(row.get("occurs1_ord_sts") or "")}


class NHNoRedirect(request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class NHClient:
    """Fixed DEMO host, one MCLZ26 contract. No configurable live destination."""
    def __init__(self, key, secret, audit=None):
        self._key, self._secret = str(key).strip(), str(secret).strip()
        if not self._key or not self._secret:
            raise BrokerError("overseas_demo_credentials_missing")
        self.identity = hashlib.sha256(self._key.encode()).hexdigest()
        self.audit = audit
        self._token = None
        self._secrets = [self._key, self._secret]
        self._last_call = 0.0
        self.last_sent = self.last_received = None

    def _safe(self, value):
        if isinstance(value, dict):
            return {str(k): "[REDACTED]" if re.search(r"app.?key|app.?secret|token|authorization|account|ac_no|acc_no|acnt|acct|cust|password", str(k), re.I) else self._safe(v)
                    for k, v in value.items()}
        if isinstance(value, list):
            return [self._safe(v) for v in value]
        if isinstance(value, str):
            for secret in self._secrets:
                if secret:
                    value = value.replace(secret, "[REDACTED]")
        return value

    def _log(self, name, **fields):
        if self.audit:
            self.audit(name, **self._safe(fields))

    def _call(self, name, payload):
        if name not in NH_READ_NAMES | {"token", "order"}:
            raise BrokerError("nh_endpoint_not_allowlisted")
        wait = 0.4 - (time.monotonic() - self._last_call)
        if wait > 0:
            time.sleep(wait)
        self._last_call = time.monotonic()
        self.last_sent = datetime.now(NH_UTC).isoformat()
        path = "/auth-service/v1/token" if name == "token" else "/trade/v1/overseas/" + name
        headers = {"Accept": "application/json"}
        if name == "token":
            headers["Content-Type"] = "application/x-www-form-urlencoded"
            data = parse.urlencode(payload).encode()
        else:
            if not self._token:
                raise BrokerError("nh_authentication_required")
            headers.update({"Content-Type": "application/json", "Authorization": "Bearer " + self._token})
            data = json.dumps(payload).encode()
        req = request.Request(NH_DEMO_HOST + path, data=data, headers=headers, method="POST")
        try:
            try:
                response = request.build_opener(NHNoRedirect()).open(req, timeout=8)
            except error.HTTPError as exc:
                response = exc
            with response:
                raw = response.read(2_000_001)
                status = response.status
                if len(raw) > 2_000_000:
                    raise BrokerError("nh_response_too_large")
                body = json.loads(raw.decode("utf-8-sig"))
        except Exception as exc:
            self.last_received = datetime.now(NH_UTC).isoformat()
            self._log("nh_transport_error", api=name, sent_at=self.last_sent,
                      received_at=self.last_received, error_type=type(exc).__name__)
            cls = OrderUnknown if name == "order" else BrokerError
            raise cls("nh_transport_response_unknown") from None
        self.last_received = datetime.now(NH_UTC).isoformat()
        if not isinstance(body, dict):
            raise (OrderUnknown if name == "order" else BrokerError)("nh_invalid_response_shape")
        if name == "token":
            # Never send token request/response contents to the journal.
            self._log("nh_response", api=name, http_status=status,
                      sent_at=self.last_sent, received_at=self.last_received)
        else:
            self._log("nh_response", api=name, request=payload, response=body,
                      http_status=status, sent_at=self.last_sent, received_at=self.last_received)
        codes = [str(body.get(k) or "").strip() for k in ("errorCode", "msg_cd", "err_cd")]
        failures = [c for c in codes if c not in ("", "EGW002") and not (c.isdigit() and int(c) == 0)]
        if failures:
            code = re.sub(r"[^A-Za-z0-9_-]", "", failures[0])[:32]
            business = str(body.get("err_cd") or "").strip()
            definite = business.isdigit() and int(business) != 0
            cls = OrderUnknown if name == "order" and not definite else BrokerRejected
            raise cls("nh_broker_code:" + code, code=code)
        if not 200 <= status < 300:
            raise (OrderUnknown if name == "order" else BrokerError)("nh_http_status:" + str(status), code=str(status))
        return body

    def connect(self):
        body = self._call("token", {"grant_type": "client_credentials",
            "appkey": self._key, "appsecret": self._secret})
        token = body.get("access_token")
        if not isinstance(token, str) or not token or str(body.get("token_type") or "Bearer").lower() != "bearer":
            raise BrokerError("nh_demo_auth_failed")
        self._token = token
        self._secrets.append(token)

    def read(self, name, payload):
        if name not in NH_READ_NAMES:
            raise BrokerError("nh_read_endpoint_required")
        if not self._token:
            self.connect()
        try:
            return self._call(name, payload)
        except BrokerError as exc:
            if exc.code in ("401", "EGW018", "EGW024", "EGW052"):
                self.connect()
                return self._call(name, payload)
            raise

    def rows(self, name, payload):
        result, seen = [], set()
        payload = dict(payload)
        for _ in range(20):
            body = self.read(name, payload)
            rows = body.get("Occurs1", [])
            if not isinstance(rows, list) or nh_quantity(body.get("nrec")) != len(rows) or any(not isinstance(r, dict) for r in rows):
                raise BrokerError("nh_incomplete_snapshot")
            result.extend(rows)
            cursor = str(body.get("nxt_key") or "").strip()
            if not cursor or set(cursor) <= {"0"}:
                return result
            if cursor in seen:
                raise BrokerError("nh_pagination_loop")
            seen.add(cursor)
            payload["nxt_key"] = cursor
        raise BrokerError("nh_pagination_limit")

    def snapshot(self):
        args = {"nxt_key": "", "inq_div": "0", "prd_cd": "", "trd_div_cd": "0"}
        orders = self.rows("order-history", args)
        pending = self.rows("order-history", {**args, "inq_div": "3"})
        positions = self.rows("open-interest", {"nxt_key": ""})
        net = gross = closable = 0
        for row in positions:
            qty = nh_quantity(row.get("occurs1_opint_qty"))
            if not qty:
                continue
            if str(row.get("occurs1_sym") or "").strip() != NH_SYMBOL:
                raise BrokerError("nh_unrelated_position_detected")
            side = str(row.get("occurs1_trd_tp") or "").strip()
            if side not in ("1", "2"):
                raise BrokerError("nh_position_side_unknown")
            available = nh_quantity(row.get("occurs1_cls_psb_qty"))
            if available > qty:
                raise BrokerError("nh_invalid_closable_quantity")
            gross += qty
            net += qty * (1 if side == "1" else -1)
            closable += available
        if gross > 1:
            raise BrokerError("nh_one_contract_position_limit")
        deposit = self.read("deposit", {"cur_cd": "USD", "cvs_div": "1"})
        if deposit.get("cur_cd") != "USD":
            raise BrokerError("nh_deposit_currency_mismatch")
        selected = {"cur_cd": "USD"}
        for field in ("fee", "etc_fee", "cls_pl_amt", "dps_aset_amt"):
            selected[field] = str(nh_decimal(deposit.get(field)))
        return {"at": datetime.now(NH_UTC).isoformat(), "orders": orders, "pending": pending,
                "position": {"net": net, "gross": gross, "closable": closable}, "deposit": selected}

    def quote(self):
        body = self.read("bid-price", {"exch_cd": "FCME", "sym": NH_SYMBOL})
        received = nh_at(self.last_received)
        if str(body.get("sym") or "").strip() != NH_SYMBOL or str(body.get("biz_dt")) != received.astimezone(NH_KST).strftime("%Y%m%d"):
            raise BrokerError("nh_quote_symbol_or_business_date_mismatch")
        try:
            observed = datetime.strptime(str(body["biz_dt"]) + str(body["qt_rcv_tm"]), "%Y%m%d%H%M%S").replace(tzinfo=NH_KST)
        except (ValueError, KeyError):
            raise BrokerError("nh_quote_clock_unknown") from None
        age = (received - observed).total_seconds()
        if not -2 <= age <= 10:
            raise BrokerError("nh_quote_stale_or_clock_mismatch")
        bid, ask = (nh_decimal(body.get(field)) for field in ("bid_pric_1", "ask_pric_1"))
        if bid <= 0 or ask < bid or bid % Decimal("0.01") or ask % Decimal("0.01"):
            raise BrokerError("nh_invalid_quote_price")
        bid_qty, ask_qty = (nh_quantity(body.get(field)) for field in ("bid_qty_1", "ask_qty_1"))
        return {"bid": float(bid), "ask": float(ask), "bid_qty": bid_qty, "ask_qty": ask_qty,
                "spread_ticks": int((ask-bid)/Decimal("0.01")),
                "observed_at": observed.astimezone(NH_UTC).isoformat(), "received_at": received.isoformat()}

    def orderable(self, side):
        if side not in (-1, 1) or isinstance(side, bool):
            raise BrokerError("nh_invalid_side")
        body = self.read("orderable-quantity", {"sym": NH_SYMBOL,
            "glb_ord_tp_cd": "1", "ord_pric": "0", "stop_pric": ""})
        field = "new_buy_ord_psb_qty" if side == 1 else "new_sel_ord_psb_qty"
        return body.get("cur_cd") == "USD" and nh_quantity(body.get(field)) >= 1

    def send_order(self, side, cancel_id=None):
        if side not in (-1, 1) or isinstance(side, bool):
            raise BrokerError("nh_invalid_side")
        if cancel_id is not None:
            cancel_id = nh_order_id(cancel_id)
        body = self._call("order", {"qt_div_cd": "3" if cancel_id else "1",
            "sym": NH_SYMBOL, "trd_div_cd": "1" if side == 1 else "2",
            "glb_ord_tp_cd": "1", "ord_qty": "1", "ord_pric": "0", "stop_pric": "",
            "org_ord_no": cancel_id or "0"})
        try:
            return nh_order_id(body.get("ord_no"))
        except BrokerError:
            raise OrderUnknown("nh_ack_without_order_number") from None

    def preflight(self):
        url = "https://apidev.futures.co.kr/guide/master/cme_fut.mst.gz"
        try:
            with request.build_opener(NHNoRedirect()).open(url, timeout=15) as response:
                compressed = response.read(10_000_001)
            if len(compressed) > 10_000_000:
                raise BrokerError("nh_master_too_large")
            with gzip.GzipFile(fileobj=io.BytesIO(compressed)) as archive:
                raw = archive.read(30_000_001)
            if len(raw) > 30_000_000:
                raise BrokerError("nh_master_decompressed_too_large")
        except BrokerError:
            raise
        except Exception:
            raise BrokerError("nh_master_read_failed") from None
        fields = ("code", "VenderCode", "ExchName", "enam", "name", "exch", "type", "sect", "pind", "trdf",
                  "tsiz", "adjv", "lmon", "lmon_my", "comd", "yymm", "yymm1", "prev", "tval", "subExch")
        selected = []
        for line in raw.decode("utf-8-sig").splitlines():
            if not line.strip():
                continue
            pieces = line.split(";")
            if len(pieces) != len(fields):
                raise BrokerError("nh_master_schema_mismatch")
            row = dict(zip(fields, pieces))
            if row["comd"] == "MCL" and row["yymm"] == "202612" and row["type"] == "F":
                selected.append(row)
        if len(selected) != 1:
            raise BrokerError("nh_master_contract_not_unique")
        row = selected[0]
        if row["code"] != NH_SYMBOL or row["ExchName"] != "FCME" or nh_decimal(row["tsiz"]) != Decimal("0.01") or nh_decimal(row["tval"]) != 1:
            raise BrokerError("nh_master_contract_spec_mismatch")
        sessions = self.rows("market-operations", {"nxt_key": "", "fut_opt_div_cd": "F",
            "prd_grp_cd": "FG6", "exch_cd": "CME", "cur_cd": "USD", "prd_cd": "", "prd_nm": ""})
        matches = [r for r in sessions if r.get("occurs1_prd_cd") == "MCL"]
        if len(matches) != 1 or str(matches[0].get("occurs1_trd_tm_inf", "")).replace(" ", "") != "08:00~07:00":
            raise BrokerError("nh_mcl_session_unverified")
        expiry_rows = self.rows("product-expiry", {"nxt_key": "", "rem_dy": "", "sym": NH_SYMBOL, "fut_opt_div_cd": "F"})
        expiry_matches = [r for r in expiry_rows if r.get("occurs1_sym") == NH_SYMBOL and r.get("occurs1_prd_cd") == "MCL"]
        if len(expiry_matches) != 1:
            raise BrokerError("nh_expiry_contract_not_unique")
        expiry = expiry_matches[0]
        try:
            cutoff = min(datetime.strptime(str(expiry[field]), "%Y%m%d").replace(tzinfo=NH_KST)
                         for field in ("occurs1_exp_dt", "occurs1_lst_sett_dt"))
        except (KeyError, ValueError):
            raise BrokerError("nh_expiry_schema_unknown") from None
        if expiry.get("occurs1_exch_cd") != "CME" or expiry.get("occurs1_sett_nm") != "현금" or datetime.now(NH_UTC) >= cutoff:
            raise BrokerError("nh_expiry_or_settlement_invalid")
        return {"symbol": NH_SYMBOL, "contract_month": "2026-12", "tick": 0.01, "tick_value": 1,
                "multiplier": 100, "currency": "USD", "exchange": "CME", "master_source": url,
                "master_sha256": hashlib.sha256(raw).hexdigest(), "session": "08:00 ~ 07:00",
                "expiry_cutoff": cutoff.astimezone(NH_UTC).isoformat()}


KST = timezone(timedelta(hours=9))
UTC = timezone.utc
ROOT = Path(__file__).resolve().parents[1]
MARKET_ID = "562793"
GAMMA_URL = "https://gamma-api.polymarket.com/markets/" + MARKET_ID
VERSION = "week03-single-1"
SENSITIVE = re.compile(r"app.?key|secret|token|authorization|account|ac_no|acc_no|acnt|acct|cust|password", re.I)


def now_utc():
    return datetime.now(UTC)


def as_time(value):
    if isinstance(value, datetime):
        at = value
    else:
        at = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    if at.tzinfo is None:
        raise ValueError("시각에는 시간대가 필요합니다.")
    return at.astimezone(UTC)


def serial(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False, separators=(",", ":"))


def digest(value):
    return hashlib.sha256(serial(value).encode("utf-8")).hexdigest()


def quote_is_fresh(quote, at):
    try:
        return (-2 <= (at-as_time(quote["observed_at"])).total_seconds() <= 10
                and 0 <= (at-as_time(quote["received_at"])).total_seconds() <= 10)
    except (KeyError, ValueError, TypeError):
        return False


def safe(value, secrets=()):
    if isinstance(value, dict):
        return {str(k): "[비공개]" if SENSITIVE.search(str(k)) else safe(v, secrets) for k, v in value.items()}
    if isinstance(value, list):
        return [safe(v, secrets) for v in value]
    if isinstance(value, str):
        for secret in secrets:
            if secret:
                value = value.replace(secret, "[비공개]")
    return value


def atomic_json(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    pending = path.with_name(path.name + ".pending")
    with pending.open("w", encoding="utf-8", newline="\n") as stream:
        json.dump(data, stream, ensure_ascii=False, indent=2, allow_nan=False)
        stream.write("\n")
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(pending, path)


class Journal:
    def __init__(self, directory, secrets=()):
        self.directory = Path(directory)
        self.directory.mkdir(parents=True, exist_ok=True)
        self.secrets = secrets
        self.session_id = None

    def event(self, event, **fields):
        row = safe({"at": now_utc().isoformat(), "event": event,
                    "session_id": self.session_id, **fields}, self.secrets)
        with (self.directory / "events.jsonl").open("a", encoding="utf-8", newline="\n") as stream:
            stream.write(serial(row) + "\n")

    def csv(self, name, fields, row):
        path = self.directory / name
        new = not path.exists()
        with path.open("a", encoding="utf-8-sig" if new else "utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=fields, extrasaction="ignore")
            if new:
                writer.writeheader()
            writer.writerow(safe(row, self.secrets))


class Store:
    def __init__(self, path):
        self.path = Path(path)
        self.data = None
        if self.path.exists():
            body = json.loads(self.path.read_text(encoding="utf-8"))
            checksum = body.pop("checksum", None)
            if checksum != digest(body) or body.get("version") != VERSION:
                raise ValueError("복구 상태의 버전 또는 무결성 확인 실패. 기존 파일을 보존하고 잔고를 확인하세요.")
            self.data = body

    def save(self):
        atomic_json(self.path, {**self.data, "checksum": digest(self.data)})


@contextmanager
def process_lock(path):
    """OS가 프로세스 종료 시 잠금을 해제하므로 오래된 PID 파일을 지울 필요가 없다."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+b") as handle:
        if not path.stat().st_size:
            handle.write(b"0")
            handle.flush()
        handle.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise ValueError("같은 계좌 또는 공개 수집기가 이미 실행 중입니다.") from None
        try:
            yield
        finally:
            handle.seek(0)
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def fetch_probability():
    """Gamma 표시가격만 조회한다. updatedAt을 호가 발생 시각으로 간주하지 않는다."""
    sent = now_utc()
    req = request.Request(GAMMA_URL, headers={"Accept": "application/json", "User-Agent": "NH-week03-single/1.0"})
    try:
        with request.build_opener(NHNoRedirect()).open(req, timeout=12) as response:
            raw = response.read(2_000_001)
            if len(raw) > 2_000_000:
                raise ValueError("응답 크기 초과")
            market = json.loads(raw.decode("utf-8-sig"))
    except error.HTTPError as exc:
        try:
            body = exc.read(8192).decode("utf-8", errors="replace")
        finally:
            exc.close()
        return {"ok": False, "status": "HTTP_" + str(exc.code), "body": body,
                "permanent": exc.code in (403, 451, 429), "received_at": now_utc().isoformat()}
    except (error.URLError, OSError, ValueError) as exc:
        return {"ok": False, "status": type(exc).__name__, "permanent": False,
                "received_at": now_utc().isoformat()}
    received = now_utc()
    try:
        labels = market["outcomes"]
        prices = market["outcomePrices"]
        labels = json.loads(labels) if isinstance(labels, str) else labels
        prices = json.loads(prices) if isinstance(prices, str) else prices
        question = str(market["question"])
        if (str(market["id"]) != MARKET_ID or len(labels) != 2 or set(labels) != {"Yes", "No"}
                or len(prices) != 2 or not all(word in question.lower() for word in ("democratic", "senate", "2026"))):
            raise ValueError("시장 또는 결과의 대응 관계 변경")
        p = float(prices[labels.index("Yes")])
        if not math.isfinite(p) or not 0 <= p <= 1:
            raise ValueError("확률 범위 오류")
        if market.get("active") is not True or market.get("closed") is not False or market.get("acceptingOrders") is not True:
            return {"ok": False, "status": "MARKET_NOT_ACTIVE", "permanent": True,
                    "received_at": received.isoformat(), "display_probability": p}
        # Public outcome identifiers are not API credentials. Extra metadata is
        # for the read-only semantic observer, never a new trading condition.
        assets = market.get("clobTokenIds", [])
        if isinstance(assets, str):
            try:
                assets = json.loads(assets)
            except ValueError:
                assets = []
        definition = {"market_id": MARKET_ID, "question": question,
                      "resolution_criteria": str(market.get("description") or ""),
                      "outcome_label": "Yes",
                      "outcome_asset_id": str(assets[labels.index("Yes")]) if isinstance(assets, list) and len(assets) == 2 else None}
        return {"ok": True, "status": "GAMMA_DISPLAY_ONLY", "market_id": MARKET_ID,
                "market_definition": definition, "definition_hash": digest(definition),
                "question": question, "p": p, "best_bid": market.get("bestBid"), "best_ask": market.get("bestAsk"),
                "metadata_updated_at": market.get("updatedAt"), "sent_at": sent.isoformat(),
                "received_at": received.isoformat(), "source_price_freshness_verified": False}
    except (KeyError, ValueError, TypeError, IndexError):
        return {"ok": False, "status": "INVALID_MARKET_RESPONSE", "permanent": True,
                "received_at": received.isoformat()}


def probability_worker(inbox, stopped, interval):
    while not stopped.is_set():
        result = fetch_probability()
        inbox.put(result)
        if result.get("permanent"):
            return
        if stopped.wait(interval):
            return


class PoliticalSignal:
    """임계 첫 관측으로 진입. 청산 확인 뒤 새로 요청한 확률로 기준을 재설정한다."""
    def __init__(self, config, state=None):
        self.config = config
        self.state = state if state is not None else {
            "reference": None, "reference_at": None, "armed": True, "candidate": None,
            "last": None, "last_ok_at": None, "last_error": None, "sequence": 0}
        # 기존 상태도 청산 복구에는 사용할 수 있도록 필드만 보완한다.
        self.state.setdefault("initial_reference", self.state["reference"])
        self.state.setdefault("initial_reference_at", self.state["reference_at"])
        self.state.setdefault("reference_required_after", None)
        self.state.setdefault("reference_not_before", None)
        self.state.setdefault("reference_generation", 0)
        # 원천 가격 시각은 수신 시각과 다르다. 누락값도 미검증으로 보존한다.
        self.state.setdefault("source_price_freshness_verified", False)

    def await_reference(self, after, reason="trade_closed"):
        """실제 청산 체결·잔고 0 확인 뒤 호출한다. 보유 중 기준은 변경하지 않는다."""
        after = as_time(after).isoformat()
        self.state.update(reference=None, reference_at=None, reference_required_after=after,
                          reference_not_before=after, reference_reset_reason=reason,
                          candidate=None, armed=False, last=None, last_ok_at=None, last_error=None)
        self.state["source_price_freshness_verified"] = False

    def failure(self, status):
        self.state.update(candidate=None, armed=False, last_error=status)
        self.state["source_price_freshness_verified"] = False

    def observe(self, row):
        at = as_time(row["received_at"])
        p = float(row["p"])
        s, c = self.state, self.config
        if not math.isfinite(p) or not 0 <= p <= 1:
            self.failure("invalid_probability")
            return
        # 청산 전에 요청한 응답은 뒤늦게 도착해도 새 기준·새 신호로 사용하지 않는다.
        floor = s.get("reference_not_before") or s.get("reference_required_after")
        if floor:
            try:
                sent = as_time(row["sent_at"])
            except (KeyError, TypeError, ValueError):
                return
            if sent <= as_time(floor) or at < sent:
                return
        previous = s.get("last_ok_at")
        if previous and at <= as_time(previous):
            return
        if previous and (at - as_time(previous)).total_seconds() > c["pm_interval"] * 1.75 + 15:
            self.failure("observation_gap")
        s.update(last=p, last_ok_at=at.isoformat(), last_error=None)
        # A recent HTTP receipt / Gamma updatedAt is NOT a source-price timestamp.
        s["source_price_freshness_verified"] = row.get("source_price_freshness_verified") is True
        if s["reference"] is None:
            s.update(reference=p, reference_at=at.isoformat(), armed=True, candidate=None,
                     reference_required_after=None, reference_generation=s["reference_generation"] + 1)
            if s["initial_reference"] is None:
                s.update(initial_reference=p, initial_reference_at=at.isoformat())
            return
        change = p - s["reference"]
        if abs(change) < c["rearm_pp"] / 100 - 1e-10:
            s.update(armed=True, candidate=None)
            return
        candidate = s.get("candidate")
        direction = 1 if change >= c["threshold_pp"] / 100 - 1e-10 else -1 if change <= -c["threshold_pp"] / 100 + 1e-10 else 0
        if candidate:
            age = (at - as_time(candidate["created_at"])).total_seconds()
            if direction != candidate["side"] or age > c["signal_ttl_min"] * 60:
                s["candidate"] = None
                return  # armed는 False 유지: 중립을 관측하기 전 재발급 금지
            candidate["count"] += 1  # 관측 횟수 기록용. 진입 전 추가 확인 조건은 아니다.
            candidate["last_observed_at"] = at.isoformat()
        elif s["armed"] and direction:
            s["sequence"] += 1
            s["candidate"] = {"id": str(s["sequence"]), "side": direction, "count": 1,
                              "created_at": at.isoformat(), "last_observed_at": at.isoformat(), "p": p,
                              "reference": s["reference"], "reference_generation": s["reference_generation"]}
            s["candidate"]["source_price_freshness_verified"] = s["source_price_freshness_verified"]
            s["armed"] = False

    def decision(self, at):
        s, c = self.state, self.config
        if s.get("last_error") or not s.get("last_ok_at") or s["reference"] is None or s.get("reference_required_after"):
            return None
        age = (at - as_time(s["last_ok_at"])).total_seconds()
        candidate = s.get("candidate")
        if (not candidate or not 0 <= age <= c["pm_interval"] * 1.5 + 15
                or not 0 <= (at - as_time(candidate["created_at"])).total_seconds() <= c["signal_ttl_min"] * 60):
            return None
        return dict(candidate)

    def consume(self):
        self.state["candidate"] = None


def political_entry_blockers(signal):
    """Gamma 모의 실험 허용과 원천 가격 검증 필수 정책을 구분한다."""
    policy = signal.config.get("execution_gate_policy", "source_price_verified_v1")
    if policy == "gamma_display_demo_v1":
        # 이 실행기의 자료원은 검증된 시장의 Gamma 표시 확률이다.
        # 사용을 허용해도 원천 가격 신선도 상태를 True로 바꾸지 않는다.
        return []
    if policy != "source_price_verified_v1":
        return ["POLITICAL_ENTRY_POLICY_INVALID"]
    candidate = signal.state.get("candidate") or {}
    if (signal.state.get("source_price_freshness_verified") is not True
            or candidate.get("source_price_freshness_verified") is not True):
        return ["POLITICAL_SOURCE_PRICE_FRESHNESS_UNVERIFIED"]
    return []


class Executor:
    """1계약, 주문 의도 선기록, 체결·잔고 대조, 불명 주문 재전송 금지."""
    def __init__(self, client, store, journal, config, clock=now_utc):
        self.client, self.store, self.journal, self.config, self.clock = client, store, journal, config, clock
        self.snapshot = None

    @property
    def state(self):
        return self.store.data

    def halt(self, reason):
        self.state["halt_reason"] = reason
        self.store.save()

    def _match(self, leg, trade, snap):
        oid = leg.get("broker_id")
        if oid:
            candidates = [r for r in snap["orders"] if nh_order_id(r.get("occurs1_ord_no")) == oid]
        else:
            exclude = set(trade["baseline_ids"])
            exclude.update(v["broker_id"] for v in trade["legs"].values() if v.get("broker_id"))
            candidates = []
            for row in snap["orders"]:
                if nh_order_id(row.get("occurs1_ord_no")) in exclude or row.get("occurs1_sym") != NH_SYMBOL:
                    continue
                if str(row.get("occurs1_trd_tp")) != ("1" if leg["side"] == 1 else "2") or nh_quantity(row.get("occurs1_ord_qty")) != 1:
                    continue
                if str(row.get("occurs1_med_div")) != "R":
                    continue
                try:
                    received = datetime.strptime(str(row["occurs1_ord_rcv_tm"]), "%Y%m%d%H%M%S").replace(tzinfo=KST)
                except (KeyError, ValueError):
                    continue
                if as_time(leg["submitted_at"]) - timedelta(seconds=1) <= received <= as_time(leg["submitted_at"]) + timedelta(seconds=30):
                    candidates.append(row)
        if len(candidates) > 1:
            raise BrokerError("ambiguous_order_no_resubmit")
        if not candidates:
            return
        row = candidates[0]
        try:
            received = datetime.strptime(str(row["occurs1_ord_rcv_tm"]), "%Y%m%d%H%M%S").replace(tzinfo=KST)
        except (KeyError, ValueError):
            raise BrokerError("order_receipt_time_unverified") from None
        if not as_time(leg["submitted_at"]) - timedelta(seconds=1) <= received <= as_time(leg["submitted_at"]) + timedelta(seconds=30):
            raise BrokerError("order_receipt_outside_submission_window")
        leg["broker_id"] = nh_order_id(row["occurs1_ord_no"])
        fill = parse_fill(row, leg["side"], leg["submitted_at"], snap["at"])
        if fill:
            if leg.get("price_revision") or (leg.get("fill") and leg["fill"]["price"] is not None and leg["fill"]["price"] != fill["price"]):
                leg["price_revision"] = True
                fill["price"] = None
                fill["price_source"] = "NOT_VERIFIED_REVISION"
                self.state["halt_reason"] = "broker_fill_price_changed_flatten_only"
            if leg.get("status") != "FILLED":
                self.journal.event("fill_confirmed", purpose=leg["purpose"],
                                   trade_id=trade["id"], signal_id=trade["signal"]["id"], **fill)
            leg.update(status="FILLED", fill=fill)
        elif (nh_quantity(row.get("occurs1_exec_qty")) == 0
              and nh_quantity(row.get("occurs1_ord_rem_qty")) == 0
              and nh_quantity(row.get("occurs1_cxl_qty", 0)) == 1):
            leg["status"] = "CANCELLED"

    def refresh(self):
        self.snapshot = None
        snap = self.client.snapshot()
        trade = self.state.get("active")
        pending_ids = {nh_order_id(r.get("occurs1_ord_no")) for r in snap["pending"]}
        pos = snap["position"]
        if not trade:
            if pos["gross"] or pending_ids:
                self.halt("unowned_position_or_order")
                raise BrokerError("unowned_position_or_order")
        else:
            for leg in trade["legs"].values():
                self._match(leg, trade, snap)
            owned = {v["broker_id"] for v in trade["legs"].values() if v.get("broker_id")}
            owned.update(v["cancel"]["broker_id"] for v in trade["legs"].values() if v.get("cancel", {}).get("broker_id"))
            if pending_ids - owned:
                self.halt("unowned_pending_order")
                raise BrokerError("unowned_pending_order")
            entry, exit_leg = trade["legs"]["entry"], trade["legs"].get("exit")
            if exit_leg and exit_leg.get("fill"):
                if pos["gross"] or pending_ids or not entry.get("fill"):
                    raise BrokerError("exit_fill_position_mismatch")
                self._complete(trade, snap)
            elif exit_leg:
                if exit_leg["status"] in ("REJECTED", "CANCELLED"):
                    self.halt("exit_failed_manual_action_required")
            elif entry.get("fill"):
                if pos["net"] != trade["side"] or pos["gross"] != 1 or pending_ids:
                    raise BrokerError("entry_fill_position_mismatch")
            elif entry["status"] in ("REJECTED", "CANCELLED") and not pos["gross"] and not pending_ids:
                trade.update(completion="ENTRY_" + entry["status"], completed_at=snap["at"])
                self.state["trades"].append(trade)
                self.state["active"] = None
                self.state["last_exit_at"] = snap["at"]
                self.journal.event("entry_not_filled", completion=trade["completion"], trade=trade)
            elif pos["gross"] and not entry.get("fill"):
                raise BrokerError("position_seen_fill_not_yet_confirmed")
        self.snapshot = snap
        self.state["last_broker_snapshot"] = {"at": snap["at"], "position": pos, "pending_ids": sorted(pending_ids)}
        self.store.save()
        return snap

    def _complete(self, trade, snap):
        entry, exit_leg = trade["legs"]["entry"]["fill"], trade["legs"]["exit"]["fill"]
        gross = None
        if entry["price"] is not None and exit_leg["price"] is not None:
            gross = float((Decimal(str(exit_leg["price"])) - Decimal(str(entry["price"]))) * Decimal(100) * trade["side"])
        before, after = trade["deposit_before"], snap["deposit"]
        verified, actual_fee, net = False, None, None
        if gross is not None:
            delta = {k: nh_decimal(after[k]) - nh_decimal(before[k]) for k in ("fee", "etc_fee", "cls_pl_amt", "dps_aset_amt")}
            if delta["fee"] >= 0 and delta["etc_fee"] == 0 and delta["cls_pl_amt"] == Decimal(str(gross)) and delta["dps_aset_amt"] == Decimal(str(gross)) - delta["fee"]:
                verified, actual_fee, net = True, float(delta["fee"]), float(delta["dps_aset_amt"])
        estimated = gross - 2 * self.config["commission_per_side"] if gross is not None else None
        trade.update(completion="CLOSED", completed_at=snap["at"], gross_pnl_usd=gross,
                     net_pnl_usd=net, fees_verified=verified, observed_fee_usd=actual_fee,
                     estimated_net_pnl_usd=estimated, assumed_fee_per_side_usd=self.config["commission_per_side"])
        self.state["trades"].append(trade)
        self.state.update(active=None, last_exit_at=snap["at"])
        PoliticalSignal(self.config, self.state["signal"]).await_reference(snap["at"], reason="trade_closed:" + trade["id"])
        self.journal.event("political_reference_reset_pending", after=snap["at"], trade_id=trade["id"])
        if gross is None:
            self.state["halt_reason"] = "fill_price_missing_pnl_unknown"
        # 상태 파일이 원장이며 CSV는 재생성해 중복/누락 체결 행을 막는다.
        self.journal.event("trade_completed", trade=trade)
        print(f"청산 확인: 총손익 {gross}, 검증 순손익 {net}, 비용가정 순손익 {estimated} 달러", flush=True)

    def _send(self, purpose, side):
        trade = self.state["active"]
        if purpose in trade["legs"]:
            raise BrokerError("duplicate_order_intent")
        leg = {"purpose": purpose, "side": side, "quantity": 1, "submitted_at": self.clock().isoformat(),
               "status": "INTENT", "broker_id": None}
        trade["legs"][purpose] = leg
        self.store.save()  # 반드시 주문 전 영속 기록. 중단되면 UNKNOWN으로 복구한다.
        self.journal.event("order_intent", trade_id=trade["id"], purpose=purpose, side=side,
                           signal_id=trade["signal"]["id"], submitted_at=leg["submitted_at"], quantity=1)
        try:
            leg["broker_id"] = self.client.send_order(side)
            leg["status"] = "ACKNOWLEDGED"
        except BrokerRejected as exc:
            leg.update(status="REJECTED", error=str(exc))
        except Exception:
            leg.update(status="UNKNOWN", error="주문 결과 불명: 자동 재전송하지 않음")
        self.store.save()
        self.journal.event("order_result", trade_id=trade["id"], signal_id=trade["signal"]["id"], **leg)
        print(f"{'진입' if purpose == 'entry' else '청산'} 주문: {leg['status']}, 번호={leg['broker_id']}", flush=True)

    def enter(self, candidate, signal):
        blockers = political_entry_blockers(signal)
        if blockers:
            self.journal.event("entry_assessment", blockers=blockers, candidate=candidate,
                               source_price_freshness_verified=False, order_submitted=False)
            return False
        snap = self.refresh()
        if self.state.get("active") or self.state.get("halt_reason"):
            return False
        if not self.client.orderable(candidate["side"]):
            return False
        quote = self.client.quote()
        at = self.clock()
        fresh = signal.decision(at)
        if (not fresh or fresh["id"] != candidate["id"] or not self.entry_allowed(at, signal, quote)):
            return False
        day = at.astimezone(KST).date().isoformat()
        signal.consume()
        self.state["entries_by_day"][day] = self.state["entries_by_day"].get(day, 0) + 1
        self.state["active"] = {"id": uuid.uuid4().hex[:12], "side": candidate["side"], "signal": candidate,
            "reference": signal.state["reference"], "entry_day": day, "session_id": self.state["session"]["id"],
            "baseline_ids": [nh_order_id(r.get("occurs1_ord_no")) for r in snap["orders"]],
            "deposit_before": snap["deposit"], "legs": {}}
        self._send("entry", candidate["side"])
        return True

    def realized(self, day):
        values = []
        for trade in self.state["trades"]:
            if trade.get("entry_day") == day and trade.get("completion") == "CLOSED":
                value = trade.get("net_pnl_usd") if trade.get("fees_verified") else trade.get("estimated_net_pnl_usd")
                if value is None:
                    return float("-inf")
                values.append(value)
        return sum(values)

    def entry_allowed(self, at, signal, quote):
        return not self.entry_blockers(at, signal, quote)

    def entry_blockers(self, at, signal, quote):
        c = self.config
        session = self.state["session"]
        day = at.astimezone(KST).date().isoformat()
        last_exit = self.state.get("last_exit_at")
        checks = [(self.state.get("halt_reason"), "실행 중단 상태"),
                  (self.state.get("active"), "기존 주문 또는 보유분 있음"),
                  (not nh_session_open(at), "NH·거래소 주문시간 밖"),
                  (not as_time(session["start"]) <= at < as_time(session["entry_cutoff"]), "신규 진입 시간 밖"),
                  (c["max_entries"] > 0 and self.state["entries_by_day"].get(day, 0) >= c["max_entries"], "일일 진입 한도"),
                  (c["daily_loss_usd"] > 0 and self.realized(day) <= -c["daily_loss_usd"], "일일 손실 한도"),
                  (last_exit and (at-as_time(last_exit)).total_seconds() < c["cooldown_min"] * 60, "청산 후 대기 중"),
                  (not quote or not quote_is_fresh(quote, at), "신선한 MCL 호가 없음"),
                  (signal.decision(at) is None, "유효 정치 신호 없음")]
        if quote:
            checks.extend([(quote["bid_qty"] < 1 or quote["ask_qty"] < 1, "최우선 호가 잔량 부족"),
                           (quote["spread_ticks"] > c["max_spread_ticks"], "MCL 호가 차이 초과")])
        return political_entry_blockers(signal) + [label for blocked, label in checks if blocked]

    def exit(self, reason):
        snap = self.refresh()
        trade = self.state.get("active")
        if not trade or "exit" in trade["legs"]:
            return
        if (not trade["legs"]["entry"].get("fill") or snap["position"]["net"] != trade["side"]
                or snap["position"]["closable"] != 1 or snap["pending"]):
            raise BrokerError("exit_position_or_ownership_unconfirmed")
        trade["exit_reason"] = reason
        self._send("exit", -trade["side"])

    def cancel_entry(self):
        trade = self.state.get("active")
        if not trade or "exit" in trade["legs"]:
            return
        leg = trade["legs"]["entry"]
        if leg.get("fill") or leg.get("cancel") or not leg.get("broker_id"):
            return
        pending = {nh_order_id(r.get("occurs1_ord_no")) for r in self.snapshot["pending"]}
        if leg["broker_id"] not in pending:
            return
        leg["cancel"] = {"status": "INTENT", "submitted_at": self.clock().isoformat()}
        self.store.save()
        try:
            leg["cancel"].update(broker_id=self.client.send_order(leg["side"], cancel_id=leg["broker_id"]), status="ACKNOWLEDGED")
        except Exception:
            leg["cancel"]["status"] = "UNKNOWN"
        self.store.save()
        self.journal.event("entry_cancel", **leg["cancel"])

    def manage(self, at, signal, quote=None, stopping=False):
        trade = self.state.get("active")
        if not trade:
            return
        entry, exit_leg = trade["legs"]["entry"], trade["legs"].get("exit")
        if exit_leg:
            if (at - as_time(exit_leg["submitted_at"])).total_seconds() > 60:
                self.halt("exit_unresolved_manual_action_required_no_resubmit")
            return
        if not entry.get("fill"):
            if stopping or (at - as_time(entry["submitted_at"])).total_seconds() > 60:
                self.halt("entry_timeout_reconcile_or_cancel")
                self.cancel_entry()
            return
        fill, c = entry["fill"], self.config
        if quote and not quote_is_fresh(quote, at):
            quote = None
        reason = None
        if stopping or self.state.get("halt_reason"):
            reason = "session_end_or_stop"
        elif fill["price"] is None or fill["time"] is None:
            reason = "fill_price_or_time_unverified"
        elif (at - as_time(fill["time"])).total_seconds() >= c["hold_min"] * 60:
            reason = "maximum_holding"
        elif (signal.state.get("last_error") or not signal.state.get("last_ok_at")
              or (at - as_time(signal.state["last_ok_at"])).total_seconds() > c["pm_interval"] * 1.5 + 15):
            reason = "political_data_unavailable"
        elif quote is None:
            reason = "oil_quote_unavailable"
        elif (signal.state["last"] - trade["reference"]) * trade["side"] <= 1e-10:
            reason = "political_probability_returned_to_reference"
        else:
            mark = quote["bid"] if trade["side"] == 1 else quote["ask"]
            pnl_ticks = float((Decimal(str(mark)) - Decimal(str(fill["price"]))) / Decimal(".01") * trade["side"])
            if pnl_ticks <= -c["stop_ticks"]:
                reason = "stop_loss"
            elif pnl_ticks >= c["take_ticks"]:
                reason = "take_profit"
            elif c["daily_loss_usd"] > 0 and self.realized(trade["entry_day"]) + pnl_ticks - 2 * c["commission_per_side"] <= -c["daily_loss_usd"]:
                reason = "daily_loss_limit"
        if reason:
            self.journal.event("exit_trigger", reason=reason)
            self.exit(reason)


def nh_session_open(at):
    local = at.astimezone(KST)
    # preflight가 이번 실험의 08~익일07 세션을 확인한다. 모의계좌는 자정 종료.
    return local.weekday() < 5 and 8 <= local.hour < 24


def write_report(store, journal):
    data = store.data
    trades = [t for t in data["trades"] if t.get("session_id") == data["session"].get("id")]
    completed = [t for t in trades if t.get("completion") == "CLOSED"]
    fields = ["id", "session_id", "signal_id", "entry_day", "side", "completion", "entry_price", "exit_price", "exit_reason",
              "completed_at", "gross_pnl_usd", "net_pnl_usd", "estimated_net_pnl_usd", "fees_verified"]
    path = journal.directory / "trades.csv"
    temporary = path.with_suffix(".pending")
    with temporary.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        for t in trades:
            writer.writerow({**{k: t.get(k) for k in fields},
                "signal_id": t.get("signal", {}).get("id"),
                "entry_price": t["legs"].get("entry", {}).get("fill", {}).get("price"),
                "exit_price": t["legs"].get("exit", {}).get("fill", {}).get("price")})
    os.replace(temporary, path)
    atomic_json(journal.directory / "summary.json", {
        "version": VERSION, "mode": data["mode"], "session": data["session"],
        "execution_gate_policy": data.get("config", {}).get("execution_gate_policy", "source_price_verified_v1"),
        "political_signal": data["signal"], "completed_trades": len(completed),
        "active": data["active"], "halt_reason": data.get("halt_reason"),
        "last_broker_snapshot": data.get("last_broker_snapshot"),
        "gross_pnl_usd_known_sum": round(sum(t["gross_pnl_usd"] for t in completed if t.get("gross_pnl_usd") is not None), 8),
        "gross_pnl_unknown_count": sum(t.get("gross_pnl_usd") is None for t in completed),
        "fees_verified_for_all_completed": bool(completed) and all(t["fees_verified"] for t in completed),
        "limitations": ["H+·확률 임계값·손절/익절 폭은 검증되지 않은 실험 설정",
                        "Gamma는 표시가격이며 실제 호가 갱신 지연은 검증되지 않음",
                        "클라이언트가 켜져 있을 때만 손절·익절 감시; 거래소 보호주문 아님",
                        "모의 체결 결과이며 실계좌 성과를 의미하지 않음"]})


def make_parser():
    parser = argparse.ArgumentParser(description="폴리마켓 정치 기대 기반 MCL 단일 파일 실험. 시각은 모두 한국시간.")
    parser.add_argument("--mode", choices=("collect", "check", "demo"), default="collect", help="collect=수집, check=연결 점검, demo=해외 모의 주문")
    parser.add_argument("--date", help="운영 날짜 YYYY-MM-DD. 생략 시 한국시간 오늘")
    parser.add_argument("--start", help="시작 HH:MM. 생략 시 즉시 시작")
    parser.add_argument("--end", default="23:30", help="종료 HH:MM, 기본 23:30. 24:00 허용")
    parser.add_argument("--with-nh", action="store_true", help="collect 모드에서도 NH 시세 수집")
    parser.add_argument("--threshold-pp", type=float, default=2.0, help="고정 시작확률 대비 진입 %%포인트, 잠정 기본 2")
    parser.add_argument("--rearm-pp", type=float, default=1.0, help="재무장할 중립 범위 %%포인트, 기본 1 미만")
    parser.add_argument("--pm-interval", type=int, default=300, help="확률 조회 간격 초, 기본 300")
    parser.add_argument("--signal-ttl-min", type=int, default=10, help="최초 임계 도달부터 신호 유효 분")
    parser.add_argument("--cooldown-min", type=int, default=10, help="청산 후 대기 분")
    parser.add_argument("--stop-ticks", type=int, default=20)
    parser.add_argument("--take-ticks", type=int, default=20)
    parser.add_argument("--hold-min", type=int, default=60)
    parser.add_argument("--max-entries", type=int, default=0, help="계좌별 일일 진입 시도 한도. 기본 0=제한 없음")
    parser.add_argument("--daily-loss-usd", type=float, default=0, help="전략 일일 손실 한도 USD. 기본 0=제한 없음")
    parser.add_argument("--commission-per-side", type=float, default=1, help="실제 비용 미검증 시 사용하는 편도 비용 가정")
    parser.add_argument("--max-spread-ticks", type=int, default=5, help="신규 진입 허용 MCL 최우선 호가 차이")
    parser.add_argument("--risk-interval", type=int, default=5, help="NH 위험 감시 간격 초")
    parser.add_argument("--recover-only", action="store_true", help="demo 기존 주문·잔고 복구와 청산만 수행")
    parser.add_argument("--preview", action="store_true", help="설정만 표시. 접속·키 입력·주문 없음")
    parser.add_argument("--require-verified-political-price", action="store_true",
                        help="원천 가격 신선도가 검증된 정치 확률만 진입에 사용. 기본은 Gamma 표시 확률을 모의 실험에 허용")
    parser.add_argument("--llm-shadow", choices=("disabled", "file", "api", "mock"), default="disabled",
                        help="별도 읽기 전용 LLM 관찰자. 기본 disabled; 주문에는 영향 없음")
    parser.add_argument("--shadow-review", help="file 제공자의 사전 평가 JSON 경로")
    parser.add_argument("--shadow-context", help="api/mock 제공자의 prepare로 만든 가설 문맥 JSON")
    parser.add_argument("--shadow-timeout", type=float, default=20, help="LLM HTTP 제한 초, 별도 프로세스에서 적용")
    return parser


def start_shadow(args, journal, session):
    """Best-effort observer launch. Never wait for or read an LLM decision."""
    if args.llm_shadow == "disabled":
        return
    try:
        import subprocess
        import sys
        script = Path(__file__).with_name("llm_shadow.py")
        if not script.is_file():
            raise FileNotFoundError("llm_shadow.py")
        command = [sys.executable, str(script), "watch", "--directory", str(journal.directory),
                   "--provider", args.llm_shadow, "--timeout", str(args.shadow_timeout),
                   "--until", (max(now_utc(), as_time(session["end"])) + timedelta(minutes=3)).isoformat()]
        for flag, value in (("--review", args.shadow_review), ("--context", args.shadow_context)):
            if value:
                command.extend([flag, str(Path(value).resolve())])
        # Do not give the observer NH credentials, even through its environment.
        env = {k: v for k, v in os.environ.items() if not re.search(r"NH_|APP_KEY|APP_SECRET", k, re.I)}
        env["PYTHONIOENCODING"] = "utf-8"
        with (journal.directory / "shadow_process.log").open("ab") as log:
            child = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=log, stderr=log,
                                     env=env, creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
        journal.event("shadow_observer_started", pid=child.pid, provider=args.llm_shadow,
                      shadow_code_sha256=hashlib.sha256(script.read_bytes()).hexdigest(),
                      order_authority=False)
    except Exception as exc:
        # Optional observer failure must not prevent broker recovery/flattening.
        print("LLM Shadow 시작 실패 (주문 경로와 독립):", type(exc).__name__, flush=True)
        try:
            journal.event("shadow_observer_unavailable", reason=type(exc).__name__, order_authority=False)
        except Exception:
            pass


def configuration(args):
    local = now_utc().astimezone(KST)
    day = datetime.strptime(args.date, "%Y-%m-%d").date() if args.date else local.date()
    midnight = datetime.combine(day, datetime.min.time(), KST)

    def hhmm(text, end=False):
        if end and text == "24:00":
            return midnight + timedelta(days=1)
        if not re.fullmatch(r"\d{2}:\d{2}", text):
            raise ValueError("시각은 HH:MM 형식이어야 합니다.")
        parsed = datetime.strptime(text, "%H:%M")
        return midnight.replace(hour=parsed.hour, minute=parsed.minute)

    start = hhmm(args.start) if args.start else (local if day == local.date() else midnight.replace(hour=8))
    end = hhmm(args.end, True)
    if args.mode != "check" and not args.recover_only and (start.date() != day or start >= end):
        raise ValueError("같은 운영일의 시작 시각이 종료 시각보다 앞서야 합니다.")
    numeric = (args.threshold_pp, args.rearm_pp, args.daily_loss_usd, args.commission_per_side)
    if not all(math.isfinite(v) for v in numeric):
        raise ValueError("설정에는 유한한 숫자만 사용할 수 있습니다.")
    if not 0 < args.rearm_pp < args.threshold_pp <= 100:
        raise ValueError("0 < 재무장 범위 < 진입 임계값 <= 100 이어야 합니다.")
    if (not 60 <= args.pm_interval <= 600 or args.signal_ttl_min <= 0
            or not 2 <= args.risk_interval <= 30 or min(args.stop_ticks, args.take_ticks, args.hold_min) <= 0
            or args.max_entries < 0 or args.cooldown_min < 0 or args.daily_loss_usd < 0 or args.commission_per_side < 0 or args.max_spread_ticks < 1):
        raise ValueError("조회 간격·위험 한도·신호 유효시간 설정을 확인하세요.")
    if args.mode == "demo" and (start.hour < 7 or end <= local or day.weekday() >= 5 or (end-start).total_seconds() < 20 * 60) and not args.recover_only:
        raise ValueError("모의 운영은 평일 07:00 이후, 미래 종료, 최소 20분 구간을 지정하세요. 주문은 08시부터입니다.")
    config = {"threshold_pp": args.threshold_pp, "rearm_pp": args.rearm_pp, "pm_interval": args.pm_interval,
        "signal_ttl_min": args.signal_ttl_min, "cooldown_min": args.cooldown_min, "stop_ticks": args.stop_ticks,
        "take_ticks": args.take_ticks, "hold_min": args.hold_min, "max_entries": args.max_entries,
        "daily_loss_usd": args.daily_loss_usd, "commission_per_side": args.commission_per_side,
        "max_spread_ticks": args.max_spread_ticks, "risk_interval": args.risk_interval,
        "market_id": MARKET_ID, "symbol": NH_SYMBOL, "quantity": 1,
        "execution_gate_policy": "source_price_verified_v1" if args.require_verified_political_price else "gamma_display_demo_v1",
        "signal_policy": "post_close_reference_immediate_v2",
        "hypothesis": "H+: 민주당 상원 장악 기대 상승=매수, 하락=매도; 인과·수익성 미검증"}
    session = {"id": uuid.uuid4().hex[:12], "date": day.isoformat(), "start_spec": args.start, "end_spec": args.end,
        "start": start.astimezone(UTC).isoformat(), "end": end.astimezone(UTC).isoformat(),
        "entry_cutoff": (end-timedelta(minutes=15)).astimezone(UTC).isoformat(),
        "flatten_at": (end-timedelta(minutes=2)).astimezone(UTC).isoformat(), "status": "RUNNING"}
    return config, session


def read_env_settings(path=None):
    """run.py 옆 .env를 읽는다. 변수 치환·명령 실행 없이 단순 KEY=VALUE만 처리한다."""
    path = Path(path) if path is not None else ROOT / ".env"
    if not path.exists():
        return {}
    try:
        text = path.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeError):
        raise ValueError("week03/.env 파일을 읽을 수 없습니다.") from None
    values = {}
    for line_number, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[7:].lstrip()
        name, separator, value = line.partition("=")
        name, value = name.strip(), value.strip()
        if not separator or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name):
            raise ValueError(f"week03/.env {line_number}번째 줄의 KEY=VALUE 형식을 확인하세요.")
        try:
            if value.startswith('"'):
                parsed, end = json.JSONDecoder().raw_decode(value)
                tail = value[end:].strip()
                if not isinstance(parsed, str) or (tail and not tail.startswith("#")):
                    raise ValueError()
                value = parsed
            elif value.startswith("'"):
                end = value.find("'", 1)
                if end < 0:
                    raise ValueError()
                tail = value[end+1:].strip()
                if tail and not tail.startswith("#"):
                    raise ValueError()
                value = value[1:end]
            else:
                value = re.split(r"\s+#", value, maxsplit=1)[0].strip()
        except ValueError:
            # 예외에 잘못 입력한 키·Secret 원문을 포함하지 않는다.
            raise ValueError(f"week03/.env {line_number}번째 줄의 따옴표 형식을 확인하세요.") from None
        values[name] = value
    return values


def credentials():
    settings = read_env_settings()
    for environment in (os.environ.get("NH_ENV"), settings.get("NH_ENV")):
        if environment and environment.strip().upper() != "DEMO":
            raise ValueError("NH_ENV는 DEMO여야 합니다. 해외 모의계좌만 지원합니다.")
    key = os.environ.get("NH_OVERSEAS_DEMO_APP_KEY", "").strip()
    secret = os.environ.get("NH_OVERSEAS_DEMO_APP_SECRET", "").strip()
    if not key and not secret:
        key = settings.get("NH_OVERSEAS_DEMO_APP_KEY", "").strip()
        secret = settings.get("NH_OVERSEAS_DEMO_APP_SECRET", "").strip()
        if not key and not secret:
            # week02와 같은 파일 내 별칭도 지원하되 다른 폴더의 .env는 읽지 않는다.
            key = settings.get("NH_APP_KEY", "").strip()
            secret = settings.get("NH_APP_SECRET", "").strip()
    # 환경변수와 파일의 서로 다른 키 쌍을 섞지 않는다. 선택된 출처의 누락값만 입력받는다.
    if not key:
        key = getpass.getpass("NH 해외 모의 APP Key (화면에 표시하지 않음): ").strip()
    if not secret:
        secret = getpass.getpass("NH 해외 모의 APP Secret (화면에 표시하지 않음): ").strip()
    if not key or not secret:
        raise ValueError("해외 모의 전용 키가 필요합니다.")
    return key, secret


def initialize(store, config, session, mode, identity):
    previous = store.data
    if previous and (previous["identity"] != identity or previous["mode"] != mode):
        raise ValueError("복구 계좌 또는 실행 모드가 다릅니다.")
    if previous and (previous.get("active") or previous["session"]["status"] != "COMPLETED"):
        same = (previous["config"] == config and all(previous["session"][k] == session[k] for k in ("date", "start_spec", "end_spec")))
        return not same  # 설정을 바꾸면 기존 상태를 보존하고 복구 청산만 허용
    directory = ROOT / "results" / ("single_run_" + now_utc().astimezone(KST).strftime("%Y%m%d_%H%M%S") + "_" + uuid.uuid4().hex[:6])
    store.data = {"version": VERSION, "identity": identity, "mode": mode,
        "config": config, "session": session, "result_directory": str(directory),
        "active": None, "trades": previous["trades"] if previous else [],
        "entries_by_day": previous["entries_by_day"] if previous else {},
        "last_exit_at": previous.get("last_exit_at") if previous else None,
        "halt_reason": None, "signal": PoliticalSignal(config).state}
    store.save()
    return False


def check_connections(args, config, session):
    directory = ROOT / "results" / ("single_check_" + now_utc().astimezone(KST).strftime("%Y%m%d_%H%M%S") + "_" + uuid.uuid4().hex[:6])
    journal = Journal(directory)
    p = fetch_probability()
    journal.event("connection_probability", observation=p)
    print("폴리마켓:", p["status"], "확률:", p.get("p"), flush=True)
    key, secret = credentials()
    journal.secrets = [key, secret]
    client = NHClient(key, secret, journal.event)
    proof = client.preflight()
    snap = client.snapshot()
    quote = client.quote() if nh_session_open(now_utc()) else None
    result = {"polymarket": p, "contract": proof, "position": snap["position"], "pending": len(snap["pending"]), "quote": quote}
    atomic_json(directory / "check.json", result)
    print("NH 조회 완료:", NH_SYMBOL, "잔고", snap["position"]["net"], "미체결", len(snap["pending"]), flush=True)
    if quote is None:
        print("거래시간 밖이므로 호가 신선도 검사는 생략됐습니다. 거래시간 중 다시 점검해야 합니다.", flush=True)
    print("기록:", directory, flush=True)
    return 0 if p["ok"] and quote is not None and not snap["position"]["gross"] and not snap["pending"] else 2


def run_session(args, config, session):
    needs_nh = args.mode == "demo" or args.with_nh
    key, secret = credentials() if needs_nh else ("", "")
    client = NHClient(key, secret) if needs_nh else None
    identity = client.identity if client else "public_" + MARKET_ID
    name = args.mode + "_" + identity[:24]
    state_path = ROOT / "runtime" / "single_run" / (name + ".json")
    with process_lock(state_path.with_suffix(".lock")):
        store = Store(state_path)
        if args.recover_only and store.data is None:
            raise ValueError("복구할 상태가 없습니다. 먼저 HTS/WTS에서 잔고를 확인하세요.")
        recovery = initialize(store, config, session, args.mode, identity) or args.recover_only
        recovery = recovery or bool(store.data.get("active"))
        config, session = store.data["config"], store.data["session"]
        journal = Journal(store.data["result_directory"], [key, secret])
        journal.session_id = session["id"]
        if client:
            client.audit = journal.event
        signal = PoliticalSignal(config, store.data["signal"])
        executor = Executor(client, store, journal, config) if args.mode == "demo" else None
        atomic_json(journal.directory / "manifest.json", {"version": VERSION, "mode": args.mode,
                    "config": config, "session": session, "code_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
                    "threshold_status": "INITIAL_UNVALIDATED", "source": "GAMMA_DISPLAY_ONLY",
                    "rules": "첫 임계 관측에 진입; 실제 청산 후 새 요청 확률로 기준 재설정; 보유 중 기준 고정; 첫 도달부터 TTL"})
        journal.event("process_start", recovery_only=recovery, state_path=str(state_path))
        start_shadow(args, journal, session)
        print("실행 모드:", args.mode, "종목:", NH_SYMBOL, "수량: 1계약", flush=True)
        print("정치 확률 정책:", "Gamma 표시 확률 사용, 원천 가격 시각은 미검증"
              if config.get("execution_gate_policy") == "gamma_display_demo_v1"
              else "원천 가격 신선도 검증 필수", flush=True)
        print("운영:", as_time(session["start"]).astimezone(KST), "~", as_time(session["end"]).astimezone(KST), flush=True)
        print("결과:", journal.directory, "\nCtrl+C: 신규 진입 중단 후 보유분 청산 시도", flush=True)
        if recovery:
            print("기존 실행 복구: 신규 진입 없이 기존 주문 대조와 청산만 수행합니다.", flush=True)
        inbox, stopped = queue.Queue(), threading.Event()
        worker = None
        stopping, clean, last_heartbeat, next_risk = recovery, False, 0.0, 0.0
        last_blockers = None
        last_source_assessment = None
        deadline = now_utc() + timedelta(seconds=120) if recovery else as_time(session["end"])
        contract_verified = recovery or client is None
        while now_utc() < as_time(session["start"]) and not stopping:
            try:
                time.sleep(min(1, max(0, (as_time(session["start"])-now_utc()).total_seconds())))
            except KeyboardInterrupt:
                stopping = True
                deadline = min(deadline, now_utc() + timedelta(seconds=120))
        if not stopping and now_utc() < as_time(session["end"]):
            worker = threading.Thread(target=probability_worker, args=(inbox, stopped, config["pm_interval"]), daemon=True)
            worker.start()
        try:
            while True:
                try:
                    at = now_utc()
                    if at >= (as_time(session["flatten_at"]) if executor else deadline):
                        stopping = True
                        stopped.set()
                    while not inbox.empty():
                        row = inbox.get_nowait()
                        journal.event("probability_observation", observation=row)
                        if row["ok"]:
                            signal.observe(row)
                            if signal.state["reference"] is None:
                                print(f"확률 {row['p']*100:.2f}% / 청산 후 새 기준 확률 수신 대기", flush=True)
                            else:
                                delta = 100 * (row["p"] - signal.state["reference"])
                                print(f"확률 {row['p']*100:.2f}% / 현재 기준 대비 {delta:+.2f}%포인트", flush=True)
                            # 새 유효 확률을 받으면 다음 5초 감시 시각까지 별도로 기다리지 않는다.
                            if signal.state.get("last_ok_at") == as_time(row["received_at"]).isoformat():
                                next_risk = 0.0
                        else:
                            signal.failure(row["status"])
                            print("폴리마켓 수신 실패:", row["status"], flush=True)
                            if row.get("permanent"):
                                store.data["halt_reason"] = "political_endpoint_unavailable_" + row["status"]
                                stopping = True
                                deadline = min(deadline, now_utc() + timedelta(seconds=120))
                        journal.event("political_signal_state", reference=signal.state["reference"],
                                      reference_at=signal.state["reference_at"], last=signal.state["last"],
                                      armed=signal.state["armed"], candidate=signal.state["candidate"],
                                      reference_required_after=signal.state.get("reference_required_after"),
                                      reference_generation=signal.state.get("reference_generation"),
                                      error=signal.state["last_error"])
                        # Also expose the automatic-entry blocker in collect mode,
                        # without constructing/authenticating a broker or consuming S1.
                        candidate = signal.state.get("candidate")
                        if candidate and political_entry_blockers(signal):
                            assessment = (candidate["id"], candidate["created_at"], candidate["side"])
                            if assessment != last_source_assessment:
                                journal.event("entry_assessment", candidate=candidate,
                                              blockers=political_entry_blockers(signal),
                                              source_price_freshness_verified=False, order_submitted=False)
                                last_source_assessment = assessment
                        journal.csv("probabilities.csv", ["received_at", "status", "p", "best_bid", "best_ask", "metadata_updated_at"], row)
                        store.save()
                    if time.monotonic() >= next_risk:
                        next_risk = time.monotonic() + config["risk_interval"]
                        quote = None
                        if client and nh_session_open(at):
                            if not contract_verified:
                                try:
                                    proof = client.preflight()
                                    if as_time(session["end"]) >= as_time(proof["expiry_cutoff"]):
                                        raise BrokerError("운영 종료가 계약 만기 이후입니다.")
                                    journal.event("contract_verified", proof=proof)
                                    contract_verified = True
                                except BrokerError as exc:
                                    journal.event("contract_preflight_failed", error=str(exc))
                                    store.data["halt_reason"] = "contract_verification_failed"
                                    stopping = True
                                    deadline = min(deadline, now_utc() + timedelta(seconds=120))
                                    stopped.set()
                            try:
                                quote = client.quote()
                                journal.csv("quotes.csv", ["received_at", "observed_at", "bid", "ask", "bid_qty", "ask_qty", "spread_ticks"], quote)
                            except BrokerError as exc:
                                journal.event("quote_unavailable", error=str(exc))
                        if executor and nh_session_open(at):
                            try:
                                executor.refresh()
                                executor.manage(now_utc(), signal, quote, stopping=stopping)
                                candidate = signal.decision(now_utc())
                                blockers = executor.entry_blockers(now_utc(), signal, quote)
                                if blockers != last_blockers:
                                    last_blockers = blockers
                                    journal.event("entry_assessment", blockers=blockers, candidate=candidate)
                                if candidate and contract_verified and not stopping and quote and executor.entry_allowed(now_utc(), signal, quote):
                                    executor.enter(candidate, signal)
                            except BrokerError as exc:
                                journal.event("broker_reconciliation_error", error=str(exc))
                                print("NH 대조/조회 미완료:", str(exc), flush=True)
                        if stopping and not store.data.get("active"):
                            if executor:
                                try:
                                    snap = executor.refresh()
                                    clean = not snap["position"]["gross"] and not snap["pending"]
                                except BrokerError:
                                    clean = False
                            else:
                                clean = True
                            if clean:
                                break
                    if time.monotonic() - last_heartbeat >= 60:
                        last_heartbeat = time.monotonic()
                        active = store.data.get("active")
                        print(f"[{now_utc().astimezone(KST):%m-%d %H:%M:%S}] 대기/감시 중, 보유거래={'있음' if active else '없음'}", flush=True)
                        write_report(store, journal)
                    # A read-only collector can reach its deadline between risk
                    # ticks. It has no broker exposure to reconcile at that time.
                    if stopping and executor is None and not store.data.get("active"):
                        clean = True
                        break
                    if at >= deadline:
                        break
                    if stopping and not nh_session_open(at) and store.data.get("active"):
                        break
                    time.sleep(.2)
                except KeyboardInterrupt:
                    if stopping:
                        break
                    stopping = True
                    stopped.set()
                    # 사용자 중단 후 최대 120초 동안 소유 포지션의 청산·대조만 시도.
                    deadline = min(deadline, now_utc() + timedelta(seconds=120))
                    store.save()
                    journal.event("keyboard_interrupt_flatten_requested")
                    print("중단 요청: 기존 주문 확인과 청산을 진행합니다. 다시 Ctrl+C를 누르면 감시도 종료됩니다.", flush=True)
        finally:
            stopped.set()
            if worker:
                worker.join(timeout=1)
            session["status"] = "COMPLETED" if clean else "RECOVERY_REQUIRED"
            store.save()
            write_report(store, journal)
            journal.event("process_end", clean=clean)
        if not clean:
            print("종료 확인 미완료. HTS/WTS에서 잔고·미체결을 확인하고 같은 계좌로 --recover-only를 실행하세요.", flush=True)
        print("기록:", journal.directory, flush=True)
        return 0 if clean else 2


def main(argv=None):
    parser = make_parser()
    args = parser.parse_args(argv)
    try:
        config, session = configuration(args)
        if args.recover_only and args.mode != "demo":
            raise ValueError("--recover-only는 --mode demo에서만 사용합니다.")
        if args.preview:
            print(json.dumps({"config": config, "session": session}, ensure_ascii=False, indent=2))
            return 0
        if args.mode == "check":
            return check_connections(args, config, session)
        return run_session(args, config, session)
    except (ValueError, BrokerError, OSError, EOFError) as exc:
        # 라이브러리 예외에 자격증명이 들어갈 수 있어 알 수 없는 예외의 본문은 출력하지 않는다.
        print("실행 중단:", str(exc) if isinstance(exc, (ValueError, BrokerError)) else type(exc).__name__, flush=True)
        return 2
    except KeyboardInterrupt:
        print("시작 전 중단했습니다.", flush=True)
        return 130


if __name__ == "__main__":
    if hasattr(__import__("sys").stdout, "reconfigure"):
        __import__("sys").stdout.reconfigure(encoding="utf-8")
    raise SystemExit(main())
