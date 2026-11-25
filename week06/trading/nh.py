"""MGC 모의 거래 전용 NH 통신. 인증정보와 원문 계좌 응답은 저장하지 않는다.

입력 규격은 NHFutures/Rest-Api-SDK의 docs/API.md를 따른다.
분봉은 한국시간 시작 시각으로 해석하고 완성된 5분봉만 반환한다.
주문 접수는 체결이 아니며, 전송 결과가 불명확한 주문을 재전송하지 않는다.
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
import hashlib
import json
import logging
import math
from pathlib import Path
import re
import threading
import time
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

import pandas as pd
import requests


UTC = timezone.utc
KST = ZoneInfo("Asia/Seoul")
HOST = "https://apidemo.futures.co.kr"
SYMBOL = "MGCZ26"
TICKER = "MGCZ6"
KEY_NAME = "NH_DEMO_OVERSEAS_APP_KEY"
SECRET_NAME = "NH_DEMO_OVERSEAS_APP_SECRET"
READ_NAMES = frozenset({"chart-minute", "open-interest", "order-history", "orderable-quantity"})
BAR_COLUMNS = ["start_utc", "ticker", "open", "high", "low", "close", "volume", "business_date"]


class BrokerError(RuntimeError):
    """인증정보나 서버 원문을 포함하지 않는 통신·검증 오류."""


class _EntryExpired(BrokerError):
    pass


def _read_env(path: Path) -> dict[str, str]:
    try:
        lines = path.read_text(encoding="utf-8-sig").splitlines()
    except (OSError, UnicodeError):
        raise BrokerError("week06/.env를 읽을 수 없습니다.") from None
    result = {}
    for raw in lines:
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        key, separator, value = line.removeprefix("export ").partition("=")
        key, value = key.strip(), value.strip()
        if not separator or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", key) or key in result:
            raise BrokerError("환경설정의 항목 형식이 올바르지 않습니다.")
        try:
            if value.startswith('"'):
                parsed, end = json.JSONDecoder().raw_decode(value)
                if not isinstance(parsed, str):
                    raise ValueError
                tail = value[end:].strip()
                value = parsed
            elif value.startswith("'"):
                value, separator, tail = value[1:].partition("'")
                if not separator:
                    raise ValueError
                tail = tail.strip()
            else:
                value = re.split(r"\s+#", value, maxsplit=1)[0].strip()
                tail = ""
            if tail and not tail.startswith("#"):
                raise ValueError
        except (ValueError, TypeError):
            raise BrokerError("환경설정의 문자열 형식이 올바르지 않습니다.") from None
        result[key] = value
    return result


def _utc(value=None) -> datetime:
    value = datetime.now(UTC) if value is None else value
    try:
        stamp = pd.Timestamp(value)
        if stamp.tzinfo is None or pd.isna(stamp):
            raise ValueError
        return stamp.tz_convert("UTC").to_pydatetime()
    except (ValueError, TypeError, OverflowError):
        raise BrokerError("시간에는 유효한 시간대가 필요합니다.") from None


def _number(value, *, positive=False) -> float:
    try:
        if isinstance(value, bool):
            raise ValueError
        number = float(str(value).strip().replace(",", ""))
        if not math.isfinite(number) or (positive and number <= 0):
            raise ValueError
        return number
    except (ValueError, TypeError, OverflowError):
        raise BrokerError("응답의 가격 또는 수량이 올바르지 않습니다.") from None


def _quantity(value) -> int:
    try:
        if isinstance(value, bool):
            raise ValueError
        number = Decimal(str(value).strip().replace(",", ""))
        if not number.is_finite() or number < 0 or number != number.to_integral_value():
            raise ValueError
        return int(number)
    except (InvalidOperation, ValueError, TypeError, OverflowError):
        raise BrokerError("응답의 계약 수량이 올바르지 않습니다.") from None


def _order_id(value) -> str | None:
    value = str(value or "").strip()
    if re.fullmatch(r"\d{1,30}", value) and int(value) > 0:
        return str(int(value))
    return None


def _success(code) -> bool:
    value = str(code or "").strip()
    return value in ("", "EGW002") or (value.isdecimal() and int(value) == 0)


def _codes(data: dict) -> list[str]:
    return [str(data.get(name) or "").strip() for name in ("errorCode", "msg_cd", "err_cd")]


def parse_bars(rows: list[dict], *, now) -> pd.DataFrame:
    """NH의 단일 MGC 5분봉 응답을 검증·정렬한다. 미완성 봉은 제외한다."""
    cutoff = _utc(now)
    unique = {}
    for row in rows:
        if not isinstance(row, dict):
            raise BrokerError("분봉 응답 형식이 올바르지 않습니다.")
        returned_symbol = str(row.get("occurs1_sym") or "").strip()
        if returned_symbol and returned_symbol != SYMBOL:
            raise BrokerError("요청과 다른 종목의 분봉이 반환됐습니다.")
        day = str(row.get("occurs1_ref_dt") or "").strip()
        clock = str(row.get("occurs1_exch_tm") or "").strip().zfill(6)
        try:
            if not re.fullmatch(r"\d{8}", day) or not re.fullmatch(r"\d{6}", clock):
                raise ValueError
            start = datetime.strptime(day + clock, "%Y%m%d%H%M%S").replace(tzinfo=KST).astimezone(UTC)
            if start.second or start.minute % 5:
                raise ValueError
        except ValueError:
            raise BrokerError("분봉의 한국시간 5분 시작 시각이 올바르지 않습니다.") from None
        values = {name: _number(row.get("occurs1_" + name + "_pric"), positive=True)
                  for name in ("open", "high", "low", "close")}
        volume = _number(row.get("occurs1_cum_trd_qty"))
        if volume < 0 or not values["low"] <= min(values["open"], values["close"]) <= max(values["open"], values["close"]) <= values["high"]:
            raise BrokerError("분봉의 가격 범위 또는 거래량이 올바르지 않습니다.")
        business = str(row.get("occurs1_glb_biz_dt") or row.get("occurs1_biz_dt") or "").strip()
        if business:
            try:
                datetime.strptime(business, "%Y%m%d")
            except ValueError:
                raise BrokerError("분봉의 영업일 형식이 올바르지 않습니다.") from None
        item = {"start_utc": start, "ticker": TICKER, **values, "volume": volume,
                "business_date": business or None}
        if start in unique and unique[start] != item:
            raise BrokerError("같은 시각의 분봉 값이 서로 다릅니다.")
        unique[start] = item
    # 중복 충돌은 미완성 봉에도 검사한다. 완성 판단에는 고정된 조회 기준 시각을 사용한다.
    completed = [row for stamp, row in unique.items() if stamp + timedelta(minutes=5) <= cutoff]
    frame = pd.DataFrame(completed, columns=BAR_COLUMNS)
    frame["start_utc"] = pd.to_datetime(frame["start_utc"], utc=True)
    return frame.sort_values("start_utc").reset_index(drop=True)


def normalize_order(row: dict) -> dict:
    """계좌·고객 식별자를 제외한 주문 상태만 반환한다."""
    oid = _order_id(row.get("occurs1_ord_no"))
    if oid is None:
        raise BrokerError("주문 조회에 유효한 주문번호가 없습니다.")
    raw_side = str(row.get("occurs1_trd_tp") or row.get("occurs1_trd_div_cd") or row.get("occurs1_trd_div") or "").strip()
    side = {"1": "LONG", "2": "SHORT"}.get(raw_side)
    symbol = str(row.get("occurs1_sym") or "").strip()
    if side is None or not re.fullmatch(r"[A-Za-z0-9_.-]{1,32}", symbol):
        raise BrokerError("주문의 종목 또는 매수·매도 구분이 올바르지 않습니다.")
    quantity = _quantity(row.get("occurs1_ord_qty"))
    filled = _quantity(row.get("occurs1_exec_qty"))
    remaining = _quantity(row.get("occurs1_ord_rem_qty"))
    cancelled = _quantity(row.get("occurs1_cxl_qty") or 0)
    if quantity < 1 or filled + remaining + cancelled > quantity:
        raise BrokerError("주문 수량과 체결·미체결 수량이 일치하지 않습니다.")
    average = row.get("occurs1_ord_avg_pric")
    average = _number(average) if average not in (None, "", " ") else None
    average = average if average is not None and average > 0 else None
    status = {"1": "ACCEPTED", "3": "ACCEPTED", "4": "PARTIAL", "6": "FILLED",
              "8": "CANCELLED", "9": "REJECTED"}.get(str(row.get("occurs1_ord_sts") or "").strip(), "UNKNOWN")
    return {"order_id": oid, "symbol": symbol, "side": side, "quantity": quantity,
            "filled": filled, "remaining": remaining, "cancelled": cancelled,
            "status": status, "average_price": average}


class DemoBroker:
    symbol = SYMBOL

    def __init__(self, week_root: Path, *, enable_orders=False, emit=None, session=None):
        self.clock = lambda: datetime.now(UTC)
        self.enable_orders = enable_orders is True
        self.before_entry_send = None
        self._emit_callback = emit
        self._settings = _read_env(Path(week_root) / ".env")
        self._check_demo()
        self._key = self._settings.get(KEY_NAME, "").strip()
        self._secret = self._settings.get(SECRET_NAME, "").strip()
        if not self._key or not self._secret:
            raise BrokerError("해외 모의 거래 인증정보 두 항목이 필요합니다.")
        self.account_tag = hashlib.sha256(self._key.encode("utf-8")).hexdigest()[:16]
        self._token = None
        self._secrets = [self._key, self._secret]
        self._session = session if session is not None else requests.Session()
        if session is None:
            self._session.mount("https://", requests.adapters.HTTPAdapter(max_retries=0))
        self._request_lock = threading.RLock()
        self._last_request = 0.0
        self._quote_lock = threading.Lock()
        self._quote = None
        self._trade = None
        self._book = None
        self._stream_stop = threading.Event()
        self._thread = None
        self._loop = None
        self._socket = None

    def _emit(self, event, **fields):
        if self._emit_callback is not None:
            try:
                self._emit_callback(event, **fields)
            except Exception:
                pass  # 표시 실패 때문에 주문 결과가 바뀌어서는 안 된다.

    def _check_demo(self):
        for key in ("NH_ENV", "NH_ENVIRONMENT"):
            if self._settings.get(key, "DEMO").strip().upper() != "DEMO":
                raise BrokerError("해외 모의 거래 환경만 사용할 수 있습니다.")
        for key, value in self._settings.items():
            if key.startswith("NH_") and (key.endswith("URL") or key.endswith("HOST")) and value.strip():
                address = value.strip().rstrip("/")
                if address not in (HOST, "wss://apidemo.futures.co.kr/trade/ws-stream"):
                    raise BrokerError("모의 서버 이외의 접속 설정은 사용할 수 없습니다.")
        if self.symbol != SYMBOL:
            raise BrokerError("이 실행기는 지정된 마이크로 금 월물만 사용합니다.")

    def _safe_code(self, data, default=""):
        values = _codes(data) if isinstance(data, dict) else []
        code = next((c for c in values if not _success(c)), next((c for c in values if c), default))
        if not isinstance(code, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,40}", code):
            return default or "UNVERIFIED_CODE"
        if any(secret and secret in code for secret in self._secrets):
            return "REDACTED_CODE"
        return code

    def _transport(self, path, body=None, *, method="POST", form=False, before_send=None):
        allowed = {"/auth-service/v1/token", "/permission/v1/web-socket-key", "/trade/v1/overseas/order"}
        allowed.update("/trade/v1/overseas/" + name for name in READ_NAMES)
        if method not in ("GET", "POST") or path not in allowed or (method == "GET") != (path == "/permission/v1/web-socket-key"):
            raise BrokerError("허용되지 않은 통신 요청입니다.")
        with self._request_lock:
            time.sleep(max(0.0, 0.8 - (time.monotonic() - self._last_request)))
            self._last_request = time.monotonic()
            if path == "/trade/v1/overseas/order":
                self._check_demo()
                if not self.enable_orders or not self._token:
                    raise BrokerError("명시적으로 허용한 모의 주문만 전송할 수 있습니다.")
            headers = {"Accept": "application/json"}
            if self._token:
                headers["Authorization"] = "Bearer " + self._token
            kwargs = {"headers": headers, "timeout": (5, 10), "allow_redirects": False}
            if form:
                kwargs["data"] = body
            elif method != "GET":
                kwargs["json"] = body
            if before_send is not None:
                try:
                    permitted = before_send()
                except Exception:
                    raise _EntryExpired("주문 직전의 확인에서 신규 거래를 중단했습니다.") from None
                if permitted is False:
                    raise _EntryExpired("주문 직전의 확인에서 신규 거래를 중단했습니다.")
            try:
                response = self._session.request(method, HOST + path, **kwargs)
                status = int(response.status_code)
                try:
                    data = response.json()
                except Exception:
                    data = None
                if not isinstance(data, dict):
                    data = None
            except Exception:
                self._emit("NH_API", endpoint=path.rsplit("/", 1)[-1], status="TRANSPORT_UNKNOWN", code="TRANSPORT_ERROR")
                raise BrokerError("NH 통신 결과를 확인할 수 없습니다.") from None
            self._emit("NH_API", endpoint=path.rsplit("/", 1)[-1], status=status,
                       code=self._safe_code(data, "OK" if status == 200 else "HTTP_ERROR"))
            return status, data

    def authenticate(self) -> None:
        self._check_demo()
        with self._request_lock:
            status, data = self._transport("/auth-service/v1/token", {
                "grant_type": "client_credentials", "appkey": self._key, "appsecret": self._secret}, form=True)
            token = data.get("access_token") if data else None
            if (status != 200 or not isinstance(token, str) or not token or any(c.isspace() for c in token)
                    or any(not _success(c) for c in _codes(data or {}))
                    or str((data or {}).get("token_type", "Bearer")).lower() != "bearer"
                    or (data or {}).get("scopes") not in (None, "S")):
                raise BrokerError("해외 모의 거래 인증에 실패했습니다.")
            self._token = token
            self._secrets.append(token)

    def _read(self, name, body=None, *, method="POST"):
        if not self._token:
            raise BrokerError("먼저 해외 모의 거래 인증이 필요합니다.")
        path = "/permission/v1/web-socket-key" if name == "web-socket-key" else "/trade/v1/overseas/" + name
        with self._request_lock:
            status, data = self._transport(path, body, method=method)
            if status == 401:
                self.authenticate()
                status, data = self._transport(path, body, method=method)
            if status != 200 or data is None or any(not _success(c) for c in _codes(data)):
                raise BrokerError("NH 조회 응답을 확인할 수 없습니다.")
            return data

    @staticmethod
    def _rows(data):
        if "Occurs1" not in data:
            if "nrec" not in data or _quantity(data["nrec"]) != 0:
                raise BrokerError("조회 응답에서 목록 또는 명시적인 빈 결과를 확인할 수 없습니다.")
            rows = []
        else:
            rows = data["Occurs1"]
        if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
            raise BrokerError("조회 목록의 형식이 올바르지 않습니다.")
        if data.get("nrec") not in (None, "") and _quantity(data["nrec"]) != len(rows):
            raise BrokerError("조회 목록의 건수가 일치하지 않습니다.")
        return rows

    @staticmethod
    def _cursor(data):
        value = str(data.get("nxt_key") or "").strip()
        return "" if not value or set(value) <= {"0"} or set(value) <= {"9"} else value

    def fetch_bars(self, *, now=None, max_pages=3) -> pd.DataFrame:
        if type(max_pages) is not int or not 1 <= max_pages <= 3:
            raise BrokerError("분봉 조회는 한 번에 1~3페이지로 제한합니다.")
        cutoff = _utc(self.clock() if now is None else now)
        local = cutoff.astimezone(KST)
        body = {"exch_cd": "FCME", "sym": SYMBOL,
                "inq_strt_dt": (local - timedelta(days=10)).strftime("%Y%m%d"), "strt_tm": "000000",
                "inq_ed_dt": local.strftime("%Y%m%d"), "ed_tm": local.strftime("%H%M%S"),
                "req_qty": "495", "dcnt": "5", "cidx_yn": "0", "nxt_key": "99999999"}
        rows, seen = [], set()
        for _ in range(max_pages):
            data = self._read("chart-minute", body)
            page = self._rows(data)
            rows.extend(page)
            cursor = self._cursor(data)
            if not cursor or not page:
                break
            if cursor in seen or cursor == body["nxt_key"]:
                raise BrokerError("분봉 조회의 다음 페이지가 반복됐습니다.")
            seen.add(cursor)
            body = {**body, "nxt_key": cursor}
        # 최대 페이지 수는 최근 이력의 크기 제한이며 전체 과거자료 확보를 뜻하지 않는다.
        return parse_bars(rows, now=cutoff)

    def _pages(self, name, body):
        result, cursor, seen = [], "", set()
        for _ in range(20):
            data = self._read(name, {**body, "nxt_key": cursor})
            result.extend(self._rows(data))
            new = self._cursor(data)
            if not new:
                return result
            if new in seen or new == cursor:
                raise BrokerError("계좌 조회의 다음 페이지가 반복됐습니다.")
            seen.add(new)
            cursor = new
        raise BrokerError("계좌 조회의 전체 페이지를 확인하지 못했습니다.")

    def snapshot(self, symbol=SYMBOL) -> dict:
        if symbol != SYMBOL:
            raise BrokerError("이 실행기는 지정된 마이크로 금 월물만 조회합니다.")
        with self._request_lock:
            raw_positions = self._pages("open-interest", {})
            raw_orders = self._pages("order-history", {"inq_div": "0", "trd_div_cd": "0", "prd_cd": ""})
        gross = {"1": 0, "2": 0}
        for row in raw_positions:
            if str(row.get("occurs1_sym") or "").strip() != symbol:
                continue
            side = str(row.get("occurs1_trd_tp") or "").strip()
            if side not in gross:
                raise BrokerError("보유 잔고의 매수·매도 구분이 올바르지 않습니다.")
            gross[side] += _quantity(row.get("occurs1_opint_qty"))
        if gross["1"] and gross["2"]:
            raise BrokerError("같은 종목의 양방향 보유 잔고가 있어 거래를 중단합니다.")
        orders = {}
        for row in raw_orders:
            order = normalize_order(row)
            oid = order["order_id"]
            if oid in orders and order != orders[oid]:
                raise BrokerError("주문 조회의 중복 정보가 서로 다릅니다.")
            orders[oid] = order
        return {"position": gross["1"] - gross["2"], "orders": list(orders.values()),
                "received_at": _utc(self.clock()).isoformat()}

    def _write(self, body, *, entry=False):
        self._check_demo()
        if not self.enable_orders or not self._token:
            raise BrokerError("명시적으로 허용한 모의 주문만 전송할 수 있습니다.")
        try:
            # 주문 경로에서는 인증 갱신이나 POST 재시도를 하지 않는다.
            status, data = self._transport("/trade/v1/overseas/order", body,
                                           before_send=self.before_entry_send if entry else None)
        except _EntryExpired:
            return {"outcome": "REJECTED", "order_id": None, "code": "ENTRY_EXPIRED"}
        except BrokerError:
            return {"outcome": "UNKNOWN", "order_id": None, "code": "TRANSPORT_ERROR"}
        oid = _order_id((data or {}).get("ord_no"))
        code = self._safe_code(data, "OK" if status == 200 else "HTTP_ERROR")
        if oid is not None:
            return {"outcome": "ACK", "order_id": oid, "code": code}
        business = str((data or {}).get("err_cd") or "").strip()
        if status == 200 and business.isdecimal() and int(business) != 0:
            return {"outcome": "REJECTED", "order_id": None, "code": code}
        if data is None:
            code = "RESPONSE_UNVERIFIED"
        elif all(_success(value) for value in _codes(data)):
            code = "ACK_UNVERIFIED"
        return {"outcome": "UNKNOWN", "order_id": None, "code": code}

    def market(self, side, *, closing=False) -> dict:
        self._check_demo()
        if side not in ("LONG", "SHORT") or type(closing) is not bool:
            raise BrokerError("주문의 매수·매도 또는 청산 구분이 올바르지 않습니다.")
        if not self.enable_orders or not self._token:
            raise BrokerError("명시적으로 허용한 모의 주문만 전송할 수 있습니다.")
        with self._request_lock:
            if not closing:
                data = self._read("orderable-quantity", {"sym": SYMBOL, "glb_ord_tp_cd": "1", "ord_pric": "0", "stop_pric": ""})
                field = "new_buy_ord_psb_qty" if side == "LONG" else "new_sel_ord_psb_qty"
                if _quantity(data.get(field)) < 1:
                    return {"outcome": "REJECTED", "order_id": None, "code": "INSUFFICIENT_ORDERABLE"}
            return self._write({"qt_div_cd": "1", "sym": SYMBOL, "trd_div_cd": "1" if side == "LONG" else "2",
                                "glb_ord_tp_cd": "1", "ord_qty": "1", "ord_pric": "0", "stop_pric": "", "org_ord_no": "0"}, entry=not closing)

    def cancel(self, order: dict) -> dict:
        oid = _order_id(order.get("order_id"))
        side = order.get("side")
        if oid is None or order.get("symbol") != SYMBOL or side not in ("LONG", "SHORT"):
            raise BrokerError("취소할 주문의 종목·방향·주문번호가 올바르지 않습니다.")
        remaining = _quantity(order.get("remaining"))
        if remaining == 0:
            return {"outcome": "REJECTED", "order_id": None, "code": "NO_REMAINING_QUANTITY"}
        if remaining != 1:
            raise BrokerError("한 계약 주문만 취소할 수 있습니다.")
        return self._write({"qt_div_cd": "3", "sym": SYMBOL, "trd_div_cd": "1" if side == "LONG" else "2",
                            "glb_ord_tp_cd": "1", "ord_qty": "1", "ord_pric": "0", "stop_pric": "", "org_ord_no": oid})

    def get_quote(self) -> dict | None:
        with self._quote_lock:
            return dict(self._quote) if self._quote is not None else None

    def _disconnected(self):
        with self._quote_lock:
            self._quote = self._trade = self._book = None

    def _handle_market(self, message, received=None):
        if self._stream_stop.is_set():
            return
        received = _utc(self.clock() if received is None else received)
        if not isinstance(message, dict):
            return
        header, body = message.get("header", {}), message.get("body", {})
        if not isinstance(header, dict):
            return
        channel = header.get("action_code")
        if channel not in ("FA", "FB") or not isinstance(body, dict):
            return
        symbols = [str(value).strip() for value in (header.get("action_sym"), body.get("sym")) if value]
        if not symbols or any(value != SYMBOL for value in symbols):
            return
        if channel == "FB":
            # FB 호가에는 검증된 거래소 시각이 없어 로컬 수신 시각을 별도로 기록한다.
            try:
                bid = _number(body.get("bid_pric_1"), positive=True)
                ask = _number(body.get("ask_pric_1"), positive=True)
                if bid > ask:
                    return
            except BrokerError:
                return
            with self._quote_lock:
                if not self._stream_stop.is_set() and (self._book is None or received >= self._book["received"]):
                    self._book = {"bid": bid, "ask": ask, "received": received}
                    self._publish_quote()
            return
        raw_time = str(body.get("ko_exec_tm") or "").strip().zfill(6)
        raw_day = str(body.get("ko_trd_dt") or "").strip()
        try:
            if not re.fullmatch(r"\d{6}", raw_time) or not re.fullmatch(r"\d{8}", raw_day):
                raise ValueError
            observed = datetime.strptime(raw_day + raw_time, "%Y%m%d%H%M%S").replace(tzinfo=KST).astimezone(UTC)
            if observed > received + timedelta(seconds=2) or abs((received - observed).total_seconds()) > 86400:
                raise ValueError
        except ValueError:
            raise BrokerError("실시간 시세의 한국시간을 확인할 수 없습니다.") from None
        with self._quote_lock:
            if self._stream_stop.is_set():
                return
            last = _number(body.get("last_pric"), positive=True)
            if self._trade is None or observed >= self._trade["observed"]:
                self._trade = {"last": last, "observed": observed, "received": received}
                self._publish_quote()

    def _publish_quote(self):
        """호출자는 quote 잠금을 보유한다. FA 체결과 FB 호가의 수신 시각을 함께 제공한다."""
        if self._trade is not None:
            self._quote = {"symbol": SYMBOL, "last": self._trade["last"],
                           "bid": self._book["bid"] if self._book else None,
                           "ask": self._book["ask"] if self._book else None,
                           "book_received_at": self._book["received"].isoformat() if self._book else None,
                           "observed_at": self._trade["observed"].isoformat(),
                           "received_at": self._trade["received"].isoformat(), "connected": True}

    def start_stream(self):
        self._check_demo()
        if not self._token:
            raise BrokerError("실시간 시세를 시작하기 전에 인증이 필요합니다.")
        if self._thread is not None and self._thread.is_alive():
            return
        self._stream_stop.clear()
        self._disconnected()
        self._thread = threading.Thread(target=self._stream_main, name="week06-nh-stream", daemon=True)
        self._thread.start()

    def _stream_main(self):
        try:
            asyncio.run(self._stream_loop())
        except Exception:
            self._emit("NH_STREAM", status="STOPPED", code="STREAM_ERROR")
        finally:
            self._disconnected()
            self._loop = self._socket = None

    async def _stream_loop(self):
        import websockets
        quiet = logging.Logger("week06.nh.private", level=logging.CRITICAL + 1)
        quiet.addHandler(logging.NullHandler())
        quiet.propagate = False
        self._loop = asyncio.get_running_loop()
        failures = 0
        while not self._stream_stop.is_set() and failures < 3:
            self._disconnected()
            try:
                data = await asyncio.to_thread(self._read, "web-socket-key", method="GET")
                if self._stream_stop.is_set():
                    break
                key = data.get("access_key")
                if not isinstance(key, str) or not key or any(char.isspace() for char in key):
                    raise BrokerError("실시간 접속 키를 확인할 수 없습니다.")
                self._secrets.append(key)
                uri = "wss://apidemo.futures.co.kr/trade/ws-stream?" + urlencode({"access_key": key})
                async with websockets.connect(uri, logger=quiet, ping_interval=None, ping_timeout=None,
                                              open_timeout=10, close_timeout=3, max_size=1000000) as socket:
                    self._socket = socket
                    await socket.send(json.dumps({"header": {"api_ver": "1", "action": "0"},
                                                  "body": {"action_code": "session_init", "session_token": self._token}}))
                    while not self._stream_stop.is_set():
                        message = json.loads(await asyncio.wait_for(socket.recv(), timeout=10))
                        if message.get("code") == "pingpong":
                            await socket.send(json.dumps(message))
                            continue
                        if message.get("code") != "INIT" or message.get("msg") != "INIT_SUCCESS":
                            raise BrokerError("실시간 접속 인증을 확인할 수 없습니다.")
                        break
                    if self._stream_stop.is_set():
                        break
                    for channel in ("FA", "FB"):
                        await socket.send(json.dumps({"header": {"api_ver": "1", "action": "A"},
                                                      "body": {"action_code": channel, "action_sym": SYMBOL}}))
                    self._emit("NH_STREAM", status="SUBSCRIBED", code="OK")
                    while not self._stream_stop.is_set():
                        try:
                            message = json.loads(await asyncio.wait_for(socket.recv(), timeout=1))
                        except asyncio.TimeoutError:
                            continue
                        if message.get("code") == "pingpong":
                            await socket.send(json.dumps(message))
                        elif message.get("code") in ("RT_FAIL", "INIT_FAIL"):
                            raise BrokerError("실시간 시세 구독이 거절됐습니다.")
                        else:
                            self._handle_market(message)
            except Exception:
                failures += 1
                self._emit("NH_STREAM", status="DISCONNECTED", code="STREAM_ERROR")
            finally:
                self._socket = None
                self._disconnected()
            if not self._stream_stop.is_set() and failures < 3:
                await asyncio.to_thread(self._stream_stop.wait, min(2 ** failures, 8))

    def stop_stream(self):
        self._stream_stop.set()
        self._disconnected()
        loop, socket = self._loop, self._socket
        if loop is not None and socket is not None and loop.is_running():
            try:
                asyncio.run_coroutine_threadsafe(socket.close(), loop)
            except Exception:
                pass
        if self._thread is not None and self._thread is not threading.current_thread():
            self._thread.join(timeout=5)
