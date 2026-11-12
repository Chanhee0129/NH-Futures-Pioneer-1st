"""외부 연결 없이 Claude 전송 경계와 응답 검증을 확인한다."""
from copy import deepcopy
import io
import json
import socket
import threading
import time
import traceback
import unittest
from unittest.mock import Mock, patch
from urllib import error

from week04.trading.llm_decision import anthropic_provider as provider


SCHEMA = {"type": "object", "properties": {"answer": {"type": "string", "minLength": 1}},
          "required": ["answer"], "additionalProperties": False}
API_KEY = "sk-ant-test-only-not-a-real-key"


def response_body(**changes):
    return {"type": "message", "role": "assistant", "model": provider.DEFAULT_MODEL,
            "stop_reason": "end_turn", "content": [{"type": "text", "text": '{"answer":"ok"}'}],
            "usage": {"input_tokens": 1000, "output_tokens": 200,
                      "cache_read_input_tokens": 0, "cache_creation_input_tokens": 0}, **changes}


class Response(io.BytesIO):
    def __init__(self, body=None, *, status=200, url=provider.API_URL, raw=None):
        super().__init__(json.dumps(body if body is not None else response_body()).encode() if raw is None else raw)
        self.status, self.url = status, url

    def getcode(self):
        return self.status

    def geturl(self):
        return self.url


