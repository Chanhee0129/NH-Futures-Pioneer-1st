"""실서버 호출 없이 조회 검증기의 안전 경계와 민감정보 제거를 검사합니다."""
import contextlib
import importlib.util
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib import request

MODULE_PATH = Path(__file__).with_name("audit_readonly.py")
spec = importlib.util.spec_from_file_location("audit_readonly", MODULE_PATH)
audit = importlib.util.module_from_spec(spec)
spec.loader.exec_module(audit)


class AuditSafetyTests(unittest.TestCase):
    def test_live_host_and_mutating_paths_are_rejected(self):
        rejected = [
            "https://api.futures.co.kr/trade/v1/domestic/price",
            "https://apidemo.futures.co.kr/trade/v1/domestic/order",
            "https://apidemo.futures.co.kr/trade/v1/domestic/modify",
            "https://apidemo.futures.co.kr/trade/v1/domestic/cancel",
            "https://apidemo.futures.co.kr/trade/v1/overseas/order",
            "https://apidemo.futures.co.kr/auth-service/v1/revoke",
            "https://apidemo.futures.co.kr.evil.example/trade/v1/domestic/price",
            "https://apidemo.futures.co.kr@evil.example/trade/v1/domestic/price",
            "http://apidemo.futures.co.kr/trade/v1/domestic/price",
            "https://apidemo.futures.co.kr/trade/v1/domestic/price?target=other",
        ]
        for url in rejected:
            with self.subTest(url=url), self.assertRaises(ValueError):
                audit.validate_url(url)
        audit.validate_url("https://apidemo.futures.co.kr/trade/v1/overseas/order-history")

    def test_default_run_reads_no_credentials_and_opens_no_network(self):
        with patch.object(audit, "credentials", side_effect=AssertionError("인증정보를 읽음")), \
             patch.object(audit, "Client", side_effect=AssertionError("통신 객체를 생성함")), \
             contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(audit.main([]), 0)

    def test_redaction_covers_nested_tokens_and_echoes(self):
        sample = {"access_token": "TOKEN_VALUE", "access_key": "WS_KEY", "appsecret": "SECRET_VALUE",
                  "occurs1_ac_no": "1234567890", "occurs1_ac_nm": "이름", "user_id": "USER_VALUE",
                  "rows": [{"echo": "TOKEN_VALUE SECRET_VALUE 192.168.1.2", "Authorization": "Bearer TOKEN_VALUE"}],
                  "expires_in": "86400", "expires_at": "2026-11-07 08:00:03", "sym": "MESZ26"}
        result = audit.redact(sample, ["TOKEN_VALUE", "SECRET_VALUE"])
        flat = json.dumps(result, ensure_ascii=False)
        for secret in ("TOKEN_VALUE", "WS_KEY", "SECRET_VALUE", "1234567890", "이름", "USER_VALUE", "192.168.1.2"):
            self.assertNotIn(secret, flat)
        self.assertEqual(result["expires_in"], "86400")
        self.assertEqual(result["sym"], "MESZ26")

    def test_redirects_never_forward_authorization(self):
        req = request.Request("https://apidemo.futures.co.kr/trade/v1/domestic/price",
                              headers={"Authorization": "Bearer PRIVATE"})
        handler = audit.NoRedirect()
        for code in (301, 302, 303, 307, 308):
            with self.subTest(code=code):
                self.assertIsNone(handler.redirect_request(req, None, code, "", {}, "https://other.example"))

    def test_successful_auth_token_is_redacted_before_first_write(self):
        class Response:
            status = 200
            headers = {"Date": "Fri, 06 Nov 2026 08:00:00 GMT"}
            def read(self):
                return b'{"access_token":"NEW_PRIVATE_TOKEN","expires_in":"86400","echo":"NEW_PRIVATE_TOKEN"}'
            def __enter__(self):
                return self
            def __exit__(self, *args):
                pass
        with tempfile.TemporaryDirectory(dir=audit.ROOT, prefix="test_tmp_") as folder:
            client = audit.Client(Path(folder) / "output")
            try:
                with patch.object(client.opener, "open", return_value=Response()):
                    client.post("domestic", "token", {"appkey": "APP_PRIVATE", "appsecret": "SECRET_PRIVATE"}, "AUTH", auth=True)
                saved = (client.output / "requests.jsonl").read_text(encoding="utf-8")
                for secret in ("NEW_PRIVATE_TOKEN", "APP_PRIVATE", "SECRET_PRIVATE"):
                    self.assertNotIn(secret, saved)
                self.assertIn("86400", saved)
            finally:
                client.close()

    def test_non_demo_auth_scope_aborts_before_queries(self):
        with tempfile.TemporaryDirectory(dir=audit.ROOT, prefix="test_tmp_") as folder:
            client = audit.Client(Path(folder) / "output")
            try:
                with patch.object(audit, "credentials", return_value=("KEY", "SECRET")), \
                     patch.object(client, "post", return_value=(200, {"access_token": "TOKEN", "scopes": "R"})):
                    self.assertFalse(client.authenticate("domestic"))
                self.assertEqual(client.tokens, {})
                self.assertEqual(client.records[-1]["case"], "MARKET_ABORTED")
            finally:
                client.close()


if __name__ == "__main__":
    unittest.main()
