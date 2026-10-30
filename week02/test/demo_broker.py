"""국내 모의계좌 전용 주문·조회 연결부. 실행하거나 인증하는 부작용 없이 가져옵니다.

응답 근거: PetterChanHyuk/nh-futures-open-api의 domestic_account.py 및
배포 ZIP tests/fixtures/nh/domestic_{order,order-history,open-interest}/paper.
수량은 소수형 문자열, 거래소 시각은 HHMMSS 또는 HHMMSSmmm입니다.
시장가에는 FAS만 사용합니다(샘플 validate.py: FOK/FAK는 오류 5039).
"""
from __future__ import annotations

import json
import re
import time
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation
from urllib import error, parse, request

import test_api as api

BASE_URL = "https://apidemo.futures.co.kr"
PATHS = {name: "/trade/v1/domestic/" + name for name in (
    "price", "price-bid", "open-interest", "order-history", "orderable-quantity", "order", "cancel")}
MUTATIONS = {"order", "cancel"}
SIDE = {"BUY": "1", "SELL": "2"}
STATUS = {"1", "3", "4", "6", "8", "9"}


class BrokerError(Exception):
    """요청·인증 실패. 메시지는 비밀정보를 포함하지 않습니다."""


class SchemaError(BrokerError):
    """응답 형식을 확정할 수 없어 자동 처리를 중단합니다."""


class OrderRejected(BrokerError):
    """명시적인 업무 오류를 받았습니다. 체결 여부는 조회로 대조합니다."""


class UnknownOrderOutcome(BrokerError):
    """주문 결과를 확정할 수 없습니다. 같은 주문을 다시 보내면 안 됩니다."""


def count(value, label="수량"):
    text = str(value).strip()
    if isinstance(value, bool) or not re.fullmatch(r"[0-9]+(?:\.[0-9]+)?", text):
        raise SchemaError(label + " 형식 오류")
    number = Decimal(text)
    if not number.is_finite() or number != number.to_integral_value() or number > 1_000_000_000:
        raise SchemaError(label + " 범위 오류")
    return int(number)


def positive_price(value, required=True):
    try:
        number = Decimal(str(value).strip())
    except (InvalidOperation, ValueError):
        number = Decimal("NaN")
    if number.is_finite() and number > 0:
        return str(number)
    if required:
        raise SchemaError("가격 응답 확인 필요")
    return None


def exchange_time(value):
    text = str(value or "").strip()
    if not text or set(text) == {"0"}:
        return None
    if not re.fullmatch(r"[0-9]{6}(?:[0-9]{3})?", text):
        raise SchemaError("거래소 시각 형식 확인 필요")
    try:
        datetime.strptime(text[:6], "%H%M%S")
    except ValueError:
        raise SchemaError("거래소 시각 범위 오류") from None
    return text[:2] + ":" + text[2:4] + ":" + text[4:6] + ("." + text[6:] if len(text) == 9 else "")


def identifier(value):
    text = str(value or "").strip()
    if not re.fullmatch(r"[0-9]{1,20}", text) or set(text) == {"0"}:
        raise SchemaError("유효한 주문번호가 없습니다.")
    return text.zfill(10)


def symbol_text(value):
    text = str(value or "").strip()
    if not re.fullmatch(r"[A-Za-z0-9]{6,20}", text):
        raise SchemaError("종목코드 확인 필요")
    return text


def succeeded(status, body, *, token=False):
    if not isinstance(body, dict):
        return False
    normalized = dict(body)
    for field in ("errorCode", "msg_cd"):
        value = str(body.get(field) or "").strip()
        if value and set(value) == {"0"}:
            normalized[field] = "0"
    return api.response_state(status, normalized, token=token) == "응답 수신"


def demo_post(path, payload, authorization=None):
    """호스트·경로 고정, 리다이렉트 금지, 자동 재전송 없음."""
    if path not in {api.TOKEN_PATH, *PATHS.values()}:
        raise BrokerError("허용하지 않은 모의 API 경로")
    headers = {"Accept": "application/json"}
    if path == api.TOKEN_PATH:
        headers["Content-Type"] = "application/x-www-form-urlencoded"
        data = parse.urlencode(payload).encode("utf-8")
    else:
        if not authorization:
            raise BrokerError("인증되지 않았습니다.")
        headers.update({"Content-Type": "application/json", "Authorization": authorization})
        data = json.dumps(payload).encode("utf-8")
    req = request.Request(BASE_URL + path, data=data, headers=headers, method="POST")
    opener = request.build_opener(api.NoRedirect())
    try:
        response = opener.open(req, timeout=5)
    except error.HTTPError as exc:
        response = exc
    with response:
        raw = response.read(2_000_001)
        status = response.code
    if len(raw) > 2_000_000:
        raise SchemaError("응답 크기 제한 초과")
    return status, json.loads(raw)


