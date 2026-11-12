"""뉴스 수집 전용 진단의 성공·부분 실패·빈 피드와 실행 경계를 검사한다."""
import builtins
import json
from pathlib import Path
import sys
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from week04.validation import check_newsroom


@pytest.fixture
def isolated(monkeypatch):
    state = SimpleNamespace(instances=[], loggers=[], reports=[], sleeps=[])

    class Logger:
        def __init__(self, output):
            self.output, self.closed = output, False
            state.loggers.append(self)

        def close(self):
            self.closed = True

    class Collector:
        def __init__(self, logger, **kwargs):
            assert kwargs == {"cycle_timeout_seconds": 30}
            self.logger, self.closed, self.count = logger, False, 0
            state.instances.append(self)

        def poll_once(self):
            if not state.reports:
                raise AssertionError("예상하지 않은 추가 수집")
            value = state.reports.pop(0)
            if isinstance(value, BaseException):
                raise value
            self.last, self.count = value, self.count + 1
            return SimpleNamespace(coverage=value["coverage"], missing_sources=value.get("missing_sources", []))

        def summary(self):
            return {"last_collection": self.last}

        def close(self):
            self.closed = True
            return True

    original_import = builtins.__import__

    def no_execution_import(name, *args, **kwargs):
        if name.startswith(("opportunity.environment", "opportunity.demo_broker", "opportunity.decision_providers",
                            "week04.trading.llm_decision.environment", "week04.trading.llm_decision.anthropic_provider")):
            raise AssertionError("뉴스 검사에서 매매·모델 설정 모듈을 사용하면 안 됩니다.")
        return original_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", no_execution_import)
    monkeypatch.setattr(check_newsroom, "DecisionLogger", Logger)
    monkeypatch.setattr(check_newsroom, "LiveEvidenceCollector", Collector)
    monkeypatch.setattr(check_newsroom.time, "sleep", state.sleeps.append)
    monkeypatch.setattr("urllib.request.build_opener", lambda *a, **kw: pytest.fail("외부 접속 금지"))
    return state


def collection(*, verified=3, status="COMPLETE", recovered=2, quarantined=0):
    complete = status == "COMPLETE"
    return {"coverage": "COMPLETE" if complete else "INCOMPLETE",
            "missing_sources": [] if complete else ["SAMSUNG_NEWSROOM_KR"],
            "sources": [{"source": "SAMSUNG_NEWSROOM_KR", "status": status,
                         "documents_verified": verified, "timestamp_recovered_items": recovered,
                         "quarantined_items": quarantined,
                         "text": "절대 터미널로 복사하지 않을 기사 본문"}]}


def read_report(output):
    return json.loads((output / "report.json").read_text(encoding="utf-8"))


def test_repeated_real_collector_contract_needs_no_credentials_and_closes(isolated, tmp_path, capsys):
    isolated.reports = [collection(), collection(recovered=0)]
    output = tmp_path / "new"
    assert check_newsroom.main(["--cycles", "2", "--interval", "1", "--output", str(output)]) == 0
    report = read_report(output)
    assert report["success"] is True and len(report["checks"]) == 2
    assert report["llm_calls"] == report["broker_calls"] == report["orders_sent"] == 0
    assert report["checks"][0]["timestamp_recovered_items"] == 2
    assert report["checks"][1]["timestamp_recovered_items"] == 0
    assert isolated.sleeps == [1]
    assert isolated.instances[0].closed and isolated.loggers[0].closed
    assert isolated.loggers[0].output == output / "audit"
    captured = capsys.readouterr()
    assert "절대 터미널로" not in captured.out + captured.err
    assert json.loads(captured.out) == report


def test_partial_cycle_never_becomes_success_from_other_complete_cycles(isolated, tmp_path):
    isolated.reports = [collection(), collection(status="PARTIAL", verified=1, quarantined=1)]
    output = tmp_path / "partial"
    assert check_newsroom.main(["--cycles", "2", "--interval", "1", "--output", str(output)]) == 1
    report = read_report(output)
    assert report["success"] is False and report["reason"] == "news_collection_incomplete"
    assert report["checks"][1]["sources"][0]["status"] == "PARTIAL"
    assert report["checks"][1]["quarantined_items"] == 1


def test_empty_complete_feed_is_not_reported_as_verified_article(isolated, tmp_path):
    isolated.reports = [collection(verified=0, recovered=0)]
    output = tmp_path / "empty"
    assert check_newsroom.main(["--output", str(output)]) == 1
    report = read_report(output)
    assert report["reason"] == "no_recent_relevant_article"
    assert report["checks"][0]["collection_complete"] is True
    assert report["checks"][0]["body_verified"] is False


def test_unexpected_failure_is_recorded_without_exposing_exception_text(isolated, tmp_path, capsys):
    isolated.reports = [RuntimeError("private-response-secret")]
    output = tmp_path / "error"
    assert check_newsroom.main(["--output", str(output)]) == 1
    report = read_report(output)
    assert report["success"] is False and report["reason"] == "newsroom_check_failed"
    assert report["error_type"] == "RuntimeError"
    assert isolated.instances[0].closed and isolated.loggers[0].closed
    captured = capsys.readouterr()
    assert "private-response-secret" not in captured.out + captured.err
    assert "private-response-secret" not in (output / "report.json").read_text(encoding="utf-8")


def test_existing_output_is_not_touched(isolated, tmp_path, capsys):
    marker = tmp_path / "keep.txt"
    marker.write_text("keep", encoding="utf-8")
    assert check_newsroom.main(["--output", str(tmp_path)]) == 2
    assert marker.read_text(encoding="utf-8") == "keep"
    assert not isolated.instances and not isolated.loggers
    assert json.loads(capsys.readouterr().err)["reason"] == "new_output_directory_required"


@pytest.mark.parametrize("argv", [["--cycles", "0"], ["--cycles", "4"], ["--interval", "0"], ["--interval", "61"]])
def test_invalid_bounds_stop_before_creating_collector(isolated, argv):
    with pytest.raises(SystemExit) as error:
        check_newsroom.main(argv)
    assert error.value.code == 2
    assert not isolated.instances and not isolated.loggers