class AnthropicProviderTests(unittest.TestCase):
    def setUp(self):
        self.connection_block = patch.object(socket, "create_connection", side_effect=AssertionError("network forbidden"))
        self.connection_block.start()
        self.addCleanup(self.connection_block.stop)

    def complete(self, **changes):
        return provider.complete_messages(api_key=API_KEY, system="간단히 판단하세요.", payload={"symbol": "synthetic"},
                                          schema=SCHEMA, timeout=1, **changes)

    def test_success_sends_fixed_endpoint_schema_version_and_no_tools(self):
        opener = Mock()
        opener.open.return_value = Response()
        with patch.object(provider.request, "build_opener", return_value=opener) as build:
            result = self.complete()
        opener.open.assert_called_once()
        req = opener.open.call_args.args[0]
        body = json.loads(req.data)
        self.assertEqual(req.full_url, provider.API_URL)
        self.assertEqual(req.get_header("X-api-key"), API_KEY)
        self.assertEqual(req.get_header("Anthropic-version"), "2026-10-21")
        self.assertEqual(body["model"], "claude-sonnet-5-5")
        self.assertEqual(body["max_tokens"], 4096)
        self.assertEqual(body["thinking"], {"type": "between_tools"})
        self.assertEqual(body["output_config"]["effort"], "low")
        self.assertEqual(body["output_config"]["format"]["type"], "json_schema")
        self.assertNotIn("tools", body)
        self.assertNotIn("temperature", body)
        self.assertNotIn(API_KEY, req.data.decode())
        self.assertIsNone(build.call_args.args[0].redirect_request(req, None, 302, "redirect", {}, "https://invalid.example"))
        self.assertEqual(result.output, {"answer": "ok"})
        self.assertEqual(result.model, provider.DEFAULT_MODEL)
        self.assertAlmostEqual(result.estimated_cost_usd, 0.004)
        self.assertGreaterEqual(result.latency_seconds, 0)
        self.assertLessEqual(opener.open.call_args.kwargs["timeout"], 1)

    def test_schema_constraints_move_to_description_without_mutating_original(self):
        schema = deepcopy(SCHEMA)
        schema["properties"].update({
            "minimum": {"type": "number", "minimum": 0, "exclusiveMaximum": 10},
            "empty_ids": {"type": "array", "items": {"type": "string"}, "maxItems": 0},
            "three": {"type": "array", "items": {"type": "string"}, "minItems": 3},
            "when": {"type": "string", "format": "date-time"},
            "special": {"type": "string", "format": "unsupported-format"},
        })
        original = deepcopy(schema)
        converted = provider.prepare_schema(schema)
        self.assertEqual(schema, original)
        self.assertIn("minimum", converted["properties"])
        self.assertNotIn("minimum", converted["properties"]["minimum"])
        self.assertIn('"minimum":0', converted["properties"]["minimum"]["description"])
        self.assertNotIn("maxItems", converted["properties"]["empty_ids"])
        self.assertIn('"maxItems":0', converted["properties"]["empty_ids"]["description"])
        self.assertNotIn("minItems", converted["properties"]["three"])
        self.assertEqual(converted["properties"]["when"]["format"], "date-time")
        self.assertNotIn("format", converted["properties"]["special"])

    def test_only_completed_plain_json_object_is_accepted(self):
        cases = [
            {"stop_reason": stop} for stop in ("max_tokens", "refusal", "tool_use", "pause_turn", None)
        ] + [
            {"content": [{"type": "tool_use", "text": '{"answer":"ok"}'}]},
            {"content": [{"type": "refusal", "text": '{"answer":"ok"}'}]},
            {"content": [{"type": "thinking", "thinking": "hidden"}, {"type": "text", "text": '{"answer":"ok"}'}]},
            {"content": [{"type": "text", "text": '[]'}]},
            {"content": [{"type": "text", "text": '{"answer":NaN}'}]},
            {"content": [{"type": "text", "text": '{"answer":1e10000}'}]},
            {"content": [{"type": "text", "text": '{"answer":1,"answer":2}'}]},
            {"content": [{"type": "text", "text": '```json\n{}\n```'}]},
            {"model": "claude-opus-5-5"}, {"usage": {}},
            {"usage": {"input_tokens": True, "output_tokens": 1}},
        ]
        for changes in cases:
            with self.subTest(changes=changes), patch.object(provider.request, "build_opener") as build:
                build.return_value.open.return_value = Response(response_body(**changes))
                with self.assertRaises(provider.AnthropicProviderError):
                    self.complete()
                build.return_value.open.assert_called_once()

    def test_http_transport_errors_are_sanitized_and_never_retried(self):
        for status, code in ((302, "redirect_blocked"), (401, "authentication_failed"), (429, "rate_limited"), (503, "server_error")):
            raw = io.BytesIO((API_KEY + " private upstream failure").encode())
            exc = error.HTTPError(provider.API_URL, status, API_KEY, {}, raw)
            with self.subTest(status=status), patch.object(provider.request, "build_opener") as build:
                build.return_value.open.side_effect = exc
                with self.assertRaises(provider.AnthropicProviderError) as caught:
                    self.complete()
                self.assertEqual(caught.exception.code, code)
                self.assertNotIn(API_KEY, "".join(traceback.format_exception(caught.exception)))
                self.assertTrue(raw.closed)
                build.return_value.open.assert_called_once()
        with patch.object(provider.request, "build_opener") as build:
            build.return_value.open.side_effect = error.URLError(API_KEY)
            with self.assertRaises(provider.AnthropicProviderError) as caught:
                self.complete()
            self.assertEqual(caught.exception.code, "transport_error")
            self.assertNotIn(API_KEY, "".join(traceback.format_exception(caught.exception)))

    def test_absolute_timeout_returns_without_waiting_for_slow_transport(self):
        release, finished = threading.Event(), threading.Event()
        def delayed_open(*args, **kwargs):
            try:
                release.wait(2)
                return Response()
            finally:
                finished.set()
        with patch.object(provider.request, "build_opener") as build:
            build.return_value.open.side_effect = delayed_open
            started = time.monotonic()
            try:
                with self.assertRaises(provider.AnthropicProviderError) as caught:
                    provider.complete_messages(api_key=API_KEY, system="test", payload={}, schema=SCHEMA, timeout=0.03)
                self.assertEqual(caught.exception.code, "timeout")
                self.assertLess(time.monotonic() - started, 0.5)
                build.return_value.open.assert_called_once()
            finally:
                release.set()
                self.assertTrue(finished.wait(1))

    def test_oversize_and_redirected_success_are_rejected(self):
        for response in (Response(raw=b"x" * (provider.MAX_RESPONSE_BYTES + 1)), Response(url="https://invalid.example")):
            with self.subTest(response=response), patch.object(provider.request, "build_opener") as build:
                build.return_value.open.return_value = response
                with self.assertRaises(provider.AnthropicProviderError):
                    self.complete()
                self.assertTrue(response.closed)

    def test_cache_usage_pricing_and_unknown_cost(self):
        usage = {"input_tokens": 1000, "output_tokens": 200, "cache_read_input_tokens": 1000,
                 "cache_creation_input_tokens": 2000,
                 "cache_creation": {"ephemeral_5m_input_tokens": 1000, "ephemeral_1h_input_tokens": 1000}}
        with patch.object(provider.request, "build_opener") as build:
            build.return_value.open.return_value = Response(response_body(usage=usage))
            result = self.complete()
            self.assertAlmostEqual(result.estimated_cost_usd, 0.0106)
        del usage["cache_creation"]
        with patch.object(provider.request, "build_opener") as build:
            build.return_value.open.return_value = Response(response_body(usage=usage))
            self.assertIsNone(self.complete().estimated_cost_usd)
        self.assertIsNone(provider._estimate_cost("claude-unpriced", provider._usage(response_body()["usage"])))

    def test_invalid_settings_are_rejected_before_transport(self):
        base = dict(api_key=API_KEY, system="test", payload={}, schema=SCHEMA, timeout=1)
        for changes in ({"api_key": ""}, {"api_key": "key\ninjected: header"}, {"timeout": 0}, {"timeout": float("nan")},
                        {"timeout": 121}, {"max_output_tokens": True}, {"max_output_tokens": 0},
                        {"max_output_tokens": 16385}, {"effort": "max"}, {"model": "https://invalid.example"},
                        {"model": "claude-opus-5-5"},
                        {"payload": {"secret": API_KEY}}, {"schema": {"type": "object", "additionalProperties": True}}):
            with self.subTest(changes=changes), patch.object(provider.request, "build_opener") as build:
                with self.assertRaises(provider.AnthropicProviderError):
                    provider.complete_messages(**{**base, **changes})
                build.assert_not_called()


if __name__ == "__main__":
    unittest.main()
