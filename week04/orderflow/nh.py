"""NH 국내 DEMO 어댑터. week04 Opportunity Engine의 검증된 REST·WS·인증 코드를 재사용한다.

- 주소는 DEMO(apidemo.futures.co.kr) 고정. 실계좌 서버 주소는 코드에 없다.
- 주문은 orders_enabled=True로 만든 브로커에서만 가능하며 시장가 FAS 1건 단위만 허용된다.
- 응답 불명확 시 재전송하지 않는다(UnknownOrderOutcome → 상위에서 신규 주문 차단).
"""
from __future__ import annotations

import asyncio
from datetime import datetime, time as dtime
import importlib.util
from pathlib import Path
import sys

WEEK04 = Path(__file__).resolve().parents[1]
ENGINE = WEEK04 / "trading" / "Opportunity Engine"
if str(ENGINE) not in sys.path:
    sys.path.insert(0, str(ENGINE))

from opportunity import demo_broker as _db  # noqa: E402
from opportunity import nh_websocket as _ws  # noqa: E402
from opportunity.app_token import AppTokenSessionProvider, AppTokenError  # noqa: E402
from opportunity.environment import parse_environment  # noqa: E402
from opportunity.models import KST  # noqa: E402

BrokerError = _db.BrokerError
BrokerNotSent = _db.BrokerNotSent
BrokerRejected = _db.BrokerRejected
UnknownOrderOutcome = _db.UnknownOrderOutcome

# 조회 전용 엔드포인트만 추가한다(주문 계열 MUTATIONS는 변경하지 않음).
for _name in ("product-detail", "price-all-futures", "price-bid"):
    _db.PATHS.setdefault(_name, "/trade/v1/domestic/" + _name)

# KB 5단계 호가·총잔량 필드를 기록 대상에 추가한다(공식 명세 /trade/v1/KB 필드명).
_KB_EXTRA = {f"{side}_{kind}_{level}" for side in ("ask", "bid") for kind in ("pric", "qty")
             for level in range(1, 6)} | {"ask_qty", "bid_qty"}
_ws.MARKET_FIELDS["KB"] = set(_ws.MARKET_FIELDS["KB"]) | _KB_EXTRA


def load_env(path: Path) -> dict:
    """키 값은 메모리에만 둔다. NH_ENV=DEMO가 아니면 거부한다."""
    text = Path(path).read_bytes().decode("utf-8-sig")
    env = parse_environment(text)  # NH 인증 필드만 반환
    for line in text.splitlines():  # Claude 설정은 별도로 읽는다(값 출력 없음)
        key, sep, value = line.strip().partition("=")
        if sep and key.strip() in ("ANTHROPIC_API_KEY", "ANTHROPIC_MODEL"):
            env[key.strip()] = value.strip().strip("'\"")
    if str(env.get("NH_ENV", "DEMO")).strip().upper() != "DEMO":
        raise ValueError("NH_ENV는 DEMO만 허용")
    env["NH_ENV"] = "DEMO"
    return env


def make_provider(env: dict, *, use_app_token: bool):
    nh_env = {k: env[k] for k in ("NH_ENV", "NH_APP_KEY", "NH_APP_SECRET") if k in env}
    if use_app_token:
        provider = AppTokenSessionProvider(nh_env)
        provider.get_access_token()  # 앱 토큰 유효성 즉시 확인(만료면 AppTokenError)
        return provider
    return _ws.DemoSessionProvider(environ=nh_env, transport=_db.ReadOnlyHTTP(timeout=10).auth)


class OrderflowBroker(_db.DemoPairBroker):
    """단일 상품 브로커. 주문 허용 시간창을 설정값으로 받는다(수능일 등 특별 거래시간)."""

    def __init__(self, *, provider, orders_enabled=False, order_window=("09:00", "15:35"), emit=None):
        super().__init__(session_provider=provider, orders_enabled=orders_enabled,
                         max_order_quantity=1, emit=emit)
        self.window = tuple(dtime.fromisoformat(v) for v in order_window)

    def _check_mutation_clock(self):
        current = self._now()
        if current.date() != self.order_day or current.weekday() >= 5:
            raise BrokerNotSent("trading_day_changed_or_weekend")
        if not self.window[0] <= current.time() < self.window[1]:
            raise BrokerNotSent("outside_order_window")

    # ---- 조회 ----
    def product_detail(self):
        body = self.request("product-detail", {})
        return body.get("Occurs1") or []

    def futures_board(self, prd: str):
        body = self.request("price-all-futures", {"prd": prd})
        return body.get("Occurs1") or []

    def price_snapshot(self, symbol: str) -> dict:
        body = self.request("price", {"sym": symbol})
        keep = ("sym_exch", "sym_nm", "last_pric", "ask_pric", "bid_pric", "trd_qty", "pd_trd_qty",
                "opint", "up", "lo", "lst_trd_dt", "rem_dy", "mltplr", "pd_sett_pric", "open_pric")
        return {k: body.get(k) for k in keep}


class BookStream:
    """한 종목 KA+KB 구독. NHWebSocketClient의 세션·구독·핑퐁 처리를 그대로 사용한다."""

    def __init__(self, symbol: str, provider, *, max_reconnects=5):
        # 생성자는 두 종목을 요구하므로 임시로 만든 뒤 구독 목록만 단일 종목으로 교체한다.
        client = _ws.NHWebSocketClient([symbol, symbol + "X"], session_provider=provider,
                                       max_reconnects=max_reconnects)
        client.subscriptions = [{"header": {"api_ver": "1", "action": "A"},
                                 "body": {"action_code": ch, "action_sym": symbol}} for ch in ("KA", "KB")]
        client.expected = {(ch, symbol) for ch in ("KA", "KB")}
        self.client = client

    def run(self, on_message, on_disconnect, duration: float, on_idle=None):
        return asyncio.run(self.client.run(on_message, on_disconnect, duration=duration, on_idle=on_idle))


def now_kst() -> datetime:
    return datetime.now(KST)
