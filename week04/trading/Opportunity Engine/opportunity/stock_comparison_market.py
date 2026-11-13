"""세 주식선물의 동일 월물 선택과 읽기 전용 시세 비교 경계."""
from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal, InvalidOperation
import json
import re
from urllib import request

from .daily_history import DailyHistoryHTTP
from .diagnostics import DiagnosticFailure, JSON_LIMIT, _filtered, _json_object, _reject_server_error
from .models import parse_time
from .nh_websocket import DEMO_HTTP


PRICE_PATH = "/trade/v1/domestic/price"
STOCK_NAMES = ("NAVER", "삼성전자", "SK하이닉스")
_ALIASES = {"NAVER": "NAVER", "네이버": "NAVER", "삼성전자": "삼성전자",
            "SK하이닉스": "SK하이닉스", "하이닉스": "SK하이닉스"}
_SYMBOL = re.compile(r"A[A-Z0-9]{7}\Z")
_STOCK_NAME = re.compile(r"(NAVER|네이버|삼성전자|SK하이닉스|하이닉스)F([0-9]{6})(?:\(([0-9]+(?:\.[0-9]+)?)\))?\Z")
_INDEX_NAME = re.compile(r"미니코스피(?:200)?F([0-9]{6})(?:\(([0-9]+(?:\.[0-9]+)?)\))?\Z")
_CONTRACT_LABEL = re.compile(r".+F([0-9]{6})(?:\(([0-9]+(?:\.[0-9]+)?)\))?\Z")


def _fail(category):
    raise DiagnosticFailure(category)


def _month(value):
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}", value):
        _fail("comparison_invalid_contract_month")
    try:
        date(int(value[:4]), int(value[5:]), 1)
    except ValueError:
        _fail("comparison_invalid_contract_month")
    return value.replace("-", "")


def _expiry(value):
    if not isinstance(value, str):
        _fail("comparison_invalid_expiry")
    try:
        if re.fullmatch(r"[0-9]{8}", value):
            return date(int(value[:4]), int(value[4:6]), int(value[6:]))
        if re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
            return date.fromisoformat(value)
    except ValueError:
        pass
    _fail("comparison_invalid_expiry")


def _number(value, *, positive=False, integer=False):
    if value is None or isinstance(value, bool):
        return None
    try:
        result = Decimal(str(value).strip())
        if (not result.is_finite() or result < 0 or result > Decimal("1e20")
                or (positive and result <= 0) or (integer and result != result.to_integral_value())):
            return None
        return result
    except (InvalidOperation, ValueError, TypeError):
        return None


def _compact(value):
    return re.sub(r"\s+", "", value).upper() if isinstance(value, str) else ""


def _stock_name(value):
    match = _STOCK_NAME.fullmatch(_compact(value))
    if not match:
        return None
    multiplier = _number(match[3], positive=True)
    if match[3] is not None and multiplier is None:
        return None
    return _ALIASES[match[1]], match[2], multiplier


def master_name_diagnostics(master_text, contract_month):
    """공개 마스터의 대상 월물 식별 필드만 제한해 남긴다. 원문 전체는 저장하지 않는다."""
    month = _month(contract_month)
    fields_by_index = {1: "instrument_type", 2: "instrument_class", 4: "expiry_label",
                       5: "session", 7: "product_group", 8: "symbol", 9: "alternate_symbol",
                       10: "primary_name", 11: "secondary_name", 17: "multiplier_label",
                       22: "repeated_symbol"}
    result = {"matched_rows": 0, "rows": [], "truncated": False}
    if not isinstance(master_text, str):
        return result
    for line_number, line in enumerate(master_text.splitlines(), 1):
        fields = [field.strip() for field in line.split(";")]
        if len(fields) < 12:
            continue
        parsed = [_stock_name(fields[index]) for index in (10, 11)]
        if not any(item is not None and item[1] == month for item in parsed):
            continue
        result["matched_rows"] += 1
        if len(result["rows"]) >= 24:
            result["truncated"] = True
            continue
        row = {name: fields[index] for index, name in fields_by_index.items() if index < len(fields)}
        result["rows"].append({"row_number": line_number, "field_count": len(fields),
                               **_filtered(row, fields_by_index.values())})
    return result


