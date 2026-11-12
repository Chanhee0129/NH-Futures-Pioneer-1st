"""규칙 모드는 모델 설정 없이 실행되고, LLM 사용은 명시적으로 복원된다."""
import builtins
import json
from pathlib import Path
import sys
from types import SimpleNamespace
from unittest.mock import patch

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from week04 import run


def forbid_llm_import(name, *args, **kwargs):
    if name.startswith(("week04.trading.llm_decision", "llm_bridge", "week04.trading.riskcollector")):
        raise AssertionError("규칙 실행에서 LLM 모듈을 불러오면 안 됩니다.")
    return _IMPORT(name, *args, **kwargs)


_IMPORT = builtins.__import__


def test_toggle_preserves_explicit_demo_and_app_token_options():
    flags = ["--demo-orders", "--use-app-token"]
    off = run.pipeline_arguments(run.arguments([*flags, "--no-llm"]))
    assert off[off.index("--llm-provider") + 1] == "none"
    assert off[off.index("--mode") + 1] == "demo"
    assert "--demo-orders" in off and "--use-app-token" in off and "--warmup" in off
    on = run.pipeline_arguments(run.arguments([*flags, "--llm"]))
    assert on[on.index("--llm-provider") + 1] == "configured"
    assert run.arguments([]).llm_enabled is True
    with pytest.raises(SystemExit):
        run.arguments(["--llm", "--no-llm"])


def test_quant_config_check_ignores_missing_model_settings(tmp_path, capsys):
    cfg = tmp_path / "market.json"
    cfg.write_text("{}", encoding="utf-8")
    with patch("builtins.__import__", side_effect=forbid_llm_import), \
            patch("urllib.request.build_opener", side_effect=AssertionError("외부 호출 금지")):
        assert run.main(["--no-llm", "--check-config", "--config", str(cfg),
                         "--env-file", str(tmp_path / "missing.env")]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["llm_enabled"] is False
    assert result["claude_key_required"] is False
    assert result["model"] is None and result["network_calls"] == 0
    assert result["ready_to_start"] is True


def test_quant_config_check_still_requires_market_file(tmp_path, capsys):
    with patch("builtins.__import__", side_effect=forbid_llm_import):
        assert run.main(["--no-llm", "--check-config", "--config", str(tmp_path / "missing.json")]) == 1
    assert json.loads(capsys.readouterr().out)["ready_to_start"] is False


@pytest.mark.parametrize("option", ["--llm-evidence", "--llm-risk-config"])
def test_quant_mode_rejects_ignored_llm_inputs(option, capsys):
    with patch("builtins.__import__", side_effect=forbid_llm_import):
        assert run.main(["--no-llm", option, "unused.json"]) == 2
    assert "--no-llm" in capsys.readouterr().err


def test_quant_launcher_reaches_engine_without_model_import_or_env_read(tmp_path):
    cfg = tmp_path / "market.json"
    cfg.write_text("{}", encoding="utf-8")
    calls = []

    def fake_main():
        calls.append(sys.argv[:])
        return 0

    module = SimpleNamespace(main=fake_main)
    spec = SimpleNamespace(loader=SimpleNamespace(exec_module=lambda module: None))
    previous = sys.argv
    with patch("builtins.__import__", side_effect=forbid_llm_import), \
            patch.object(run.importlib.util, "spec_from_file_location", return_value=spec), \
            patch.object(run.importlib.util, "module_from_spec", return_value=module):
        assert run.main(["--no-llm", "--demo-orders", "--use-app-token", "--config", str(cfg),
                         "--env-file", str(tmp_path / "missing.env")]) == 0
    assert sys.argv is previous
    assert len(calls) == 1
    argv = calls[0]
    assert argv[argv.index("--llm-provider") + 1] == "none"
    assert "--demo-orders" in argv and "--use-app-token" in argv


@pytest.mark.parametrize("llm_flag", ["--llm", "--no-llm"])
def test_cost_toggle_is_independent_and_only_overrides_when_explicit(llm_flag):
    default = run.arguments([llm_flag])
    assert default.cost_filter_enabled is None
    assert "--cost-filter" not in run.pipeline_arguments(default)
    assert "--no-cost-filter" not in run.pipeline_arguments(default)
    for flag, enabled in (("--cost-filter", True), ("--no-cost-filter", False)):
        args = run.arguments([llm_flag, flag])
        assert args.cost_filter_enabled is enabled
        assert flag in run.pipeline_arguments(args)
    with pytest.raises(SystemExit):
        run.arguments(["--cost-filter", "--no-cost-filter"])
