"""가짜 인증값만 사용하며 실제 환경 파일·인증 API는 읽거나 호출하지 않는다."""
import contextlib
import io
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import run
from opportunity.environment import load_live_environment, parse_environment
from opportunity.nh_websocket import DemoSessionProvider, StreamConnectionError
from opportunity.synthetic import demo_config


class EnvironmentTests(unittest.TestCase):
    def test_bom_comments_quotes_and_literal_expressions(self):
        parsed = parse_environment(
            '\ufeff# comment\n\nNH_ENV = "DEMO" # comment\n'
            "NH_APP_KEY = 'fake#key=1'\n"
            'NH_APP_SECRET = "${UNEXPANDED}$(not_executed)"\n'
            'NH_ACCESS_TOKEN = fake#token # trailing comment\nOTHER=value\n'
        )
        self.assertEqual(parsed, {"NH_ENV": "DEMO", "NH_APP_KEY": "fake#key=1",
                                 "NH_APP_SECRET": "${UNEXPANDED}$(not_executed)",
                                 "NH_ACCESS_TOKEN": "fake#token"})

    def test_errors_name_line_and_allowed_field_without_values(self):
        for text in ('NH_APP_KEY="PRIVATE_VALUE', 'PRIVATE_VALUE',
                     'PRIVATE_VALUE!=x', 'NH_APP_KEY=x\nNH_APP_KEY=PRIVATE_VALUE',
                     'NH_APP_KEY="fake" PRIVATE_VALUE'):
            with self.subTest(case=text), self.assertRaises(ValueError) as caught:
                parse_environment(text)
            self.assertNotIn("PRIVATE_VALUE", str(caught.exception))
            self.assertIn("행", str(caught.exception))

    def test_file_credentials_never_mix_with_process_token_or_secret(self):
        inherited = {"NH_ENV": "REAL", "NH_ACCESS_TOKEN": "expired-token",
                     "NH_APP_SECRET": "other-account-secret"}
        with TemporaryDirectory() as directory:
            path = Path(directory) / ".env"
            path.write_text("NH_ENV=DEMO\nNH_APP_KEY=file-key\n", encoding="utf-8-sig")
            actual = load_live_environment(path, environ=inherited)
        self.assertEqual(actual, {"NH_ENV": "DEMO", "NH_APP_KEY": "file-key"})
        self.assertEqual(inherited["NH_ENV"], "REAL")

    def test_empty_file_does_not_fall_back_to_process_credentials(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / ".env"
            path.write_text("# empty\n", encoding="utf-8")
            self.assertEqual(load_live_environment(path, environ={"NH_ACCESS_TOKEN": "old-token"}), {})

    def test_incomplete_file_credentials_fail_without_using_inherited_token(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / ".env"
            path.write_text("NH_ENV=DEMO\nNH_APP_KEY=fake-key\n", encoding="utf-8")
            credentials = load_live_environment(path, environ={"NH_ACCESS_TOKEN": "old-token"})
            with patch("urllib.request.OpenerDirector.open", side_effect=AssertionError("인증 호출 금지")), \
                    self.assertRaises(StreamConnectionError):
                DemoSessionProvider(environ=credentials)()

    def test_missing_default_file_uses_only_allowed_environment_fields(self):
        inherited = {"NH_ENV": "DEMO", "NH_ACCESS_TOKEN": "fake-token", "UNRELATED": "ignored"}
        with TemporaryDirectory() as directory:
            actual = load_live_environment(Path(directory) / ".env", environ=inherited)
        self.assertEqual(actual, {"NH_ENV": "DEMO", "NH_ACCESS_TOKEN": "fake-token"})

    def test_explicit_file_overrides_default_and_missing_file_fails(self):
        with TemporaryDirectory() as directory:
            default, chosen = Path(directory) / ".env", Path(directory) / "chosen.env"
            default.write_text("NH_ACCESS_TOKEN=default-token\n", encoding="utf-8")
            chosen.write_text("NH_ACCESS_TOKEN=chosen-token\n", encoding="utf-8")
            self.assertEqual(load_live_environment(default, env_file=chosen, environ={}),
                             {"NH_ACCESS_TOKEN": "chosen-token"})
            with self.assertRaisesRegex(ValueError, "찾을 수"):
                load_live_environment(default, env_file=Path(directory) / "missing.env",
                                      environ={"NH_ACCESS_TOKEN": "inherited-token"})

    def test_real_mode_and_bad_encoding_fail_without_values(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / ".env"
            path.write_text("NH_ENV=PRIVATE_REAL\n", encoding="utf-8")
            with self.assertRaises(ValueError) as caught:
                load_live_environment(path, environ={})
            self.assertNotIn("PRIVATE_REAL", str(caught.exception))
            path.write_bytes(b"# comment\nNH_APP_KEY=PRIVATE_VALUE\xff")
            with self.assertRaises(ValueError) as caught:
                load_live_environment(path, environ={})
            self.assertIn("2행", str(caught.exception))
            self.assertNotIn("PRIVATE_VALUE", str(caught.exception))

    def test_live_uses_script_parent_file_without_logging_credentials(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            base = root / "trading" / "engine"
            base.mkdir(parents=True)
            (root / ".env").write_text(
                "NH_ENV=DEMO\nNH_APP_KEY=FAKE_FILE_KEY\nNH_APP_SECRET=FAKE_FILE_SECRET\n",
                encoding="utf-8",
            )
            config = demo_config().to_dict()
            config["naver"]["symbol"] = "TEST_NAVER"
            config["index"]["symbol"] = "TEST_INDEX"
            config_path = root / "config.json"
            config_path.write_text(json.dumps(config), encoding="utf-8")
            args = SimpleNamespace(config=config_path, output=root / "output", duration=1, env_file=None)
            fake_client = SimpleNamespace(run=lambda *args, **kwargs: None)
            with patch.object(run, "BASE", base), \
                    patch.dict("os.environ", {"NH_ACCESS_TOKEN": "OLD_FOREIGN_TOKEN"}, clear=True), \
                    patch("opportunity.nh_websocket.NHWebSocketClient", return_value=fake_client) as constructor, \
                    patch.object(run.asyncio, "run", return_value=None), \
                    patch("urllib.request.OpenerDirector.open", side_effect=AssertionError("인증 호출 금지")):
                output, summary = run.execute_live(args)
            provider = constructor.call_args.kwargs["session_provider"]
            self.assertEqual(provider.environ, {"NH_ENV": "DEMO", "NH_APP_KEY": "FAKE_FILE_KEY",
                                               "NH_APP_SECRET": "FAKE_FILE_SECRET"})
            self.assertEqual(summary["orders_sent"], 0)
            for path in output.iterdir():
                text = path.read_text(encoding="utf-8")
                for secret in ("FAKE_FILE_KEY", "FAKE_FILE_SECRET", "OLD_FOREIGN_TOKEN"):
                    self.assertNotIn(secret, text)

    def test_cli_accepts_env_file_only_for_live(self):
        summary = {"statuses": {}}
        with patch.object(run, "execute_live", return_value=(Path.cwd(), summary)) as handler, \
                contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(run.main(["live", "--config", "fake-config", "--env-file", "chosen.env"]), 0)
        self.assertEqual(handler.call_args.args[0].env_file, "chosen.env")

    def test_offline_modes_do_not_load_environment(self):
        with TemporaryDirectory() as directory, \
                patch("opportunity.environment.load_live_environment", side_effect=AssertionError("환경 읽기 금지")), \
                patch("urllib.request.OpenerDirector.open", side_effect=AssertionError("인증 호출 금지")):
            root = Path(directory)
            config = root / "config.json"
            config.write_text(json.dumps(demo_config().to_dict()), encoding="utf-8")
            empty = root / "empty.jsonl"
            empty.write_text("", encoding="utf-8")
            run.execute_demo(SimpleNamespace(output=root / "demo"))
            run.execute_replay(SimpleNamespace(config=config, input=empty, decisions=None, output=root / "replay"))
            run.execute_ws_replay(SimpleNamespace(config=config, input=empty, synthetic=True, output=root / "ws-replay"))


if __name__ == "__main__":
    unittest.main()