def discover_stock_contracts(master_text, contract_month):
    """공개 마스터에서 이름·월물·코드가 일치하는 일반 주간 선물만 고른다."""
    month = _month(contract_month)
    if not isinstance(master_text, str):
        _fail("comparison_invalid_master")
    found = {}
    raw_by_symbol = {}
    for line in master_text.splitlines():
        fields = tuple(value.strip() for value in line.split(";"))
        if len(fields) < 12:
            continue
        parsed = _stock_name(fields[10])
        alternate = _stock_name(fields[11])
        # 옵션·캘린더 스프레드는 F 이름 규격과 구분한다.
        relevant = [item for item in (parsed, alternate) if item is not None and item[1] == month]
        if not relevant:
            continue
        if (len(fields) != 26 or fields[1] != "F" or fields[2] != "1"
                or fields[5] != "day" or fields[7] != "STKFBASE"):
            _fail("comparison_master_layout_mismatch")
        # NAVER의 두 표기가 같았다는 관측을 모든 종목의 필드 규칙으로 일반화하지 않는다.
        # 첫 이름을 정확히 식별하고, 보조 이름이 해석되는 경우에만 모순을 검사한다.
        if parsed is None or parsed[1] != month:
            _fail("comparison_master_name_mismatch")
        if alternate is not None and alternate[:2] != parsed[:2]:
            _fail("comparison_master_name_mismatch")
        secondary_label = _CONTRACT_LABEL.fullmatch(_compact(fields[11]))
        if secondary_label is not None and secondary_label[1] != month:
            _fail("comparison_master_name_mismatch")
        symbol = fields[8]
        if not _SYMBOL.fullmatch(symbol) or not (symbol == fields[9] == fields[22]):
            _fail("comparison_master_symbol_mismatch")
        expiry = _expiry(fields[4])
        if expiry.strftime("%Y%m") != month:
            _fail("comparison_master_expiry_mismatch")
        multiplier = _number(fields[17], positive=True)
        if multiplier is None:
            _fail("comparison_master_multiplier_mismatch")
        name_multipliers = [parsed[2]]
        if secondary_label is not None and secondary_label[2] is not None:
            name_multipliers.append(_number(secondary_label[2], positive=True))
            if name_multipliers[-1] is None:
                _fail("comparison_master_multiplier_mismatch")
        if any(value is not None and value != multiplier for value in name_multipliers):
            _fail("comparison_master_multiplier_mismatch")
        if symbol in raw_by_symbol and raw_by_symbol[symbol] != fields:
            _fail("comparison_master_conflicting_rows")
        raw_by_symbol[symbol] = fields
        name = parsed[0]
        if name in found and found[name]["symbol"] != symbol:
            _fail("comparison_master_ambiguous_contract")
        found[name] = {"name": name, "symbol": symbol, "contract_month": contract_month,
                       "expiry_date": expiry.isoformat(), "master_multiplier": float(multiplier)}
    if set(found) != set(STOCK_NAMES):
        _fail("comparison_master_missing_contract")
    if len({item["symbol"] for item in found.values()}) != 3:
        _fail("comparison_master_ambiguous_contract")
    return [found[name] for name in STOCK_NAMES]


class ComparisonHTTP(DailyHistoryHTTP):
    """설정된 두 종목으로 시작하고 검증된 세 주식·한 지수만 확장 허용한다."""

    def allow_compared_symbols(self, contracts, index_symbol):
        if (not isinstance(contracts, (list, tuple)) or len(contracts) != 3
                or not isinstance(index_symbol, str) or not _SYMBOL.fullmatch(index_symbol)
                or not index_symbol.startswith("A05") or index_symbol not in self.symbols):
            _fail("comparison_symbols_not_allowed")
        if not all(isinstance(item, dict) for item in contracts):
            _fail("comparison_symbols_not_allowed")
        if [item.get("name") for item in contracts] != list(STOCK_NAMES):
            _fail("comparison_symbols_not_allowed")
        symbols = [item.get("symbol") for item in contracts]
        if any(not isinstance(symbol, str) or not _SYMBOL.fullmatch(symbol) for symbol in symbols):
            _fail("comparison_symbols_not_allowed")
        if len(set(symbols + [index_symbol])) != 4:
            _fail("comparison_symbols_not_allowed")
        months = {item.get("contract_month") for item in contracts}
        if len(months) != 1:
            _fail("comparison_symbols_not_allowed")
        month = _month(contracts[0].get("contract_month"))
        for item in contracts:
            if (_expiry(item.get("expiry_date")).strftime("%Y%m") != month
                    or _number(item.get("master_multiplier"), positive=True) is None):
                _fail("comparison_symbols_not_allowed")
        self.symbols = frozenset(symbols + [index_symbol])

    def fetch_quote(self, symbol, token):
        if (not isinstance(symbol, str) or symbol not in self.symbols
                or not isinstance(token, str) or not token.strip()):
            _fail("request_not_allowed")
        req = request.Request(DEMO_HTTP + PRICE_PATH,
                              data=json.dumps({"sym": symbol}).encode("utf-8"),
                              headers={"Accept": "application/json", "Content-Type": "application/json",
                                       "Authorization": "Bearer " + token}, method="POST")
        return _json_object(self._read(req, JSON_LIMIT))


