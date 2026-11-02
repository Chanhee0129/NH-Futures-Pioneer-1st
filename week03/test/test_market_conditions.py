"""과거 자료의 접근 거부 이유가 보존되는지 외부 접속 없이 검사한다."""
import importlib.util
import io
import json
from pathlib import Path
import unittest
from unittest.mock import patch
from urllib.error import HTTPError


SPEC = importlib.util.spec_from_file_location(
    "market_conditions", Path(__file__).with_name("check_market_conditions.py"))
conditions = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(conditions)


class HistoryErrorTests(unittest.TestCase):
    def test_legal_block_reason_is_saved_without_retry_or_cookies(self):
        payload = {"error_name": "legal_block", "retryable": False,
                   "detail": "This content is unavailable for legal reasons."}
        failure = HTTPError("https://example.invalid/history", 451, "Restricted",
                            {"Content-Type": "application/json", "Server": "cloudflare",
                             "Set-Cookie": "must-not-be-recorded"},
                            io.BytesIO(json.dumps(payload).encode()))
        with patch.object(conditions.request, "build_opener") as builder:
            builder.return_value.open.side_effect = failure
            result = conditions.get("https://example.invalid/history")
        self.assertEqual(result["status"], "HTTP_451")
        self.assertEqual(result["error_details"], payload)
        self.assertNotIn("data", result)
        self.assertNotIn("Set-Cookie", result["error_headers"])
        builder.return_value.open.assert_called_once()

    def test_large_html_error_keeps_http_status_and_limits_body(self):
        failure = HTTPError("https://example.invalid/history", 451, "Restricted", {},
                            io.BytesIO(b"<html>" + b"x" * 20000))
        with patch.object(conditions.request, "build_opener") as builder:
            builder.return_value.open.side_effect = failure
            result = conditions.get("https://example.invalid/history")
        self.assertEqual(result["status"], "HTTP_451")
        self.assertTrue(result["error_body_truncated"])
        self.assertEqual(len(result["error_body"]), 8192)
        self.assertNotIn("error_details", result)


if __name__ == "__main__":
    unittest.main()
