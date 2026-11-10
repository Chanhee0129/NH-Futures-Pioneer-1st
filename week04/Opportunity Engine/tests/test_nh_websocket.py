"""실제 소켓·인증 호출 없이 세션 연결과 수신 경로를 검증한다."""
import asyncio
from datetime import datetime, timedelta
from io import BytesIO
import json
from functools import wraps
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import sys
import socket
import ssl
import unittest
from unittest.mock import Mock, patch
from urllib.error import HTTPError, URLError

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from opportunity.models import KST
from opportunity.nh_websocket import (
    DemoSessionProvider, NHWebSocketClient, StreamConnectionError,
    market_message_only, subscription_messages,
    safe_disconnect_details, _disconnect_details,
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
        self.assertEqual(client.disconnect_details, {"reason": "stream_stopped"})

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
        self.assertEqual(client.disconnect_details["reason"], "subscription_rejected")
        self.assertEqual(client.disconnect_details["phase"], "subscribing")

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
        self.assertEqual(records[-1], first)
        self.assertEqual(client.disconnect_details, first)
        self.assertNotIn("private", json.dumps(records))

    @offline_async
    async def test_callback_failure_and_final_stop_preserve_original_connection_failure(self):
        client, _, _, _, providers = self.build([[{"code": "INIT", "msg": "WRONG_INIT"}]])
        callbacks = []

        def disconnected(at, reason):
            callbacks.append((reason, dict(client.disconnect_details)))
            if reason != "stream_stopped":
                raise RuntimeError("private-callback-error")

        with self.assertRaises(RuntimeError):
            await client.run(lambda *args: self.fail("시세 전달 금지"), disconnected, duration=30)
        self.assertEqual([reason for reason, _ in callbacks], ["session_init_failed", "stream_stopped"])
        first = callbacks[0][1]
        self.assertEqual(first["phase"], "session_init")
        self.assertEqual(first["market_messages"], 0)
        self.assertEqual(client.disconnect_details, first)
        self.assertEqual(callbacks[-1][1], first)
        self.assertEqual(len(providers), 1)
        self.assertNotIn("private", json.dumps(callbacks))

    @offline_async
    async def test_websocket_key_http_error_preserves_authentication_phase_and_status(self):
        client, _, _, connections, _ = self.build([], max_reconnects=0)
        client.session_provider = DemoSessionProvider({"NH_ENV": "DEMO", "NH_ACCESS_TOKEN": "private-token"})
        response = HTTPError("https://private/?access_key=private-key", 401, "private-message", {},
                             BytesIO(b"private-body"))
        records = []
        opener = SimpleNamespace(open=Mock(side_effect=response))
        with patch("opportunity.nh_websocket.request.build_opener", return_value=opener), \
                self.assertRaises(StreamConnectionError):
            await client.run(lambda *args: self.fail("시세 전달 금지"),
                             lambda *args: records.append(dict(client.disconnect_details)), duration=30)
        self.assertEqual(client.disconnect_details["reason"], "authentication_failed")
        self.assertEqual(client.disconnect_details["phase"], "authentication")
        self.assertEqual(client.disconnect_details["http_status"], 401)
        self.assertEqual(client.disconnect_details["market_messages"], 0)
        self.assertEqual(connections, [])
        self.assertEqual(opener.open.call_count, 1)
        self.assertNotIn("private", json.dumps(records))

    @offline_async
    async def test_initialization_and_subscription_error_codes_are_kept_without_message_text(self):
        cases = [
            ([{"code": "EST04", "msg": "private-token private-key"}], "session_init_failed", {"code": "EST04"}),
            ([{"code": "RT_FAIL", "data": {"errorCode": "EST04", "msg": "private-token"}}],
             "session_init_failed", {"errorCode": "EST04"}),
            ([{"code": "INIT", "msg": "private-token", "data": {"errorCode": "EGW023", "body": "private-body"}}],
             "session_init_failed", {"errorCode": "EGW023"}),
            ([{"code": "INIT", "msg": "INIT_SUCCESS"},
              {"code": "RT_FAIL", "data": {"msg_cd": "EST06", "msg": "private-token"}}],
             "subscription_rejected", {"msg_cd": "EST06"}),
        ]
        for frames, reason, codes in cases:
            with self.subTest(reason=reason, codes=codes):
                client, _, _, _, _ = self.build([frames], max_reconnects=0)
                records = []
                with self.assertRaises(StreamConnectionError):
                    await client.run(lambda *args: self.fail("시세 전달 금지"),
                                     lambda *args: records.append(dict(client.disconnect_details)), duration=30)
                self.assertEqual(client.disconnect_details["reason"], reason)
                self.assertEqual(client.disconnect_details["codes"], codes)
                self.assertNotIn("private", json.dumps(records))

    def test_websocket_error_code_allowlist_does_not_parse_free_text(self):
        details = safe_disconnect_details({"reason": "session_init_failed", "codes": {
            "code": "EST04", "rt_cd": "private-token", "msg_cd": "EGW023 private-token",
            "errorCode": "EAU001", "msg": "EST06 private-token", "Authorization": "EST07"}})
        self.assertEqual(details["codes"], {"code": "EST04", "errorCode": "EAU001"})
        self.assertNotIn("private", json.dumps(details))
        self.assertEqual(StreamConnectionError("가짜 오류", codes={"msg": "EGW023"}).codes, {})

    @offline_async
    async def test_failed_init_classifies_server_response_without_exposing_message(self):
        cases = [
            ({"code": "INIT", "msg": "Invalid token FAKE_PRIVATE_SESSION_TOKEN"}, "INIT", False, "invalid_token"),
            ({"code": "INIT", "msg": "JWT signature verification failed FAKE_PRIVATE_SESSION_TOKEN"},
             "INIT", False, "invalid_token"),
            ({"code": "INIT_FAIL", "msg": "접근토큰 인증 실패 FAKE_PRIVATE_SESSION_TOKEN"},
             "INIT_FAIL", False, "invalid_token"),
            ({"code": "INIT", "msg": "INIT_SUCCESS "}, "INIT", True, "unknown"),
            ({"code": "FAKE_PRIVATE_PROTOCOL_CODE", "msg": "FAKE_PRIVATE_SESSION_TOKEN"},
             "OTHER", False, "unknown"),
            ({"data": {"code": "EST04", "msg": "Token expired FAKE_PRIVATE_SESSION_TOKEN"}},
             "MISSING", False, "expired_token"),
            ({"code": "INIT", "msg": {"secret": "FAKE_PRIVATE_SESSION_TOKEN"}, "data": []},
             "INIT", False, "unknown"),
        ]
        for frame, protocol, after_strip, message_kind in cases:
            with self.subTest(protocol=protocol, message_kind=message_kind):
                client, _, sockets, _, providers = self.build([[frame]], max_reconnects=0)
                sockets[0].close_code = 1007
                sockets[0].close_reason = "Invalid token FAKE_PRIVATE_CLOSE_REASON"
                with self.assertRaises(StreamConnectionError):
                    await client.run(lambda *args: self.fail("시세 전달 금지"), lambda *args: None, duration=30)
                details = client.disconnect_details
                self.assertEqual(details["reason"], "session_init_failed")
                diagnostic = details["response_diagnostics"]
                self.assertEqual(diagnostic["protocol_code"], protocol)
                self.assertFalse(diagnostic["init_success_exact"])
                self.assertEqual(diagnostic["init_success_after_strip"], after_strip)
                self.assertEqual(diagnostic["server_message_kind"], message_kind)
                self.assertEqual(diagnostic["response_schema"]["code"],
                                 "missing" if "code" not in frame else "str")
                self.assertEqual(diagnostic["response_schema"]["msg"],
                                 "missing" if "msg" not in frame else "dict" if isinstance(frame["msg"], dict) else "str")
                self.assertEqual(details["close_code"], 1007)
                self.assertEqual(details["close_message_kind"], "invalid_token")
                self.assertEqual(len(providers), 1)
                self.assertEqual(len(sockets[0].sent), 1)
                self.assertNotIn("FAKE_PRIVATE", json.dumps(details))

    def test_response_diagnostic_allowlist_rejects_private_or_malformed_values(self):
        details = safe_disconnect_details({"reason": "session_init_failed", "close_message_kind": "FAKE_PRIVATE_CLOSE",
            "response_diagnostics": {
                "protocol_code": "FAKE_PRIVATE_PROTOCOL", "msg": "FAKE_PRIVATE_MESSAGE",
                "init_success_exact": True, "init_success_after_strip": "FAKE_PRIVATE_BOOL",
                "server_message_kind": "FAKE_PRIVATE_KIND", "private": "FAKE_PRIVATE_FIELD",
                "response_schema": {"code": "str", "msg": "FAKE_PRIVATE_TYPE", "private": "str",
                                    "data.code": "null", "body": {"private": "str"}}}})
        self.assertEqual(details["response_diagnostics"], {
            "init_success_exact": True, "response_schema": {"code": "str", "data.code": "null"}})
        self.assertNotIn("close_message_kind", details)
        self.assertNotIn("FAKE_PRIVATE", json.dumps(details))

    def test_closed_socket_reason_is_classified_without_copying_text(self):
        cases = [("JWT signature verification failed FAKE_PRIVATE_CLOSE", "invalid_token"),
                 ("Token is missing FAKE_PRIVATE_CLOSE", "missing_token"),
                 ("Access key is invalid FAKE_PRIVATE_CLOSE", "invalid_access_key"),
                 ("IP mismatch FAKE_PRIVATE_CLOSE", "ip_mismatch"),
                 ("Too many requests FAKE_PRIVATE_CLOSE", "request_limit_exceeded"),
                 ("Invalid JSON payload FAKE_PRIVATE_CLOSE", "invalid_request"),
                 ("FAKE_PRIVATE_CLOSE", "unknown")]
        for raw, kind in cases:
            with self.subTest(kind=kind):
                socket = SimpleNamespace(close_code=1007, close_reason=raw)
                details = _disconnect_details(StreamConnectionError("고정 안내", reason="session_init_failed"),
                                              "session_init", socket, 0, 0)
                self.assertEqual(details["close_message_kind"], kind)
                self.assertNotIn("FAKE_PRIVATE", json.dumps(details))

    def test_handshake_http_status_is_safe_and_does_not_copy_response_text(self):
        class InvalidStatus(Exception):
            def __init__(self):
                super().__init__("private-token private-header")
                self.response = SimpleNamespace(status_code=403, body=b"private-body", headers={"secret": "private"})
        details = _disconnect_details(InvalidStatus(), "connecting", None, 0, 0)
        self.assertEqual(details["reason"], "handshake_failed")
        self.assertEqual(details["http_status"], 403)
        self.assertEqual(details["phase"], "connecting")
        self.assertNotIn("private", json.dumps(details))
        for status in (True, "401", 99, 600, None):
            with self.subTest(status=status):
                self.assertNotIn("http_status", safe_disconnect_details({"http_status": status}))
                self.assertIsNone(StreamConnectionError("가짜 오류", http_status=status).http_status)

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
    def test_websocket_key_http_body_distinguishes_rate_limit_without_exposing_secrets(self):
        for status, code, reason in ((401, "EGW023", "authentication_failed"),
                                     (401, "EGW036", "request_limit_exceeded"),
                                     (429, "EGW020", "request_limit_exceeded"),
                                     (401, "EGW037", "request_limit_exceeded")):
            with self.subTest(status=status, code=code):
                raw = json.dumps({"errorCode": code, "errorMessage": "FAKE_PRIVATE_SERVER_TEXT",
                                  "access_token": "FAKE_PRIVATE_ACCESS_TOKEN"}).encode()
                body = BytesIO(raw)
                failure = HTTPError("https://private/?access_key=private", status, "private", {}, body)
                opener = SimpleNamespace(open=Mock(side_effect=failure))
                with patch("opportunity.nh_websocket.request.build_opener", return_value=opener), \
                        self.assertRaises(StreamConnectionError) as caught:
                    DemoSessionProvider._http("GET", "/permission/v1/web-socket-key", token="FAKE_PRIVATE_ACCESS_TOKEN")
                self.assertEqual(caught.exception.reason, reason)
                self.assertEqual(caught.exception.codes, {"errorCode": code})
                self.assertEqual(opener.open.call_count, 1)
                self.assertTrue(body.closed)
                details = _disconnect_details(caught.exception, "authentication", None, 0, 0)
                self.assertEqual(details["codes"], {"errorCode": code})
                self.assertNotIn("FAKE_PRIVATE", str(caught.exception) + json.dumps(details))

    def test_authentication_http_and_network_errors_keep_only_fixed_diagnostics(self):
        cases = [
            (HTTPError("https://private/?access_key=private", 401, "private-error", {}, BytesIO(b"private-body")),
             "authentication_failed", 401),
            (URLError(socket.gaierror(11001, "private-dns")), "dns_error", None),
            (URLError(TimeoutError("private-timeout")), "connection_timeout", None),
            (URLError(ssl.SSLError("private-tls")), "tls_error", None),
            (TimeoutError("private-timeout"), "connection_timeout", None),
            (ssl.SSLError("private-tls"), "tls_error", None),
            (OSError("private-network"), "network_error", None),
            (ValueError("private-json"), "authentication_failed", None),
        ]
        for failure, reason, status in cases:
            with self.subTest(reason=reason, failure=type(failure).__name__):
                opener = SimpleNamespace(open=Mock(side_effect=failure))
                with patch("opportunity.nh_websocket.request.build_opener", return_value=opener), \
                        self.assertRaises(StreamConnectionError) as caught:
                    DemoSessionProvider._http("GET", "/permission/v1/web-socket-key", token="private-token")
                self.assertEqual(caught.exception.reason, reason)
                self.assertEqual(caught.exception.http_status, status)
                self.assertEqual(opener.open.call_count, 1)
                self.assertNotIn("private", str(caught.exception))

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