def parse_quote(response, contract, *, collected_at):
    """확인된 계약과 현재가 응답을 대조하고 공개 수치만 반환한다."""
    if not isinstance(response, dict) or not isinstance(contract, dict):
        _fail("comparison_invalid_quote")
    _reject_server_error(response)
    for key in ("errorCode", "code"):
        value = response.get(key)
        if value is not None and value != "" and not (not isinstance(value, bool) and re.fullmatch(r"0+", str(value))):
            _fail("server_error")
    symbol = contract.get("symbol")
    if not isinstance(symbol, str) or not _SYMBOL.fullmatch(symbol) or response.get("sym_exch") != symbol:
        _fail("comparison_quote_symbol_mismatch")
    month = _month(contract.get("contract_month"))
    expected_expiry = _expiry(contract.get("expiry_date"))
    if expected_expiry.strftime("%Y%m") != month or _expiry(response.get("lst_trd_dt")) != expected_expiry:
        _fail("comparison_quote_expiry_mismatch")
    kind = contract.get("kind", "stock")
    if kind == "stock":
        name = contract.get("name")
        parsed = _stock_name(response.get("sym_nm"))
        if name not in STOCK_NAMES or parsed is None or parsed[:2] != (name, month):
            _fail("comparison_quote_name_mismatch")
        expected_multiplier = _number(contract.get("master_multiplier"), positive=True)
        name_multiplier = parsed[2]
    elif kind == "index":
        name = "미니코스피200"
        parsed = _INDEX_NAME.fullmatch(_compact(response.get("sym_nm")))
        if not symbol.startswith("A05") or parsed is None or parsed[1] != month:
            _fail("comparison_quote_name_mismatch")
        expected_multiplier = _number(contract.get("configured_multiplier", contract.get("multiplier")), positive=True)
        name_multiplier = _number(parsed[2], positive=True)
    else:
        _fail("comparison_invalid_contract_kind")
    if expected_multiplier is None:
        _fail("comparison_invalid_contract_multiplier")
    if name_multiplier is not None and name_multiplier != expected_multiplier:
        _fail("comparison_quote_multiplier_mismatch")
    multiplier = _number(response.get("mltplr"), positive=True)
    if multiplier is not None and multiplier != expected_multiplier:
        _fail("comparison_quote_multiplier_mismatch")
    try:
        stamp = parse_time(collected_at)
        if not isinstance(stamp, datetime) or stamp.tzinfo is None:
            raise ValueError()
    except (TypeError, ValueError, AttributeError):
        _fail("comparison_invalid_collection_time")
    flags = []
    result = {"status": "available", "identity_verified": True, "name": name, "symbol": symbol,
              "contract_month": contract["contract_month"], "expiry_date": expected_expiry.isoformat(),
              "collected_at": stamp.isoformat(), "exchange_timestamp": None,
              "freshness_verified": False, "quote_kind": "snapshot", "quality_flags": flags}
    fields = (("last_price", "last_pric", True, False), ("bid_price", "bid_pric", True, False),
              ("ask_price", "ask_pric", True, False), ("volume", "trd_qty", False, True),
              ("previous_volume", "pd_trd_qty", False, True), ("open_interest", "opint", False, True))
    numbers = {}
    for target, source, positive, integer in fields:
        value = _number(response.get(source), positive=positive, integer=integer)
        numbers[target] = value
        result[target] = None if value is None else int(value) if integer else float(value)
        if value is None:
            flags.append(target + "_missing_or_invalid")
    result["multiplier"] = float(multiplier) if multiplier is not None else None
    if multiplier is None:
        flags.append("multiplier_missing_or_invalid")
    last, bid, ask = (numbers[field] for field in ("last_price", "bid_price", "ask_price"))
    result["notional_krw"] = float(last * multiplier) if last is not None and multiplier is not None else None
    result["bid_ask_spread_bps"] = None
    if bid is not None and ask is not None:
        if ask > bid:
            result["bid_ask_spread_bps"] = float((ask - bid) / ((ask + bid) / 2) * 10000)
        else:
            flags.append("crossed_or_locked_quote")
    if flags:
        result["status"] = "partial"
    return result
