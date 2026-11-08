"""실제 소켓·인증 호출 없이 세션 연결과 수신 경로를 검증한다."""
import asyncio
from datetime import datetime, timedelta
import json
from functools import wraps
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from opportunity.models import KST
from opportunity.nh_websocket import (
    DemoSessionProvider, NHWebSocketClient, StreamConnectionError,
    market_message_only, subscription_messages,
)


SYMBOLS = ["TEST_NAVER", "TEST_INDEX"]


def acknowledgements():
    return [{"code": "INIT", "msg": "INIT_SUCCESS"}] + [
        {"code": "RT_INIT", "data": row["body"]} for row in subscription_messages(SYMBOLS)
    ]


def market():
    return {"header": {"action_code": "KA", "action_sym": SYMBOLS[0]},
            "body": {"sym": SYMBOLS[0], "tick_div": "1", "exch_tm": "090100",
                     "last_pric": "1000", "exec_qty": "1", "cum_trd_qty": "101"}}


class Clock:
    def __init__(self):
        self.seconds = 0.0
        self.delays = []

    def monotonic(self):
        return self.seconds

    def now(self):
        return datetime(2026, 11, 9, 9, 1, tzinfo=KST) + timedelta(seconds=self.seconds)

    async def sleep(self, delay):
        self.delays.append(delay)
        self.seconds += delay


class FakeSocket:
    def __init__(self, messages, clock):
        self.messages = list(messages)
        self.clock = clock
        self.sent = []
        self.closed = False

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        self.closed = True

    async def send(self, value):
        self.sent.append(value)

    async def recv(self):
        if not self.messages:
            raise AssertionError("가상 수신 자료가 소진됐습니다.")
        value = self.messages.pop(0)
        self.clock.seconds += 0.1
        if isinstance(value, BaseException):
            raise value
        return value if isinstance(value, str) else json.dumps(value)


def offline_async(function):
    """Windows 이벤트 루프 자체가 만드는 OS 소켓도 사용하지 않는 상태 흐름 검증."""
    @wraps(function)
    def execute(*args, **kwargs):
        async def immediate_wait(awaitable, timeout):
            return await awaitable

        async def immediate_thread(callable, *items, **named):
            return callable(*items, **named)

        with patch("opportunity.nh_websocket.asyncio.wait_for", immediate_wait), \
                patch("opportunity.nh_websocket.asyncio.to_thread", immediate_thread):
            coroutine = function(*args, **kwargs)
            try:
                coroutine.send(None)
            except StopIteration as finished:
                return finished.value
            finally:
                coroutine.close()
            raise AssertionError("가짜 연결 외의 비동기 I/O 대기가 발생했습니다.")
    return execute


