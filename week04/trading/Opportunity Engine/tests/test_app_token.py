"""가짜 앱 설정·토큰 파일로 국내 모의 토큰 선택과 유효성 경계를 검사한다."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from opportunity.app_token import AppTokenError, AppTokenSessionProvider, load_app_token
from opportunity.models import KST


NOW = datetime(2026, 11, 10, 11, 20, tzinfo=KST)
FAKE_KEY = "FAKE_APP_CACHE_DOMESTIC_KEY_NEVER_REAL"
FAKE_SECRET = "FAKE_APP_CACHE_DOMESTIC_SECRET_NEVER_REAL"
FAKE_TOKEN = "FAKE_APP_CACHE_DOMESTIC_TOKEN_NEVER_REAL"
OTHER_TOKEN = "FAKE_APP_CACHE_OTHER_MARKET_TOKEN_NEVER_REAL"
DEMO_HOST = "https://apidemo.futures.co.kr"


class AppTokenTests(unittest.TestCase):
    def setUp(self):
        base = Path(__file__).resolve().parents[1] / "results"
        base.mkdir(exist_ok=True)
        temporary = TemporaryDirectory(prefix="app_token_test_", dir=base)
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)
        self.config_path = self.directory / "FAKE_PRIVATE_CONFIG_NAME.yaml"
        self.tokens_path = self.directory / "FAKE_PRIVATE_TOKENS_NAME.json"
        self.credentials = {"NH_ENV": "DEMO", "NH_APP_KEY": FAKE_KEY,
                            "NH_APP_SECRET": FAKE_SECRET}
        self.config = {"paper": {"base_url": DEMO_HOST,
                                 "domestic": {"app_key": FAKE_KEY, "app_secret": FAKE_SECRET},
                                 "overseas": {"app_key": "FAKE_OTHER_KEY_NEVER_REAL",
                                              "app_secret": "FAKE_OTHER_SECRET_NEVER_REAL"}}}
        self.record = {"access_token": FAKE_TOKEN, "token_type": "Bearer", "scopes": "S",
                       "expires_at": "2026-11-11 11:14:34"}
        self.tokens = {"tokens": {"paper:domestic": deepcopy(self.record),
                                  "paper:overseas": {**self.record, "access_token": OTHER_TOKEN},
                                  "real:domestic": {**self.record, "access_token": OTHER_TOKEN,
                                                    "scopes": "R"}}}
        self.write_files()
        blocker = patch("urllib.request.OpenerDirector.open", side_effect=AssertionError("network forbidden"))
        blocker.start()
        self.addCleanup(blocker.stop)

    def write_files(self):
        self.config_path.write_text(yaml.safe_dump(self.config), encoding="utf-8")
        self.tokens_path.write_text(json.dumps(self.tokens), encoding="utf-8")

    def load(self, **changes):
        return load_app_token(self.credentials, config_path=self.config_path,
                              tokens_path=self.tokens_path, clock=changes.pop("clock", lambda: NOW),
                              **changes)

    def assert_rejected_safely(self):
        with self.assertRaises(AppTokenError) as caught:
            self.load()
        message = str(caught.exception)
        for private in (FAKE_KEY, FAKE_SECRET, FAKE_TOKEN, OTHER_TOKEN,
                        str(self.directory), self.config_path.name, self.tokens_path.name):
            self.assertNotIn(private, message)

    def test_loads_only_matching_domestic_demo_token_without_writes_or_env_changes(self):
        before_config = self.config_path.read_bytes()
        before_tokens = self.tokens_path.read_bytes()
        credentials = deepcopy(self.credentials)
        token, metadata = self.load()

        self.assertEqual(token, FAKE_TOKEN)
        self.assertEqual(metadata["source"], "app_cache")
        self.assertIs(metadata["token_obtained"], True)
        self.assertIs(metadata["key_pair_matches_configuration"], True)
        self.assertIs(metadata["token_type_is_bearer"], True)
        self.assertIs(metadata["demo_scope_confirmed"], True)
        expiry = datetime.fromisoformat(metadata["expires_at"])
        self.assertEqual(expiry, datetime(2026, 11, 11, 11, 14, 34, tzinfo=KST))
        self.assertEqual(self.credentials, credentials)
        self.assertEqual(self.config_path.read_bytes(), before_config)
        self.assertEqual(self.tokens_path.read_bytes(), before_tokens)
        serialized = json.dumps(metadata)
        for private in (FAKE_KEY, FAKE_SECRET, FAKE_TOKEN, OTHER_TOKEN):
            self.assertNotIn(private, serialized)

    def test_missing_declared_scope_is_unknown_not_assumed_demo(self):
        del self.tokens["tokens"]["paper:domestic"]["scopes"]
        self.write_files()
        token, metadata = self.load()
        self.assertEqual(token, FAKE_TOKEN)
        self.assertIsNone(metadata["demo_scope_confirmed"])

    def test_either_credential_mismatch_rejects_even_when_other_market_matches(self):
        for field in ("app_key", "app_secret"):
            with self.subTest(field=field):
                self.config["paper"]["domestic"] = {"app_key": FAKE_KEY, "app_secret": FAKE_SECRET}
                self.config["paper"]["domestic"][field] += "_DIFFERENT"
                self.config["paper"]["overseas"] = {"app_key": FAKE_KEY, "app_secret": FAKE_SECRET}
                self.write_files()
                self.assert_rejected_safely()

    def test_missing_week04_credentials_cannot_select_app_token(self):
        for field in ("NH_APP_KEY", "NH_APP_SECRET"):
            with self.subTest(field=field):
                credentials = deepcopy(self.credentials)
                del self.credentials[field]
                self.assert_rejected_safely()
                self.credentials = credentials

    def test_non_demo_environment_or_host_is_rejected(self):
        self.credentials["NH_ENV"] = "REAL"
        self.assert_rejected_safely()
        self.credentials["NH_ENV"] = "DEMO"
        for host in ("https://api.futures.co.kr", "https://untrusted.invalid", DEMO_HOST + "/other"):
            with self.subTest(host=host):
                self.config["paper"]["base_url"] = host
                self.write_files()
                self.assert_rejected_safely()

    def test_absent_optional_base_url_keeps_fixed_demo_selection(self):
        del self.config["paper"]["base_url"]
        self.write_files()
        self.assertEqual(self.load()[0], FAKE_TOKEN)

    def test_missing_domestic_cache_never_falls_back_to_overseas_or_real(self):
        del self.tokens["tokens"]["paper:domestic"]
        self.write_files()
        self.assert_rejected_safely()

    def test_missing_domestic_app_config_never_uses_other_keys(self):
        del self.config["paper"]["domestic"]
        self.config["paper"]["overseas"] = {"app_key": FAKE_KEY, "app_secret": FAKE_SECRET}
        self.write_files()
        self.assert_rejected_safely()

    def test_expiry_is_checked_in_absolute_time_for_utc_and_kst(self):
        for expiry in ("2026-11-10T02:21:00Z", "2026-11-10T11:21:00+09:00",
                       "2026-11-10 11:21:00"):
            with self.subTest(expiry=expiry):
                self.tokens["tokens"]["paper:domestic"]["expires_at"] = expiry
                self.write_files()
                token, metadata = self.load(clock=lambda: NOW.astimezone(timezone.utc))
                self.assertEqual(token, FAKE_TOKEN)
                self.assertEqual(datetime.fromisoformat(metadata["expires_at"]), NOW + timedelta(seconds=60))

    def test_expired_or_insufficient_remaining_lifetime_is_rejected(self):
        for seconds in (-60, 0, 29):
            with self.subTest(remaining_seconds=seconds):
                self.tokens["tokens"]["paper:domestic"]["expires_at"] = (
                    NOW + timedelta(seconds=seconds)).isoformat()
                self.write_files()
                self.assert_rejected_safely()

    def test_exactly_thirty_seconds_remaining_is_allowed(self):
        self.tokens["tokens"]["paper:domestic"]["expires_at"] = (NOW + timedelta(seconds=30)).isoformat()
        self.write_files()
        self.assertEqual(self.load()[0], FAKE_TOKEN)

    def test_missing_or_malformed_expiry_is_rejected(self):
        for expiry in (None, "", "not-a-date", "2026-99-99 11:21:00", 86400, True):
            with self.subTest(expiry=expiry):
                self.tokens["tokens"]["paper:domestic"]["expires_at"] = expiry
                self.write_files()
                self.assert_rejected_safely()
        del self.tokens["tokens"]["paper:domestic"]["expires_at"]
        self.write_files()
        self.assert_rejected_safely()

    def test_token_type_and_declared_scope_must_match(self):
        for field, values in (("token_type", (None, "", "Basic", 1)),
                              ("scopes", (None, "R", "REAL", "", [], 1))):
            for value in values:
                with self.subTest(field=field, value=value):
                    self.tokens["tokens"]["paper:domestic"] = {**self.record, field: value}
                    self.write_files()
                    self.assert_rejected_safely()
        self.tokens["tokens"]["paper:domestic"] = deepcopy(self.record)
        del self.tokens["tokens"]["paper:domestic"]["token_type"]
        self.write_files()
        self.assert_rejected_safely()

    def test_token_cannot_contain_header_prefix_control_or_internal_whitespace(self):
        for token in ("", None, 1, "Bearer " + FAKE_TOKEN, FAKE_TOKEN + "\r\nInjected: yes",
                      FAKE_TOKEN + " internal", FAKE_TOKEN + "\tpart", FAKE_TOKEN + "\x00"):
            with self.subTest(token_kind=type(token).__name__):
                self.tokens["tokens"]["paper:domestic"]["access_token"] = token
                self.write_files()
                self.assert_rejected_safely()

    def test_outer_spaces_can_be_removed_without_changing_token_value(self):
        self.tokens["tokens"]["paper:domestic"]["access_token"] = "  " + FAKE_TOKEN + "  "
        self.write_files()
        self.assertEqual(self.load()[0], FAKE_TOKEN)

    def test_missing_or_invalid_files_raise_only_safe_error(self):
        for target in (self.config_path, self.tokens_path):
            for bad in (None, "not valid: [" + FAKE_TOKEN, "[]", "null"):
                with self.subTest(file=target.suffix, bad_kind=type(bad).__name__):
                    self.write_files()
                    if bad is None:
                        target.unlink()
                    else:
                        target.write_text(bad, encoding="utf-8")
                    self.assert_rejected_safely()

    def test_oversized_config_or_token_cache_is_rejected(self):
        for target in (self.config_path, self.tokens_path):
            with self.subTest(file=target.suffix):
                self.write_files()
                target.write_bytes(b" " * (1024 * 1024 + 1))
                self.assert_rejected_safely()

    def test_malformed_record_types_are_not_treated_as_empty_or_other_market(self):
        for record in (None, [], "FAKE_PRIVATE_RECORD_TEXT", 123):
            with self.subTest(record_type=type(record).__name__):
                self.tokens["tokens"]["paper:domestic"] = record
                self.write_files()
                self.assert_rejected_safely()

    def test_naive_clock_is_rejected_without_reading_system_clock(self):
        with self.assertRaises(AppTokenError):
            self.load(clock=lambda: NOW.replace(tzinfo=None))

    def session(self, transport=None, **changes):
        return AppTokenSessionProvider(
            self.credentials, transport=transport,
            clock=changes.pop("clock", lambda: NOW),
            config_path=self.config_path, tokens_path=self.tokens_path, **changes)

    def test_session_reads_app_refresh_and_never_issues_a_token(self):
        calls = []
        def transport(*args, **kwargs):
            calls.append(args)
            raise AssertionError("접근토큰 발급 금지")
        provider = self.session(transport)
        self.assertEqual(provider.authentication_metadata,
                         {"source": "app_cache", "token_obtained": False})
        self.assertEqual(provider.get_access_token(), FAKE_TOKEN)
        refreshed = "FAKE_APP_REFRESHED_TOKEN_NEVER_REAL"
        self.tokens["tokens"]["paper:domestic"]["access_token"] = refreshed
        self.write_files()
        self.assertEqual(provider.get_access_token(), refreshed)
        self.assertEqual(provider.get_access_token(force_refresh=True), refreshed)
        self.assertEqual(calls, [])
        self.assertEqual(provider.authentication_metadata["source"], "app_cache")

    def test_session_websocket_key_uses_app_token_with_get_only(self):
        calls = []
        def transport(method, path, body=None, token=None):
            calls.append((method, path, body, token))
            self.assertEqual(method, "GET")
            self.assertEqual(path, "/permission/v1/web-socket-key")
            self.assertEqual(token, FAKE_TOKEN)
            return {"access_key": "FAKE_WS_KEY_NEVER_REAL"}
        provider = self.session(transport)
        before_config = self.config_path.read_bytes()
        before_tokens = self.tokens_path.read_bytes()
        self.assertEqual(provider(), (FAKE_TOKEN, "FAKE_WS_KEY_NEVER_REAL"))
        self.assertEqual(len(calls), 1)
        self.assertEqual(self.config_path.read_bytes(), before_config)
        self.assertEqual(self.tokens_path.read_bytes(), before_tokens)

    def test_session_rechecks_expiry_before_each_use_and_does_not_fall_back(self):
        current = [NOW]
        calls = []
        self.credentials["NH_ACCESS_TOKEN"] = "FAKE_EXPLICIT_FALLBACK_TOKEN_NEVER_REAL"
        provider = self.session(lambda *args, **kwargs: calls.append(args), clock=lambda: current[0])
        self.assertEqual(provider.get_access_token(), FAKE_TOKEN)
        current[0] = datetime.fromisoformat(self.record["expires_at"]).replace(tzinfo=KST)
        with self.assertRaises(AppTokenError):
            provider()
        self.assertEqual(calls, [])
        self.assertEqual(provider.authentication_metadata,
                         {"source": "app_cache", "token_obtained": False})

    def test_session_rechecks_key_match_and_missing_file_after_success(self):
        calls = []
        provider = self.session(lambda *args, **kwargs: calls.append(args))
        self.assertEqual(provider.get_access_token(), FAKE_TOKEN)
        self.config["paper"]["domestic"]["app_key"] = "FAKE_OTHER_KEY_NEVER_REAL"
        self.write_files()
        with self.assertRaises(AppTokenError):
            provider.get_access_token(force_refresh=True)
        self.tokens_path.unlink()
        with self.assertRaises(AppTokenError):
            provider.get_access_token()
        self.assertEqual(calls, [])
        self.assertFalse(provider.authentication_metadata["token_obtained"])

    def test_session_copies_credentials_and_public_metadata(self):
        original = deepcopy(self.credentials)
        provider = self.session()
        self.credentials["NH_APP_KEY"] = "FAKE_CHANGED_CALLER_KEY_NEVER_REAL"
        self.assertEqual(provider.environ, original)
        self.assertEqual(provider.get_access_token(), FAKE_TOKEN)
        metadata = provider.authentication_metadata
        metadata["source"] = "FAKE_MUTATION"
        self.assertEqual(provider.authentication_metadata["source"], "app_cache")
        serialized = json.dumps(provider.authentication_metadata)
        for private in (FAKE_KEY, FAKE_SECRET, FAKE_TOKEN, OTHER_TOKEN):
            self.assertNotIn(private, serialized)


if __name__ == "__main__":
    unittest.main()
