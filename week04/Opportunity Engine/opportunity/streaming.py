"""국내 주간 KA/KB 이벤트 → 완료 분봉·최신 호가 → 기회 탐지 엔진.

서버에 주기적으로 시세를 요청하지 않는다. 날짜가 없는 exch_tm은 주간 수신일로
해석하며 허용 지연을 검사한다. 첫 부분 봉·누락 봉은 통계에 넣지 않는다.
"""
from __future__ import annotations

from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation
from dataclasses import dataclass
import math

from .models import EngineConfig, MarketLeg, PairSnapshot, parse_time
from .engine import OpportunityEngine


# exch_tm은 초 단위이며 수신 PC와 시계가 완전히 일치하지 않을 수 있다.
# 큰 미래시각은 거절하고, 작은 선행만 별도 유효시각으로 처리한다.
MAX_CLOCK_AHEAD_SECONDS = 1.0


def number(value, name: str, *, integer=False, positive=False):
    if isinstance(value, bool) or value is None:
        raise ValueError(f"invalid_{name}")
    try:
        parsed = Decimal(str(value).strip())
        if not parsed.is_finite() or parsed < 0 or (positive and parsed <= 0):
            raise ValueError()
        if integer and parsed != parsed.to_integral_value():
            raise ValueError()
        result = int(parsed) if integer else float(parsed)
        if not integer and not math.isfinite(result):
            raise ValueError()
        return result
    except (ValueError, InvalidOperation, OverflowError):
        raise ValueError(f"invalid_{name}") from None


def market_frame(message: dict) -> dict | None:
    """허용한 시세 필드만 기록하여 세션·인증 응답이 로그에 섞이지 않게 한다."""
    header, body = message.get("header"), message.get("body")
    if not isinstance(header, dict) or not isinstance(body, dict):
        return None
    code = header.get("action_code")
    if code not in ("KA", "KB"):
        return None
    fields = ("sym", "tick_div", "exch_tm", "last_pric", "exec_qty", "cum_trd_qty") if code == "KA" else (
        "sym", "exch_tm", "bid_pric_1", "ask_pric_1", "bid_qty_1", "ask_qty_1")
    return {"header": {k: header.get(k) for k in ("action_code", "action_sym")},
            "body": {k: body[k] for k in fields if k in body}}


def normalize_message(message: dict, received_at: datetime, symbols,
                      max_delay_seconds: float = 2.0) -> dict | None:
    received_at = parse_time(received_at)
    if not isinstance(message, dict):
        raise ValueError("invalid_message_object")
    header = message.get("header")
    if header is None:
        return None  # 접속·구독 ACK와 pingpong은 통신 클라이언트가 처리한다.
    if not isinstance(header, dict):
        raise ValueError("invalid_message_header")
    code = header.get("action_code")
    if code not in ("KA", "KB"):
        return None
    body = message.get("body")
    if not isinstance(body, dict):
        raise ValueError("invalid_message_body")
    symbol = body.get("sym")
    if not isinstance(symbol, str) or symbol not in symbols or header.get("action_sym") != symbol:
        raise ValueError("stream_symbol_mismatch")
    if code == "KA" and str(body.get("tick_div")) == "0":
        return None
    if code == "KA" and str(body.get("tick_div")) != "1":
        raise ValueError("invalid_tick_div")
    value = str(body.get("exch_tm", ""))
    if len(value) != 6 or not value.isdigit():
        raise ValueError("invalid_exchange_time")
    try:
        exchange = received_at.replace(hour=int(value[:2]), minute=int(value[2:4]),
                                       second=int(value[4:]), microsecond=0)
    except ValueError:
        raise ValueError("invalid_exchange_time") from None
    delay = (received_at - exchange).total_seconds()
    if delay < -MAX_CLOCK_AHEAD_SECONDS:
        raise ValueError("future_stream_message")
    if delay > max_delay_seconds:
        raise ValueError("delayed_stream_message")
    if exchange.weekday() >= 5 or not "090000" <= value <= "154500":
        raise ValueError("outside_domestic_demo_session")
    out = {"kind": "trade" if code == "KA" else "quote", "symbol": symbol,
           "event_time": exchange, "received_at": received_at,
           # 원본 거래소 시각은 분봉 경계·순서 검사에 그대로 사용한다.
           # 선행한 호가가 엔진에 미래 자료로 전달되지 않도록 제한한다.
           "effective_time": min(exchange, received_at)}
    if code == "KA":
        out.update(price=number(body.get("last_pric"), "last_price", positive=True),
                   quantity=number(body.get("exec_qty"), "execution_quantity", integer=True, positive=True),
                   cumulative_quantity=number(body.get("cum_trd_qty"), "cumulative_quantity", integer=True, positive=True))
    else:
        out.update(bid=number(body.get("bid_pric_1"), "best_bid", positive=True),
                   ask=number(body.get("ask_pric_1"), "best_ask", positive=True),
                   bid_qty=number(body.get("bid_qty_1"), "bid_depth", integer=True),
                   ask_qty=number(body.get("ask_qty_1"), "ask_depth", integer=True))
        if out["bid"] >= out["ask"]:
            raise ValueError("crossed_or_locked_quote")
    return out


