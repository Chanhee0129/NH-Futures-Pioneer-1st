"""가짜 발급 응답으로 토큰 메타데이터와 만료·모의 범위 검증을 확인한다."""
from copy import deepcopy
from datetime import datetime, timedelta
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from opportunity.models import KST
from opportunity.nh_websocket import DemoSessionProvider, StreamConnectionError


NOW = datetime(2026, 11, 10, 11, 20, tzinfo=KST)
TOKEN = "FAKE_TOKEN_RESPONSE_NEVER_REAL"
PRIVATE = "FAKE_PRIVATE_RESPONSE_NEVER_REAL"


class TokenResponseValidationTests(unittest.TestCase):
    def make(self, responses, *, env=None):
        self.seconds = 0.0
        self.calls = []
        self.responses = list(responses)
        def transport(method, path, body=None, token=None):
            self.calls.append((method, path))
            result = self.responses.pop(0)
            if isinstance(result, Exception):
                raise result
            return deepcopy(result)
        self.provider = DemoSessionProvider(
            env or {"NH_ENV": "DEMO", "NH_APP_KEY": "FAKE_APP_KEY", "NH_APP_SECRET": "FAKE_APP_SECRET"},
            transport, monotonic=lambda: self.seconds,
            clock=lambda: NOW + timedelta(seconds=self.seconds))
        return self.provider

    def test_token_only_fixture_keeps_unknown_expiry_without_extra_requests(self):
        provider = self.make([{"access_token": TOKEN}])
        self.assertEqual(provider.get_access_token(), TOKEN)
        self.seconds = 1000000
        self.assertEqual(provider.get_access_token(), TOKEN)
        meta = provider.authentication_metadata
        self.assertEqual(meta["source"], "issued")
        self.assertTrue(meta["token_obtained"])
        self.assertEqual(meta["expiry_basis"], "none")
        self.assertIsNone(meta["expired"])
        self.assertEqual(len(self.calls), 1)
        self.assertNotIn(TOKEN, json.dumps(meta))

    def test_documented_success_types_scopes_and_zero_codes(self):
        for code in ("EGW002", "0", "00000", 0):
            with self.subTest(code=code):
                provider = self.make([{"access_token": TOKEN, "token_type": "Bearer", "scopes": "S",
                                      "errorCode": code, "expires_in": 86400}])
                self.assertEqual(provider.get_access_token(), TOKEN)
                meta = provider.authentication_metadata
                self.assertTrue(meta["token_type_valid"])
                self.assertTrue(meta["scope_is_demo"])
                self.assertFalse(meta["expired"])

    def test_explicit_absolute_expiry_overrides_overstated_relative_lifetime(self):
        absolute = NOW + timedelta(seconds=100)
        provider = self.make([
            {"access_token": TOKEN, "expires_at": absolute.strftime("%Y-%m-%d %H:%M:%S"),
             "expires_in": 86400},
            {"access_token": "FAKE_REFRESHED_TOKEN", "expires_in": 100},
        ])
        self.assertEqual(provider.get_access_token(), TOKEN)
        meta = provider.authentication_metadata
        self.assertEqual(meta["effective_expires_at"], absolute.isoformat())
        self.assertEqual(meta["expiry_basis"], "earlier_of_expires_at_and_expires_in")
        self.assertEqual(meta["expires_at_timezone_assumption"], "KST")
        self.seconds = 89
        self.assertEqual(provider.get_access_token(), TOKEN)
        self.seconds = 90
        self.assertEqual(provider.get_access_token(), "FAKE_REFRESHED_TOKEN")
        self.assertEqual(len(self.calls), 2)

    def test_relative_expiry_overrides_later_absolute_expiry(self):
        provider = self.make([{"access_token": TOKEN, "expires_in": 100,
                               "expires_at": (NOW + timedelta(days=1)).isoformat()}])
        provider.get_access_token()
        meta = provider.authentication_metadata
        self.assertEqual(meta["effective_expires_at"], (NOW + timedelta(seconds=100)).isoformat())
        self.assertEqual(provider._token_expires_at, 90)

    def test_absolute_only_and_utc_timestamp_are_supported(self):
        for expiry in ("2026-11-10 11:25:00", "20261110112500", "2026-11-10T02:25:00Z"):
            with self.subTest(expiry=expiry):
                provider = self.make([{"access_token": TOKEN, "expires_at": expiry}])
                provider.get_access_token()
                meta = provider.authentication_metadata
                self.assertEqual(meta["expires_at"], (NOW + timedelta(minutes=5)).isoformat())
                self.assertEqual(meta["expiry_basis"], "expires_at")
                self.assertEqual(provider._token_expires_at, 270)

    def test_expired_absolute_response_never_enters_token_cache(self):
        for offset in (-1, 0):
            with self.subTest(offset=offset):
                provider = self.make([{"access_token": TOKEN, "expires_in": 86400,
                                       "expires_at": (NOW + timedelta(seconds=offset)).isoformat()}])
                with self.assertRaises(StreamConnectionError):
                    provider.get_access_token()
                self.assertIsNone(provider._cached_token)
                self.assertTrue(provider.authentication_metadata["expired"])
                self.assertEqual(provider.authentication_metadata["validation_error"], "expired_token_response")
                self.assertEqual(len(self.calls), 1)

    def test_issuance_elapsed_time_is_included_in_expiry_validation(self):
        provider = self.make([])
        def delayed(*args, **kwargs):
            self.calls.append("delayed")
            self.seconds += 11
            return {"access_token": TOKEN, "expires_in": 10}
        provider.transport = delayed
        with self.assertRaises(StreamConnectionError):
            provider.get_access_token()
        self.assertTrue(provider.authentication_metadata["expired"])
        self.assertIsNone(provider._cached_token)

    def test_invalid_present_expiry_fields_are_not_treated_as_missing(self):
        cases = [
            {"expires_at": PRIVATE}, {"expires_at": None}, {"expires_at": 1},
            {"expires_in": None}, {"expires_in": True}, {"expires_in": 0},
            {"expires_in": -1}, {"expires_in": "NaN"}, {"expires_in": "inf"},
            {"expires_in": PRIVATE}, {"expires_in": 1e300},
        ]
        for fields in cases:
            with self.subTest(fields=fields):
                provider = self.make([{"access_token": TOKEN, **fields}])
                with self.assertRaises(StreamConnectionError) as caught:
                    provider.get_access_token()
                self.assertIsNone(provider._cached_token)
                self.assertNotIn(PRIVATE, str(caught.exception) + json.dumps(provider.authentication_metadata))

    def test_wrong_present_token_type_and_scope_are_rejected_without_raw_values(self):
        cases = [
            ({"token_type": "Basic " + PRIVATE}, "invalid_token_type"),
            ({"token_type": None}, "invalid_token_type"),
            ({"scopes": "R"}, "non_demo_scope"),
            ({"scopes": ["S"]}, "non_demo_scope"),
            ({"scopes": PRIVATE}, "non_demo_scope"),
        ]
        for fields, reason in cases:
            with self.subTest(reason=reason):
                provider = self.make([{"access_token": TOKEN, **fields}])
                with self.assertRaises(StreamConnectionError) as caught:
                    provider.get_access_token()
                self.assertEqual(provider.authentication_metadata["validation_error"], reason)
                self.assertIsNone(provider._cached_token)
                self.assertNotIn(PRIVATE, str(caught.exception) + json.dumps(provider.authentication_metadata))

    def test_business_error_with_token_is_rejected_and_only_safe_codes_remain(self):
        provider = self.make([{"access_token": TOKEN, "errorCode": "EGW023", "message": PRIVATE}])
        with self.assertRaises(StreamConnectionError) as caught:
            provider.get_access_token()
        meta = provider.authentication_metadata
        self.assertEqual(meta["codes"], {"errorCode": "EGW023"})
        self.assertEqual(meta["validation_error"], "business_error")
        for secret in (TOKEN, PRIVATE, "FAKE_APP_KEY", "FAKE_APP_SECRET"):
            self.assertNotIn(secret, str(caught.exception) + json.dumps(meta))
        self.assertIsNone(provider._cached_token)

    def test_untrusted_or_echoed_error_code_is_not_exposed(self):
        for token, code in ((TOKEN, PRIVATE), ("EGW023", "EGW023"), ("Bearer EGW023", "EGW023")):
            with self.subTest(token=token):
                provider = self.make([{"access_token": token, "errorCode": code}])
                with self.assertRaises(StreamConnectionError):
                    provider.get_access_token()
                self.assertEqual(provider.authentication_metadata["codes"], {})

    def test_oauth_error_enum_without_description_is_preserved(self):
        provider = self.make([{"access_token": TOKEN, "error": "invalid_client", "error_description": PRIVATE}])
        with self.assertRaises(StreamConnectionError):
            provider.get_access_token()
        self.assertEqual(provider.authentication_metadata["codes"], {"error": "invalid_client"})
        self.assertNotIn(PRIVATE, json.dumps(provider.authentication_metadata))

    def test_whitespace_and_one_bearer_prefix_are_normalized(self):
        for value in ("  " + TOKEN + "  ", "Bearer " + TOKEN, "  bearer " + TOKEN + "  "):
            with self.subTest(value=value):
                provider = self.make([{"access_token": value}])
                self.assertEqual(provider.get_access_token(), TOKEN)

    def test_crlf_duplicate_bearer_and_nonstring_tokens_are_rejected(self):
        for value in (TOKEN + "\r\n", "\n" + TOKEN, "Bearer Bearer " + TOKEN, "bad token",
                      "Bearer ", TOKEN + "\x00", TOKEN + "\x7f", 123, None, ""):
            with self.subTest(value=value):
                provider = self.make([{"access_token": value}])
                with self.assertRaises(StreamConnectionError):
                    provider.get_access_token()
                self.assertIsNone(provider._cached_token)
                self.assertEqual(provider.authentication_metadata["validation_error"], "invalid_token_format")

    def test_explicit_token_metadata_never_issues_or_copies_token_value(self):
        provider = self.make([], env={"NH_ENV": "DEMO", "NH_ACCESS_TOKEN": "Bearer " + TOKEN})
        self.assertEqual(provider.get_access_token(), TOKEN)
        meta = provider.authentication_metadata
        self.assertEqual(meta["source"], "explicit")
        self.assertTrue(meta["token_obtained"])
        self.assertIsNone(meta["expired"])
        self.assertEqual(self.calls, [])
        with self.assertRaises(StreamConnectionError):
            provider.get_access_token(force_refresh=True)
        self.assertEqual(self.calls, [])
        self.assertNotIn(TOKEN, json.dumps(meta))

    def test_empty_explicit_value_falls_back_to_configured_app_credentials(self):
        provider = self.make([{"access_token": TOKEN}], env={"NH_ACCESS_TOKEN": "  ",
                                "NH_APP_KEY": "FAKE_APP_KEY", "NH_APP_SECRET": "FAKE_APP_SECRET"})
        self.assertEqual(provider.get_access_token(), TOKEN)
        self.assertEqual(provider.authentication_metadata["source"], "issued")

    def test_failed_refresh_discards_previous_token_and_metadata(self):
        provider = self.make([{"access_token": TOKEN}, {"access_token": PRIVATE, "scopes": "R"}])
        provider.get_access_token()
        with self.assertRaises(StreamConnectionError):
            provider.get_access_token(force_refresh=True)
        self.assertIsNone(provider._cached_token)
        self.assertEqual(provider.authentication_metadata["validation_error"], "non_demo_scope")
        self.assertNotIn(TOKEN, json.dumps(provider.authentication_metadata))

    def test_metadata_is_a_copy_and_expired_status_updates_without_requests(self):
        provider = self.make([{"access_token": TOKEN, "expires_in": 100, "errorCode": "EGW002"}])
        provider.get_access_token()
        changed = provider.authentication_metadata
        changed["source"] = PRIVATE
        changed["codes"]["errorCode"] = PRIVATE
        self.seconds = 101
        meta = provider.authentication_metadata
        self.assertEqual(meta["source"], "issued")
        self.assertEqual(meta["codes"], {"errorCode": "EGW002"})
        self.assertTrue(meta["expired"])
        self.assertEqual(len(self.calls), 1)

    def test_absolute_expiry_is_rechecked_even_if_wall_clock_changes(self):
        provider = self.make([
            {"access_token": TOKEN, "expires_at": (NOW + timedelta(seconds=100)).isoformat()},
            {"access_token": "FAKE_AFTER_CLOCK_CHANGE", "expires_in": 100},
        ])
        provider.get_access_token()
        provider.clock = lambda: NOW + timedelta(seconds=101)
        self.assertEqual(provider.get_access_token(), "FAKE_AFTER_CLOCK_CHANGE")
        self.assertEqual(len(self.calls), 2)


if __name__ == "__main__":
    unittest.main()
