"""국내 계좌 응답 파서와 주문 매개변수 구성만 제공한다.

출처: week02/run.py에서 현재 국내 실행이 상속해 사용하는 함수·메서드를
동작 변경 없이 추출했다. HTTP 전송·인증·장마감 모멘텀 스케줄러는 포함하지
않으며, 실제 요청은 Opportunity Engine의 DemoPairBroker가 수행한다.
"""


from __future__ import annotations


import re
from datetime import datetime
from decimal import Decimal, InvalidOperation


SOURCE_SHA256 = "802906950a655d8e5c98d7d72cda282e8c0d2d89e4c3680ae297140ff78179c2"


SIDE = {"BUY": "1", "SELL": "2"}


STATUS = {"1", "3", "4", "6", "8", "9"}


class BrokerError(Exception):
    """요청·인증 실패. 메시지는 비밀정보를 포함하지 않습니다."""


class SchemaError(BrokerError):
    """응답 형식을 확정할 수 없어 자동 처리를 중단합니다."""


def response_state(http_status: int, body, *, token: bool = False) -> str:
    if not 200 <= http_status < 300 or not isinstance(body, dict) or not body:
        return "실패"
    success_codes = {"", "0"}
    if token:
        success_codes.add("EGW002")
    for field in ("errorCode", "msg_cd"):
        value = body.get(field)
        if value is not None and str(value).strip() not in success_codes:
            return "응답 코드 확인 필요"
    return "응답 수신"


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


def parse_average_price(row, field):
    """평균가의 부재·0과 스키마 오류를 구분. 일반 체결가로 보완하지 않습니다."""
    if field not in row:
        return {"status": "missing", "value": None, "error": None}
    raw = row[field]
    if raw is None:
        return {"status": "null", "value": None, "error": None}
    reason = None
    if type(raw) not in (str, int, float, Decimal):
        reason = "invalid_type"
    else:
        text = str(raw).strip()
        try:
            number = Decimal(text)
            if not number.is_finite():
                reason = "non_finite"
            elif not re.fullmatch(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?", text):
                reason = "invalid_format"
            elif number < 0:
                reason = "negative_price"
            elif number == 0:
                return {"status": "zero", "value": None, "error": None}
            else:
                return {"status": "positive", "value": str(number), "error": None}
        except (InvalidOperation, ValueError):
            reason = "invalid_format"
    return {"status": "invalid", "value": None, "error": reason}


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
    return response_state(status, normalized, token=token) == "응답 수신"


class DemoBroker:
    """상위 실행기가 제공하는 request·_rows·_ack를 사용하는 계좌 파서."""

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
            average = parse_average_price(row, "occurs1_avg_pric")
            if average["status"] == "invalid":
                self.log.emit("price_validation_error", api="open-interest",
                              field="occurs1_avg_pric", price_status="invalid", reason=average["error"])
            result.append({"symbol": symbol_text(row.get("occurs1_sym")), "side": side,
                "quantity": quantity, "closable": closable,
                "avg_price": average["value"], "raw_avg_price": row.get("occurs1_avg_pric"),
                "avg_price_status": average["status"], "avg_price_error": average["error"]})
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
            # 운영진 확인: avg_exec_pric / per_exec_qty / ptt_exec_cnt는 미사용.
            # 형식 파싱 결과는 감사용으로 보존하되 주문 VWAP/수량 복원에 쓰지 않음.
            raw_avg_exec_price = row.get("occurs1_avg_exec_pric")
            raw_execution_price = row.get("occurs1_exec_pric")
            average = parse_average_price(row, "occurs1_avg_exec_pric")
            if average["status"] == "invalid":
                self.log.emit("price_validation_error", api="order-history",
                              field="occurs1_avg_exec_pric", price_status="invalid", reason=average["error"])
            reported_avg_price = average["value"]
            execution_price = positive_price(raw_execution_price, required=False)
            price = None
            fill_price = execution_price if filled else None
            price_source = "unavailable"
            if filled and execution_price is not None:
                price_source = "single_execution" if filled == 1 else "reported_execution"
            result.append({"id": own_id, "symbol": symbol_text(row.get("occurs1_sym")),
                "side": side, "source": str(row.get("occurs1_med_div") or "").strip() or None,
                "quantity": qty, "filled": filled, "remaining": remaining,
                "cancelled": cancelled, "status": status, "kind": kind, "date": day,
                "avg_price": price if filled else None, "original_id": original_id,
                "raw_avg_exec_price": raw_avg_exec_price, "raw_execution_price": raw_execution_price,
                "avg_exec_price_status": average["status"], "avg_exec_price_error": average["error"],
                "average_field_usage": "unused_provider_confirmed",
                "reported_avg_price": reported_avg_price, "execution_price": execution_price,
                "fill_price": fill_price, "price_source": price_source,
                "exchange_execution_id": str(row.get("occurs1_exch_exec_no") or "").strip() or None,
                "exchange_received_time": exchange_time(row.get("occurs1_exch_rcv_tm")),
                "exchange_filled_time": exchange_time(row.get("occurs1_exch_exec_tm")) if filled else None})
        return result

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