@dataclass
class MinuteBar:
    end: datetime
    close: float
    volume: int = 0
    complete: bool = True
    boundary_confirmed: bool = False


class StreamOpportunity:
    def __init__(self, config: EngineConfig, emit, *, data_kind="live_market",
                 source="NH_DOMESTIC_DEMO_WS", max_delay_seconds=None):
        if config.bar_seconds != 60:
            raise ValueError("웹소켓 집계는 현재 1분봉만 지원합니다.")
        if max_delay_seconds is None:
            # 명시하지 않으면 설정의 허용 지연을 쓴다. 설정 기본값은 기존과 같은 2초다.
            max_delay_seconds = getattr(config, "max_stream_delay_seconds", 2.0)
        if data_kind not in ("live_market", "recorded_market", "synthetic"):
            raise ValueError("잘못된 데이터 구분입니다.")
        if not 0 < max_delay_seconds <= 10:
            raise ValueError("수신 지연 허용값은 0초 초과 10초 이하여야 합니다.")
        self.config, self.emit = config, emit
        self.engine = OpportunityEngine(config)
        self.symbols = (config.naver.symbol, config.index.symbol)
        self.data_kind, self.source = data_kind, source
        self.max_delay_seconds = max_delay_seconds
        self.bars = {symbol: {} for symbol in self.symbols}
        self.pending_trades = {symbol: [] for symbol in self.symbols}
        self.quotes = {}
        self.last_trade = {}
        self.latest_closed = None
        self.last_clock = None
        self.day = None
        self.finalized_until = None

    def _status(self, now, status, reason, **extra):
        self.emit({"type": "stream", "status": status, "reason": reason,
                   "received_at": now.isoformat(), **extra})

    def _result(self, result, now):
        if result is not None:
            self.emit({"type": "engine", "result": {**result, "observed_at": now.isoformat()}})

    def reset(self, now: datetime, reason: str):
        now = parse_time(now)
        self.bars = {symbol: {} for symbol in self.symbols}
        self.pending_trades = {symbol: [] for symbol in self.symbols}
        self.quotes.clear()
        self.last_trade.clear()
        self.latest_closed = None
        self.last_clock = max(now, self.last_clock) if self.last_clock else now
        self.finalized_until = None
        self._result(self.engine.invalidate_feed(now, reason), now)
        self._status(now, "stream_reset", reason)

    def feed(self, message: dict, received_at: datetime):
        now = parse_time(received_at)
        if self.last_clock and now < self.last_clock:
            self._result(self.engine.invalidate_feed(now, "stream_clock_reversed"), now)
            self._status(now, "invalid_stream_record", "stream_clock_reversed")
            return
        if self.day != now.date():
            if self.day is not None:
                self.reset(now, "stream_session_changed")
            self.day = now.date()
        self.last_clock = now
        if isinstance(message, dict):
            safe = market_frame(message)
            if safe:
                self.emit({"type": "ws_message", "received_at": now.isoformat(), "message": safe})
        try:
            event = normalize_message(message, now, self.symbols, self.max_delay_seconds)
        except ValueError as exc:
            # 손상된 입력이 섞인 구간을 재사용하지 않는다.
            self.reset(now, "invalid_stream_data")
            self._status(now, "invalid_stream_record", str(exc))
            return
        if event is None:
            self.advance(now)
            return
        if event["kind"] == "trade":
            # 같은 초의 체결이 누적량 순서와 다르게 도착할 수 있다.
            # 기존 지연 허용 구간 안에서만 정렬하고, 확정한 과거 봉은 고치지 않는다.
            self.pending_trades[event["symbol"]].append(event)
        else:
            previous = self.quotes.get(event["symbol"])
            if previous and event["event_time"] < previous["event_time"]:
                lag = (previous["event_time"] - event["event_time"]).total_seconds()
                if lag <= self.max_delay_seconds:
                    # 허용 지연 안의 순서 역전은 옛 호가만 버린다. 최신 호가의
                    # 가격·시각을 유지하므로 수신만으로 신선도가 연장되지 않는다.
                    self._status(now, "out_of_order_quote", "older_quote_ignored",
                                 symbol=event["symbol"], lag_seconds=lag,
                                 exchange_time=event["event_time"].isoformat(),
                                 effective_time=event["effective_time"].isoformat(),
                                 latest_exchange_time=previous["event_time"].isoformat(),
                                 latest_effective_time=previous["effective_time"].isoformat())
                    self.advance(now)
                    return
                self.reset(now, "quote_time_reversed")
                return
            self.quotes[event["symbol"]] = event
        finalized = self.advance(now)
        if event["kind"] == "quote" and not finalized and self.latest_closed is not None:
            row = self._snapshot(self.latest_closed, now)
            self.emit({"type": "snapshot", "snapshot": row.to_dict()})
            self._result(self.engine.refresh_quotes(row), now)

    def _flush_trades(self, now):
        watermark = now - timedelta(seconds=self.max_delay_seconds)
        ready = []
        for symbol in self.symbols:
            waiting = []
            for event in self.pending_trades[symbol]:
                # 지연 허용 한계에 정확히 도착하는 같은 초 체결까지 기다린다.
                (ready if event["event_time"] < watermark else waiting).append(event)
            self.pending_trades[symbol] = waiting
        ready.sort(key=lambda event: (event["event_time"], event["symbol"],
                                      event["cumulative_quantity"], event["received_at"]))
        for event in ready:
            if not self._trade(event, now):
                # 초기화가 발생하면 같은 처리 묶음의 나머지도 재사용하지 않는다.
                break

    def _trade(self, event, now):
        symbol = event["symbol"]
        stamp = event["event_time"]
        end = stamp.replace(second=0, microsecond=0) + timedelta(minutes=1)
        previous = self.last_trade.get(symbol)
        if self.finalized_until and end <= self.finalized_until:
            self.reset(now, "trade_after_bar_finalized")
            return False
        added_volume = event["quantity"]
        incomplete = False
        recovered = 0
        if previous:
            if stamp < previous["event_time"] or event["cumulative_quantity"] < previous["cumulative_quantity"]:
                self.reset(now, "trade_sequence_reversed")
                return False
            delta = event["cumulative_quantity"] - previous["cumulative_quantity"]
            if delta == 0:
                self._status(now, "duplicate_trade", "same_cumulative_volume", symbol=symbol)
                return True
            previous_end = previous["event_time"].replace(second=0, microsecond=0) + timedelta(minutes=1)
            previous_bar = self.bars[symbol].get(previous_end)
            same_minute = previous_end == end
            if delta > event["quantity"] and same_minute:
                # 분 내부의 빠진 개별 체결량은 API 누적량 차이로 확인된다.
                # 개별 체결이나 체결 가격을 생성하지 않고 분 거래량만 복구한다.
                added_volume = delta
                recovered = delta - event["quantity"]
            elif delta != event["quantity"]:
                # 분 경계 누락은 어느 분의 거래량·종가인지 확정할 수 없다.
                # 누적 증가보다 큰 체결량도 정합성 오류이므로 복구하지 않는다.
                incomplete = True
                if previous_bar is not None:
                    previous_bar.complete = False
                self.latest_closed = None
                self._result(self.engine.invalidate_feed(now, "missing_trade_ticks"), now)
                self._status(now, "incomplete_bar", "missing_trade_ticks", symbol=symbol)
            elif not same_minute and previous_bar is not None:
                # 다음 분 첫 실제 체결 직전까지 누락이 없어야 종가를 확정한다.
                previous_bar.boundary_confirmed = True
        bar = self.bars[symbol].get(end)
        if bar is None:
            # 연결한 첫 분은 시작부터 보았다는 증거가 없으므로 폐기한다.
            bar = MinuteBar(end, event["price"], complete=previous is not None)
            self.bars[symbol][end] = bar
        if incomplete:
            bar.complete = False
        bar.close = event["price"]
        bar.volume += added_volume
        if recovered:
            self._status(now, "volume_recovered", "same_minute_cumulative_delta", symbol=symbol,
                         delta=added_volume, reported_quantity=event["quantity"],
                         recovered_quantity=recovered, bar_end=end.isoformat())
        self.last_trade[symbol] = event
        return True

    def _snapshot(self, pair, now):
        legs = []
        for symbol, bar in zip(self.symbols, pair):
            quote = self.quotes.get(symbol)
            kwargs = {} if quote is None else {k: quote[k] for k in ("bid", "ask", "bid_qty", "ask_qty")}
            legs.append(MarketLeg(symbol, bar.end, bar.close, bar.volume,
                                  quote_time=quote["effective_time"] if quote else None, **kwargs))
        return PairSnapshot(now, self.data_kind, self.source, *legs)

    def advance(self, now: datetime):
        """내부 시계만 진행한다. 서버에 시세를 요청하지 않는다."""
        now = parse_time(now)
        if self.last_clock and now < self.last_clock:
            self._status(now, "invalid_stream_record", "stream_clock_reversed")
            return False
        self.last_clock = now
        self._flush_trades(now)
        finalized = False
        ends = sorted(set().union(*(values.keys() for values in self.bars.values())))
        for end in ends:
            # 허용 지연만큼 기다려 늦게 도착한 정상 체결을 포함한 뒤 확정한다.
            if now < end + timedelta(seconds=self.max_delay_seconds):
                continue
            pair = tuple(self.bars[symbol].get(end) for symbol in self.symbols)
            reason = None
            if any(bar is None or not bar.complete or bar.volume <= 0 for bar in pair):
                reason = "partial_missing_or_empty_bar"
            elif (now - end).total_seconds() > self.config.max_bar_age_seconds:
                reason = "stale_completed_bar"
            elif not all(bar.boundary_confirmed for bar in pair):
                # 앞 분을 건너뛰고 뒤 분을 먼저 확정하지 않는다.
                break
            for symbol in self.symbols:
                self.bars[symbol].pop(end, None)
            self.finalized_until = end
            if reason:
                self._status(now, "discarded_bar", reason, bar_end=end.isoformat())
                continue
            row = self._snapshot(pair, now)
            self.latest_closed = pair
            self.emit({"type": "snapshot", "snapshot": row.to_dict()})
            self._result(self.engine.update(row), now)
            finalized = True
        self._result(self.engine.advance_time(now), now)
        return finalized
