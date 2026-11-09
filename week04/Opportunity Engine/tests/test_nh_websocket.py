"""실제 소켓·인증 호출 없이 세션 연결과 수신 경로를 검증한다."""
import asyncio
from datetime import datetime, timedelta
import json
from functools import wraps
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from opportunity.models import KST
from opportunity.nh_websocket import (
    DemoSessionProvider, NHWebSocketClient, StreamConnectionError,
    market_message_only, subscription_messages,
    safe_disconnect_details,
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
        self.assertIsNone(connections[0][1]["ping_interval"])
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
        self.assertEqual(failures[0], "subscription_rejected")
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

    @offline_async
    async def test_close_codes_and_phase_are_recorded_without_private_reason(self):
        class ConnectionClosedError(Exception):
            def __init__(self):
                super().__init__("private-token private-key-1 https://server/?access_key=private-key-1")
                self.rcvd = SimpleNamespace(code=1002, reason="private-server-close-reason")
                self.sent = SimpleNamespace(code=1002, reason="private-client-close-reason")

        client, _, sockets, _, _ = self.build([
            acknowledgements() + [market(), ConnectionClosedError()]
        ], max_reconnects=0)
        sockets[0].close_code = 1002
        records = []
        def disconnected(at, reason):
            records.append(dict(client.disconnect_details))
        with self.assertRaises(StreamConnectionError):
            await client.run(lambda *args: None, disconnected, duration=30)
        first = records[0]
        self.assertEqual(first["reason"], "connection_closed")
        self.assertEqual(first["exception_type"], "ConnectionClosedError")
        self.assertEqual(first["phase"], "streaming")
        self.assertEqual(first["received_close_code"], 1002)
        self.assertEqual(first["sent_close_code"], 1002)
        self.assertEqual(first["market_messages"], 1)
        self.assertGreater(first["connected_seconds"], 0)
        self.assertEqual(records[-1], {"reason": "stream_stopped"})
        self.assertNotIn("private", json.dumps(records))

    @offline_async
    async def test_authentication_failure_preserves_stage_without_exception_text(self):
        client, _, _, connections, _ = self.build([], max_reconnects=0)
        def fail():
            raise StreamConnectionError("private-token private-key-1")
        client.session_provider = fail
        records = []
        with self.assertRaises(StreamConnectionError):
            await client.run(lambda *args: None,
                             lambda *args: records.append(dict(client.disconnect_details)), duration=30)
        self.assertEqual(records[0]["reason"], "authentication_failed")
        self.assertEqual(records[0]["phase"], "authentication")
        self.assertEqual(records[0]["exception_type"], "StreamConnectionError")
        self.assertEqual(connections, [])
        self.assertNotIn("private", json.dumps(records))

    def test_disconnect_allowlist_drops_untrusted_fields_and_invalid_codes(self):
        cleaned = safe_disconnect_details({
            "reason": "connection_closed", "exception_type": "private-class-name",
            "received_close_code": "1002 private-key", "sent_close_code": True,
            "connected_seconds": float("nan"), "close_reason": "private-token",
            "url": "https://private/?access_key=private-key", "phase": "streaming",
        })
        self.assertEqual(cleaned, {"reason": "connection_closed", "phase": "streaming"})
        self.assertEqual(safe_disconnect_details({"reason": "private-token"}),
                         {"reason": "stream_disconnected"})

    def test_disconnect_details_survive_replay_and_old_records_remain_supported(self):
        import run
        from opportunity.synthetic import demo_config
        with TemporaryDirectory() as directory:
            folder = Path(directory)
            config = folder / "config.json"
            config.write_text(json.dumps(demo_config().to_dict()), encoding="utf-8")
            rows = [
                {"received_at": "2026-11-09T09:01:00+09:00", "event": "disconnect",
                 "reason": "connection_closed", "exception_type": "ConnectionClosedError",
                 "received_close_code": 1002, "connected_seconds": 20.1,
                 "phase": "streaming", "close_reason": "private-token"},
                {"received_at": "2026-11-09T09:01:01+09:00", "event": "disconnect",
                 "reason": "stream_disconnected"},
            ]
            data = folder / "frames.jsonl"
            data.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
            output, _ = run.execute_ws_replay(SimpleNamespace(config=config, input=data,
                                                             output=folder / "output", synthetic=True))
            replayed = [json.loads(line) for line in (output / "ws_messages.jsonl").read_text(encoding="utf-8").splitlines()]
            self.assertEqual(replayed[0]["reason"], "connection_closed")
            self.assertEqual(replayed[0]["received_close_code"], 1002)
            self.assertEqual(replayed[1]["reason"], "stream_disconnected")
            self.assertNotIn("private-token", json.dumps(replayed))


class SessionProviderTests(unittest.TestCase):
    def test_rest_and_repeated_websocket_connections_share_token_but_not_keys(self):
        calls = []
        def transport(method, path, body=None, token=None):
            calls.append((method, path, token))
            if method == "POST":
                return {"access_token": "shared-fake-token"}
            return {"access_key": f"single-use-key-{len(calls)}"}
        provider = DemoSessionProvider({"NH_ENV": "DEMO", "NH_APP_KEY": "fake-app",
                                        "NH_APP_SECRET": "fake-secret"}, transport)
        self.assertEqual(provider.get_access_token(), "shared-fake-token")
        self.assertEqual(len(calls), 1)  # 과거분봉용 토큰 조회는 WS 키를 발급하지 않는다.
        first, second = provider(), provider()
        self.assertEqual(first[0], second[0])
        self.assertNotEqual(first[1], second[1])
        self.assertEqual([call[0] for call in calls], ["POST", "GET", "GET"])
        self.assertTrue(all(call[2] == "shared-fake-token" for call in calls[1:]))

    def test_documented_lifetime_refreshes_once_before_expiry(self):
        now, issues = [100.0], []
        def transport(method, path, body=None, token=None):
            issues.append(method)
            return {"access_token": f"fake-token-{len(issues)}", "expires_in": "100"}
        provider = DemoSessionProvider({"NH_APP_KEY": "fake", "NH_APP_SECRET": "fake"}, transport,
                                       monotonic=lambda: now[0])
        first = provider.get_access_token()
        now[0] = 189
        self.assertEqual(provider.get_access_token(), first)
        now[0] = 190
        self.assertNotEqual(provider.get_access_token(), first)
        self.assertEqual(issues, ["POST", "POST"])

    def test_missing_expiry_does_not_invent_lifetime_and_force_refresh_is_single_request(self):
        now, issues = [0.0], []
        def transport(method, path, body=None, token=None):
            issues.append(method)
            return {"access_token": f"fake-token-{len(issues)}"}
        provider = DemoSessionProvider({"NH_APP_KEY": "fake", "NH_APP_SECRET": "fake"}, transport,
                                       monotonic=lambda: now[0])
        first = provider.get_access_token()
        now[0] = 1000000
        self.assertEqual(provider.get_access_token(), first)
        self.assertNotEqual(provider.get_access_token(force_refresh=True), first)
        self.assertEqual(issues, ["POST", "POST"])

    def test_failed_refresh_never_returns_previous_token(self):
        calls = []
        def transport(method, path, body=None, token=None):
            calls.append(method)
            return {"access_token": "old-fake-token"} if len(calls) == 1 else {}
        provider = DemoSessionProvider({"NH_APP_KEY": "fake", "NH_APP_SECRET": "fake"}, transport)
        provider.get_access_token()
        with self.assertRaises(StreamConnectionError):
            provider.get_access_token(force_refresh=True)
        self.assertIsNone(provider._cached_token)
        self.assertEqual(calls, ["POST", "POST"])

    def test_supplied_token_never_switches_to_app_credentials_for_refresh(self):
        def forbidden(*args, **kwargs):
            self.fail("고정 제공 토큰에서 자동 APP 인증으로 바뀌면 안 됩니다.")
        provider = DemoSessionProvider({"NH_ENV": "DEMO", "NH_ACCESS_TOKEN": "Bearer fixed-fake-token",
                                        "NH_APP_KEY": "other-fake-app", "NH_APP_SECRET": "other-fake-secret"}, forbidden)
        self.assertEqual(provider.get_access_token(), "fixed-fake-token")
        with self.assertRaises(StreamConnectionError):
            provider.get_access_token(force_refresh=True)

    def test_websocket_key_failures_do_not_reissue_cached_access_token(self):
        calls = []
        def transport(method, path, body=None, token=None):
            calls.append(method)
            if method == "POST":
                return {"access_token": "fake-token"}
            raise StreamConnectionError("가짜 접속키 발급 실패")
        provider = DemoSessionProvider({"NH_APP_KEY": "fake", "NH_APP_SECRET": "fake"}, transport)
        for _ in range(2):
            with self.assertRaises(StreamConnectionError):
                provider()
        self.assertEqual(calls, ["POST", "GET", "GET"])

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
