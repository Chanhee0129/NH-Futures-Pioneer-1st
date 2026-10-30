"""공유할 run.py를 직접 검증. 실제 키/네트워크/주문은 사용하지 않는다."""
from __future__ import annotations

import ast
import contextlib
import importlib.util
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime
from unittest.mock import patch

import test_demo_validation as fixtures
import test_strategy_validation as scenarios

WEEK_DIR = Path(__file__).resolve().parents[1]
SOURCE = WEEK_DIR / "run.py"
MODULE_NAME = "_standalone_week02_validation"


def load_application():
    spec = importlib.util.spec_from_file_location(MODULE_NAME, SOURCE)
    module = importlib.util.module_from_spec(spec)
    sys.modules[MODULE_NAME] = module
    spec.loader.exec_module(module)
    return module


class SharedFileChecks(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = sys.modules[MODULE_NAME]

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="standalone_check_", dir=WEEK_DIR / "test")
        self.addCleanup(self.temporary.cleanup)
        self.share = Path(self.temporary.name) / "week02"
        self.share.mkdir()
        self.copy = self.share / "run.py"
        shutil.copyfile(SOURCE, self.copy)
        self.empty_workdir = Path(self.temporary.name) / "unrelated_working_directory"
        self.empty_workdir.mkdir()

    def invoke_isolated(self, arguments):
        # 별도 프로세스에는 run.py만 두고 테스트 폴더·인증정보·로컬 모듈 경로를 제공하지 않는다.
        bootstrap = r'''
import os, runpy, sys
from pathlib import Path
source, arguments = sys.argv[1], sys.argv[2:]
def forbid_side_effects(event, args):
    if event.startswith("socket.") and event not in {"socket.__new__"}:
        raise AssertionError("설정 확인 중 네트워크 접근")
    if event == "open":
        filename, mode, flags = args
        if isinstance(filename, (str, bytes, os.PathLike)):
            if Path(os.fsdecode(filename)).name.startswith(".env"):
                raise AssertionError("설정 확인 중 인증정보 읽기")
        if isinstance(mode, str) and any(letter in mode for letter in "wax+"):
            raise AssertionError("설정 확인 중 파일 쓰기")
        if isinstance(flags, int) and flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND):
            raise AssertionError("설정 확인 중 파일 쓰기")
    if event in {"os.mkdir", "os.remove", "os.rmdir", "os.rename"}:
        raise AssertionError("설정 확인 중 파일 변경")
sys.addaudithook(forbid_side_effects)
sys.argv = [source, *arguments]
runpy.run_path(source, run_name="__main__")
'''
        return subprocess.run(
            [sys.executable, "-I", "-B", "-c", bootstrap, str(self.copy), *arguments],
            cwd=self.empty_workdir, capture_output=True, encoding="utf-8", errors="replace",
            env={**os.environ, "PYTHONIOENCODING": "utf-8"}, timeout=20,
        )

    def test_run_file_imports_only_standard_library(self):
        tree = ast.parse(SOURCE.read_text(encoding="utf-8-sig"))
        imports = []
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imports.extend(alias.name.split(".")[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom):
                self.assertEqual(node.level, 0, "로컬 상대 import 금지")
                imports.append((node.module or "").split(".")[0])
        self.assertTrue(imports)
        self.assertFalse(set(imports) - (sys.stdlib_module_names | {"__future__"}))
        self.assertFalse({"test_api", "test_schedule", "demo_broker"} & set(imports))

    def test_only_run_file_previews_from_unrelated_workdir_without_credentials_or_io(self):
        result = self.invoke_isolated(["--date", "20261028"])
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        config, _ = json.JSONDecoder().raw_decode(result.stdout)
        self.assertEqual(config["environment"], "DEMO")
        self.assertEqual((config["symbol"], config["quantity"]), ("A676C000", 10))
        self.assertEqual(Path(config["results"]), self.share / "results")
        self.assertTrue(config["schedule"]["cutoff"].endswith("14:59:00+09:00"))
        self.assertTrue(config["schedule"]["entry"].endswith("15:00:00+09:00"))
        self.assertTrue(config["schedule"]["exit"].endswith("15:30:00+09:00"))
        self.assertEqual(list(self.share.iterdir()), [self.copy])
        self.assertFalse(list(self.empty_workdir.iterdir()))

    def test_help_works_without_test_directory_or_env(self):
        result = self.invoke_isolated(["--help"])
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("--demo-orders", result.stdout)
        self.assertEqual(list(self.share.iterdir()), [self.copy])

    def test_invalid_cli_is_rejected_without_credentials_or_io(self):
        cases = (
            ["--quantity", "0"], ["--quantity", "21"], ["--quantity", "1.5"],
            ["--symbol", "A656C000"], ["--exit", "15:33"],
            ["--cutoff", "15:01"], ["--date", "20260230"], ["--resume"],
        )
        for arguments in cases:
            with self.subTest(arguments=arguments):
                result = self.invoke_isolated(["--date", "20261028", *arguments])
                self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
                self.assertNotIn("Traceback", result.stderr)
                self.assertEqual(list(self.share.iterdir()), [self.copy])

    def test_valid_quantity_limits_preview_without_io(self):
        for quantity in ("1", "20"):
            with self.subTest(quantity=quantity):
                result = self.invoke_isolated(["--date", "20261028", "--quantity", quantity])
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                config, _ = json.JSONDecoder().raw_decode(result.stdout)
                self.assertEqual(config["quantity"], int(quantity))

    def test_paths_preserve_existing_results_env_and_runtime_locations(self):
        self.assertEqual(self.app.ENV_FILE, WEEK_DIR / ".env")
        self.assertEqual(self.app.RESULT_DIR, WEEK_DIR / "results")
        self.assertEqual(self.app.RUNTIME_DIR, WEEK_DIR / "runtime" / "scheduled_demo")
        self.assertEqual(self.app.RuntimeGuard().path, self.app.RUNTIME_DIR / "active.json")

    def test_resume_uses_saved_symbol_quantity_schedule_without_new_configuration(self):
        app = self.app
        plan = app.make_schedule("20261027", "09:50", "10:00", "10:30")
        state = {"version": 1, "phase": "holding", "purpose": "strategy", "quantity": 10,
                 "symbol": "A676C000", "day": "20261027", "schedule": plan.public()}
        output = io.StringIO()
        with contextlib.ExitStack() as stack:
            stack.enter_context(contextlib.redirect_stdout(output))
            stack.enter_context(patch.object(Path, "read_text", return_value=json.dumps(state)))
            for name in ("mkdir", "open", "write_text"):
                stack.enter_context(patch.object(Path, name, side_effect=AssertionError("파일 쓰기 금지")))
            clock = stack.enter_context(patch.object(app, "datetime", wraps=datetime))
            clock.now.return_value = fixtures.NOW
            stack.enter_context(patch.object(app, "Recorder", return_value=fixtures.ControllerLog("OFFLINE_RESULT")))
            execute = stack.enter_context(patch.object(app, "execute_demo", return_value=True))
            code = app.main(["--demo-orders", "--resume", "--quantity", "1", "--symbol", "A656C000",
                             "--cutoff", "12:00", "--entry", "12:10", "--exit", "12:30"])
        self.assertEqual(code, 0, output.getvalue())
        args, _, actual_plan = execute.call_args.args
        self.assertEqual((args.quantity, args.symbol), (10, "A676C000"))
        self.assertEqual(actual_plan.public(), plan.public())


class StandaloneSuite(unittest.TestSuite):
    def run(self, result, debug=False):
        app = load_application()
        def blocked(*args, **kwargs):
            raise AssertionError("실제 네트워크 또는 인증정보 접근 금지")
        try:
            with contextlib.ExitStack() as stack:
                stack.enter_context(patch.object(tempfile, "tempdir", str(WEEK_DIR / "test")))
                for fixture_module in (fixtures, scenarios):
                    stack.enter_context(patch.multiple(fixture_module, api=app, broker=app, schedule=app))
                stack.enter_context(patch("socket.create_connection", side_effect=blocked))
                stack.enter_context(patch("urllib.request.OpenerDirector.open", side_effect=blocked))
                stack.enter_context(patch.object(app, "read_settings", side_effect=blocked))
                return super().run(result, debug)
        finally:
            sys.modules.pop(MODULE_NAME, None)


def load_tests(loader, standard_tests, pattern):
    suite = StandaloneSuite()
    for case in (SharedFileChecks, fixtures.BrokerChecks, fixtures.TransportChecks,
                 fixtures.ControllerChecks, scenarios.MultiContractSessionChecks,
                 scenarios.MultiContractBrokerChecks):
        suite.addTests(loader.loadTestsFromTestCase(case))
    return suite


if __name__ == "__main__":
    unittest.main()