class ClientTests(unittest.TestCase):
    def build(self, streams, *, max_reconnects=2):
        clock = Clock()
        sockets = [FakeSocket(messages, clock) for messages in streams]
        connections, providers = [], []

        def connect(uri, **kwargs):
            connections.append((uri, kwargs))
            return sockets[len(connections) - 1]

        def provide():
            providers.append(1)
            return "private-token", f"private-key-{len(providers)}"

        client = NHWebSocketClient(SYMBOLS, session_provider=provide,
                                  connect_factory=connect, clock=clock.now,
                                  monotonic=clock.monotonic, sleep=clock.sleep,
                                  max_reconnects=max_reconnects)
        return client, clock, sockets, connections, providers

    @offline_async
    async def test_session_and_four_subscriptions_precede_market_delivery(self):
        sequence = acknowledgements()
        sequence.insert(1, market())  # 구독 확인 전 자료는 넘기지 않는다.
        sequence.append(market())
        client, clock, sockets, connections, providers = self.build([sequence])
        received, disconnected = [], []

        def on_message(message, at):
            received.append(message)
            clock.seconds = 31

        result = await client.run(on_message, lambda at, reason: disconnected.append(reason), duration=30)
        self.assertEqual(len(received), 1)
        self.assertEqual(result["orders_sent"], 0)
        self.assertEqual(result["received_market_messages"], 1)
        self.assertEqual(len(providers), 1)
        sent = [json.loads(row) for row in sockets[0].sent]
        self.assertEqual(sent[0]["body"]["action_code"], "session_init")
        self.assertEqual(sent[1:], subscription_messages(SYMBOLS))
        self.assertTrue(connections[0][0].startswith("wss://apidemo.futures.co.kr/trade/ws-stream?"))
        self.assertTrue(connections[0][1]["ssl"].check_hostname)
        self.assertTrue(sockets[0].closed)
        self.assertEqual(disconnected[-1], "stream_stopped")

    @offline_async
    async def test_pingpong_is_echoed_without_becoming_market_data(self):
        ping = '{"code":"pingpong", "msg":"pingpong"}'
        client, clock, sockets, _, _ = self.build([acknowledgements() + [ping, market()]])
        received = []

        def on_message(message, at):
            received.append(message)
            clock.seconds = 31

        await client.run(on_message, lambda *args: None, duration=30)
        self.assertEqual(sockets[0].sent[-1], ping)
        self.assertEqual(len(received), 1)

    @offline_async
    async def test_idle_timeout_only_advances_local_clock_without_new_requests(self):
        client, clock, sockets, _, providers = self.build([
            acknowledgements() + [asyncio.TimeoutError(), market()]
        ])
        idle = []

        def on_message(message, at):
            clock.seconds = 31

        await client.run(on_message, lambda *args: None, duration=30, on_idle=idle.append)
        self.assertEqual(len(idle), 1)
        self.assertEqual(len(sockets[0].sent), 5)
        self.assertEqual(len(providers), 1)

    @offline_async
    async def test_subscription_failure_resets_before_fresh_key_and_resubscription(self):
        first = [{"code": "INIT", "msg": "INIT_SUCCESS"}, {"rt_cd": "RT_FAIL"}]
        client, clock, sockets, connections, providers = self.build([first, acknowledgements() + [market()]])
        failures = []

        def on_message(message, at):
            clock.seconds = 31

        await client.run(on_message, lambda at, reason: failures.append(reason), duration=30)
        self.assertEqual(len(providers), 2)
        self.assertNotEqual(connections[0][0], connections[1][0])
        self.assertIn("구독", failures[0])
        self.assertEqual(clock.delays, [1])
        self.assertTrue(all(s.closed for s in sockets))
        self.assertEqual(len(sockets[1].sent), 5)

    @offline_async
    async def test_failure_message_does_not_disclose_exception_credentials(self):
        secret = "private-token private-key-1"
        client, _, _, _, _ = self.build([[RuntimeError(secret)]], max_reconnects=0)
        reasons = []
        with self.assertRaises(StreamConnectionError) as caught:
            await client.run(lambda *args: None, lambda at, reason: reasons.append(reason), duration=30)
        self.assertNotIn("private-token", str(caught.exception))
        self.assertFalse(any("private-key" in reason or "private-token" in reason for reason in reasons))

    @offline_async
    async def test_mismatching_body_symbol_never_reaches_engine(self):
        message = market()
        message["body"]["sym"] = "WRONG"
        client, _, _, _, _ = self.build([acknowledgements() + [message]], max_reconnects=0)
        received = []
        with self.assertRaises(StreamConnectionError):
            await client.run(lambda *args: received.append(args), lambda *args: None, duration=30)
        self.assertEqual(received, [])


class SessionProviderTests(unittest.TestCase):
    def test_existing_token_only_requests_one_use_websocket_key(self):
        calls = []

        def transport(method, path, body=None, token=None):
            calls.append((method, path, body, token))
            return {"access_key": "fake-key"}

        provider = DemoSessionProvider({"NH_ENV": "DEMO", "NH_ACCESS_TOKEN": "Bearer fake-token"}, transport)
        self.assertEqual(provider(), ("fake-token", "fake-key"))
        self.assertEqual(calls, [("GET", "/permission/v1/web-socket-key", None, "fake-token")])

    def test_missing_credentials_or_real_mode_do_not_call_transport(self):
        for env in ({}, {"NH_ENV": "REAL", "NH_ACCESS_TOKEN": "fake-token"}):
            with self.subTest(env=env):
                def forbidden(*args, **kwargs):
                    self.fail("인증 요청이 실행되면 안 됩니다.")
                with self.assertRaises(StreamConnectionError):
                    DemoSessionProvider(env, forbidden)()

    def test_market_record_allowlist_drops_session_and_unknown_fields(self):
        message = market()
        message["access_key"] = "secret"
        message["header"]["session_token"] = "secret"
        message["body"]["authorization"] = "secret"
        cleaned = market_message_only(message)
        self.assertNotIn("secret", json.dumps(cleaned))
        self.assertEqual(cleaned["body"]["cum_trd_qty"], "101")


if __name__ == "__main__":
    unittest.main()