class DemoBroker:
    def __init__(self, log, *, transport=None, now=None, sleep=time.sleep, settings=None,
                 max_order_quantity=1):
        if type(max_order_quantity) is not int or not 1 <= max_order_quantity <= 20:
            raise BrokerError("주문 수량 상한은 1~20의 정수여야 합니다.")
        self.max_order_quantity = max_order_quantity
        self.log = log
        self.transport = transport or demo_post
        self.now = now or (lambda: datetime.now(api.KST))
        self.sleep = sleep
        self.settings = settings
        self.authorization = None
        self.expires_at = None
        self.requests_attempted = 0
        self.orders_sent = 0
        self.last_request = {}

    def connect(self):
        if self.settings is None:
            self.settings = api.read_settings()
        problem = api.settings_problem(self.settings)
        if problem:
            raise BrokerError(problem)
        self.log.secrets = tuple(dict.fromkeys((*self.log.secrets,
            self.settings["NH_APP_KEY"], self.settings["NH_APP_SECRET"])))
        self.ensure_token(30)
        return self

    def ensure_token(self, min_valid_seconds=30):
        margin = timedelta(seconds=max(0, min_valid_seconds))
        if self.authorization and self.expires_at and self.expires_at > self.now() + margin:
            return
        if not self.settings or api.settings_problem(self.settings):
            raise BrokerError("국내 모의 인증 설정이 필요합니다.")
        started = self.now()
        self.requests_attempted += 1
        try:
            status, body = self.transport(api.TOKEN_PATH, {
                "grant_type": "client_credentials", "appkey": self.settings["NH_APP_KEY"],
                "appsecret": self.settings["NH_APP_SECRET"],
            })
        except Exception:
            raise BrokerError("모의 토큰 발급 요청 실패") from None
        if not succeeded(status, body, token=True):
            raise BrokerError("모의 토큰 발급 응답 실패")
        token = body.get("access_token")
        if not isinstance(token, str) or not token or "\n" in token or "\r" in token:
            raise SchemaError("접근토큰 형식 확인 필요")
        self.log.secrets = tuple(dict.fromkeys((*self.log.secrets, token)))
        candidates = []
        raw = str(body.get("expires_at") or "").strip()
        if raw:
            for fmt in ("%Y-%m-%d %H:%M:%S", "%Y%m%d%H%M%S"):
                try:
                    candidates.append(datetime.strptime(raw, fmt).replace(tzinfo=api.KST))
                    break
                except ValueError:
                    continue
            if not candidates:
                try:
                    parsed = datetime.fromisoformat(raw)
                    candidates.append(parsed.replace(tzinfo=api.KST) if parsed.tzinfo is None else parsed)
                except ValueError:
                    pass
        try:
            ttl = count(body.get("expires_in"), "토큰 유효기간")
            candidates.append(started + timedelta(seconds=ttl))
        except SchemaError:
            pass
        if not candidates or min(candidates) <= self.now() + margin:
            raise SchemaError("토큰 만료 시각이 없거나 유효기간이 부족합니다.")
        kind = str(body.get("token_type") or "Bearer").strip()
        if kind.lower() != "bearer":
            raise SchemaError("지원하지 않는 토큰 유형")
        self.authorization = "Bearer " + token
        self.expires_at = min(candidates)
        self.log.emit("broker_authenticated", expires_at=self.expires_at.isoformat())

    def request(self, name, payload):
        if name not in PATHS:
            raise BrokerError("허용하지 않은 모의 API 요청")
        if name in MUTATIONS:
            allowed = {"sym", "trd_div", "ord_qty", "ord_tp_cd", "ord_pric", "exec_cnd_cd"} if name == "order" else {"sym", "trd_div", "ord_qty", "org_ord_no"}
            if set(payload) != allowed or payload.get("trd_div") not in {"1", "2"}:
                raise BrokerError("허용하지 않은 시험 주문 매개변수")
            quantity = count(payload.get("ord_qty"), "주문 수량")
            if not 1 <= quantity <= self.max_order_quantity or payload["ord_qty"] != str(quantity):
                raise BrokerError("주문 수량은 설정한 상한 이내의 양의 정수여야 합니다.")
            symbol_text(payload.get("sym"))
            if name == "order" and (payload["ord_tp_cd"], payload["ord_pric"], payload["exec_cnd_cd"]) != ("2", "0", "1"):
                raise BrokerError("시장가 FAS만 사용할 수 있습니다.")
            if name == "cancel":
                identifier(payload.get("org_ord_no"))
        self.ensure_token(10)
        self.log.emit("broker_request", api=name, sent_at=self.now().isoformat())
        self.requests_attempted += 1
        if name == "order":
            self.orders_sent += 1
        started = time.perf_counter()
        self.last_request = {"api": name, "sent_at": self.now().isoformat(timespec="milliseconds"), "received_at": None, "elapsed_ms": None}
        try:
            status, body = self.transport(PATHS[name], payload, self.authorization)
        except (Exception, KeyboardInterrupt):
            if name in MUTATIONS:
                exc = UnknownOrderOutcome("주문 응답 미확인: 주문내역 대조 필요")
                exc.sent_at = self.last_request["sent_at"]
                raise exc from None
            raise BrokerError("모의 조회 요청 실패: " + name) from None
        self.last_request.update(received_at=self.now().isoformat(timespec="milliseconds"), elapsed_ms=round((time.perf_counter()-started)*1000, 3))
        codes = api.public_codes(body) if isinstance(body, dict) else {}
        try:
            self.log.emit("broker_response", api=name, http_status=status, codes=codes,
                sent_at=self.last_request["sent_at"], received_at=self.last_request["received_at"], elapsed_ms=self.last_request["elapsed_ms"])
        except Exception:
            if name in MUTATIONS:
                exc = UnknownOrderOutcome("주문 응답 후 기록 실패: 주문내역 대조 필요")
                exc.sent_at = self.last_request["sent_at"]
                raise exc from None
            raise BrokerError("조회 응답 기록 실패") from None
        if not succeeded(status, body):
            if name in MUTATIONS:
                if isinstance(body, dict) and 200 <= status < 300 and codes:
                    raise OrderRejected("주문 업무 응답 오류: " + json.dumps(codes))
                exc = UnknownOrderOutcome("주문 응답 상태 미확인: 주문내역 대조 필요")
                exc.sent_at = self.last_request["sent_at"]
                raise exc
            raise BrokerError("조회 응답 오류: " + name)
        return body

    def _rows(self, name, payload):
        rows, seen, key = [], set(), ""
        for _ in range(50):
            body = self.request(name, {**payload, "nxt_key": key})
            if "nrec" not in body or not isinstance(body.get("nxt_key"), str):
                raise SchemaError("계좌 조회 외곽 형식 확인 필요")
            n = count(body["nrec"], "응답 건수")
            part = body.get("Occurs1", [] if n == 0 else None)
            if not isinstance(part, list) or len(part) != n or not all(isinstance(r, dict) for r in part):
                raise SchemaError("계좌 조회 행·건수 불일치")
            rows.extend(part)
            key = body["nxt_key"].strip()
            if not key:
                return rows
            if key in seen:
                raise SchemaError("계좌 연속조회 키 반복")
            seen.add(key)
            self.sleep(1)
        raise SchemaError("계좌 연속조회 제한 초과")

    def positions(self):
        result = []
        for row in self._rows("open-interest", {}):
            side = {"1": "BUY", "2": "SELL"}.get(str(row.get("occurs1_trd_div", "")).strip())
            if side is None:
                raise SchemaError("잔고 매매방향 확인 필요")
            quantity = count(row.get("occurs1_opint_qty"))
            closable = count(row.get("occurs1_cls_psb_qty"))
            if closable > quantity:
                raise SchemaError("청산가능수량이 잔고수량보다 큽니다.")
            result.append({"symbol": symbol_text(row.get("occurs1_sym")), "side": side,
                "quantity": quantity, "closable": closable,
                "avg_price": positive_price(row.get("occurs1_avg_pric"), required=quantity > 0)})
        return result

    def orders(self):
        result = []
        payload = {"trd_div": "0", "exec_div": "0", "trd_tm_div_cd": "1", "ord_div_cd": "0"}
        for row in self._rows("order-history", payload):
            side = {"1": "BUY", "2": "SELL"}.get(str(row.get("occurs1_trd_div", "")).strip())
            status = str(row.get("occurs1_ord_sts", "")).strip()
            kind = str(row.get("occurs1_ord_div_cd", "")).strip()
            if side is None or status not in STATUS or kind not in {"1", "2", "3"}:
                raise SchemaError("주문 방향·상태·구분 코드 확인 필요")
            qty = count(row.get("occurs1_ord_qty"))
            filled = count(row.get("occurs1_exec_qty"))
            remaining = count(row.get("occurs1_rem_ord_qty"))
            cancelled = count(row.get("occurs1_cxl_qty"))
            if filled > qty or remaining > qty or cancelled > qty:
                raise SchemaError("주문 수량 관계 확인 필요")
            if kind == "1" and filled + remaining + cancelled > qty:
                raise SchemaError("신규 주문 체결·잔량·취소수량 합계 오류")
            if kind == "1" and status in {"3", "4", "6"} and filled + remaining + cancelled != qty:
                raise SchemaError("확인된 체결·잔량·취소수량의 합계가 주문 수량과 다릅니다.")
            if kind == "1" and status == "6" and filled == 0:
                raise SchemaError("체결 상태에 체결 수량이 없습니다.")
            day = str(row.get("occurs1_trd_dt", "")).strip()
            try:
                if not re.fullmatch(r"[0-9]{8}", day):
                    raise ValueError
                datetime.strptime(day, "%Y%m%d")
            except ValueError:
                raise SchemaError("주문 거래일 확인 필요") from None
            own_id = identifier(row.get("occurs1_ord_no"))
            original = str(row.get("occurs1_org_ord_no") or "").strip()
            original_id = identifier(original) if original and set(original) != {"0"} else None
            if original_id == own_id:
                original_id = None
            # 평균가가 없는 다계약 응답도 원본 체결가를 보존하되 VWAP로 간주하지 않습니다.
            raw_avg_exec_price = row.get("occurs1_avg_exec_pric")
            raw_execution_price = row.get("occurs1_exec_pric")
            reported_avg_price = positive_price(raw_avg_exec_price, required=False)
            execution_price = positive_price(raw_execution_price, required=False)
            price = reported_avg_price or (execution_price if filled == 1 else None)
            fill_price = (reported_avg_price or execution_price) if filled else None
            price_source = "unavailable"
            if filled and reported_avg_price is not None:
                price_source = "reported_average"
            elif filled and execution_price is not None:
                price_source = "single_execution" if filled == 1 else "reported_execution"
            result.append({"id": own_id, "symbol": symbol_text(row.get("occurs1_sym")),
                "side": side, "source": str(row.get("occurs1_med_div") or "").strip() or None,
                "quantity": qty, "filled": filled, "remaining": remaining,
                "cancelled": cancelled, "status": status, "kind": kind, "date": day,
                "avg_price": price if filled else None, "original_id": original_id,
                "raw_avg_exec_price": raw_avg_exec_price, "raw_execution_price": raw_execution_price,
                "reported_avg_price": reported_avg_price, "execution_price": execution_price,
                "fill_price": fill_price, "price_source": price_source,
                "exchange_execution_id": str(row.get("occurs1_exch_exec_no") or "").strip() or None,
                "exchange_received_time": exchange_time(row.get("occurs1_exch_rcv_tm")),
                "exchange_filled_time": exchange_time(row.get("occurs1_exch_exec_tm")) if filled else None})
        return result

    def _ack(self, body):
        try:
            order_id = identifier(body.get("ord_no"))
        except SchemaError:
            exc = UnknownOrderOutcome("주문번호 미확인: 주문내역 대조 필요")
            exc.sent_at = self.last_request.get("sent_at")
            raise exc from None
        return {"id": order_id, **self.last_request}

    def send_order(self, symbol, side, quantity=1):
        if side not in SIDE or type(quantity) is not int or not 1 <= quantity <= self.max_order_quantity:
            raise BrokerError("주문 수량은 설정한 상한 이내의 양의 정수여야 합니다.")
        symbol = symbol_text(symbol)
        body = self.request("order", {"sym": symbol, "trd_div": SIDE[side],
            "ord_tp_cd": "2", "ord_qty": str(quantity), "ord_pric": "0", "exec_cnd_cd": "1"})
        return {**self._ack(body), "symbol": symbol, "side": side, "quantity": quantity}

    def cancel_order(self, order):
        side = order.get("side")
        remaining = count(order.get("remaining"), "취소 수량")
        if side not in SIDE or not 1 <= remaining <= self.max_order_quantity:
            raise BrokerError("설정한 상한 이내의 확인된 미체결 잔량만 취소할 수 있습니다.")
        original = identifier(order.get("id"))
        body = self.request("cancel", {"sym": symbol_text(order.get("symbol")),
            "trd_div": SIDE[side], "ord_qty": str(remaining), "org_ord_no": original})
        return {**self._ack(body), "original_id": original}

    def orderable(self, symbol, side, price):
        if side not in SIDE:
            raise BrokerError("주문가능수량 조회 방향 오류")
        body = self.request("orderable-quantity", {"ord_sts": "1", "rt_tp": "2",
            "sym": symbol_text(symbol), "trd_div": SIDE[side], "ord_pric": positive_price(price)})
        return count(body.get("ord_psb_qty"), "신규 주문가능수량")
