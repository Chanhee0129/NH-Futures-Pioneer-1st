"""거래 경과 조회의 연결·재평가·체결 해석 검사. 실제 API·모델·주문 호출 없음."""
import copy
from contextlib import ExitStack
from datetime import datetime, timedelta, timezone
import importlib.util
import io
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch
import uuid


ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location("trade_query_target", ROOT / "run.py")
run = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(run)
AT = datetime(2026, 11, 4, 0, 0, tzinfo=timezone.utc)
QUERY_AT = AT + timedelta(minutes=10)
SID = "query_fixture_session"


def election_snapshot(at, changed=False):
    contests = []
    for state in sorted(run.ELECTION_STATES):
        contests.append({"id": "senate:" + state, "chamber": "senate",
            "jurisdiction": {"country": "US", "state": state}, "seats": 1,
            "special": state in {"FL", "OH"}, "totalVotes": 0, "reportingPct": 0,
            "updatedAt": at.isoformat(), "call": None,
            "candidates": [{"id": state + party, "name": state + party,
                "group": party, "votes": 0, "pct": 0, "winner": False} for party in ("dem", "rep")]})
    if changed:
        contests[0]["totalVotes"] = 10
        for c, votes in zip(contests[0]["candidates"], (7, 3)):
            c.update(votes=votes, pct=votes * 10)
    raw = {"test": False, "generatedAt": at.isoformat(), "dataAsOf": at.isoformat(),
           "election": {"country": "US", "date": "2026-11-03",
                        "chambers": [{"id": "senate", "seats": 100, "up": 35,
                            "holdover": {"dem": 32, "rep": 31, "ind": 2}}]}, "contests": contests}
    return {"status": "OK", "requested_at": (at - timedelta(seconds=1)).isoformat(),
            "received_at": at.isoformat(), "data_as_of": at.isoformat(),
            "generated_at": at.isoformat(), "raw": raw, "summary": run.inspect_election(raw)}


def decision(payload, label="ALLOW"):
    return {"relationship_id": payload["relationship_id"], "model": run.LLM_MODEL,
            "horizon_minutes": payload["horizon_minutes"], "economic_plausibility": "POSSIBLE",
            "transmission_direction": "NEGATIVE" if label == "VETO" else "AMBIGUOUS" if label == "ABSTAIN" else "POSITIVE",
            "hypotheses": {k: {"assessment": "NOT_REJECTED" if k == "H_ZERO" else "POSSIBLE",
                                "reason": "모의 검증을 위한 조건부 경제 경로 설명입니다."} for k in ("H_PLUS", "H_MINUS", "H_ZERO")},
            "horizon_assessment": "COMPATIBLE",
            "main_uncertainties": ["모의 시험의 확인되지 않은 변수입니다."] * 5,
            "semantic_decision": label,
            "reason": {"ALLOW": "새 개표 자료를 반영해도 기존 상승 경로가 상대적으로 우세하다는 모의 판단입니다.",
                       "VETO": "새 개표 자료에서는 반대 방향의 경로가 더 우세하다는 모의 판단입니다.",
                       "ABSTAIN": "새 개표 자료만으로 두 방향의 우열을 정할 수 없다는 모의 판단입니다."}[label]}


def config():
    args = run.make_parser().parse_args(["--mode", "collect", "--date", "2026-11-04", "--start", "09:00", "--end", "23:30"])
    with patch.object(run, "now_utc", return_value=AT):
        return run.configuration(args)[0]


def fixture_case(label="ALLOW"):
    signal = {"id": "1", "side": 1, "reference": .70, "p": .71,
              "created_at": AT.isoformat(), "reference_generation": 1,
              "source_price_freshness_verified": False}
    context = run.election_context(election_snapshot(AT), None, AT)
    payload = run.build_review_payload(signal, SID, context, config(), AT)
    output = decision(payload, label)
    return {"key": payload["relationship_id"], "candidate": signal, "payload": payload,
            "input_sha256": run.digest(payload), "prompt_sha256": run.digest(run.INLINE_LLM_PROMPT),
            "schema_sha256": run.digest(run.LLM_SCHEMA), "policy": "shadow", "status": "OK",
            "decision": output, "raw_text": json.dumps(output, ensure_ascii=False),
            "captured_at": AT.isoformat(), "started_at": AT.isoformat(),
            "completed_at": (AT + timedelta(seconds=5)).isoformat(),
            "model_digest": run.LLM_MODEL_DIGEST,
            "runtime": {"options": copy.deepcopy(run.LLM_OPTIONS), "think": False}}


def fixture_trade(case=None):
    case = case or fixture_case()
    return {"id": "trade_fixture_001", "session_id": SID, "side": 1,
            "signal": copy.deepcopy(case["candidate"]), "reference": .70,
            "legs": {"entry": {"purpose": "entry", "side": 1, "quantity": 1,
                "submitted_at": (AT + timedelta(seconds=6)).isoformat(), "status": "FILLED", "broker_id": "1001",
                "fill": {"quantity": 1, "price": 100., "time": (AT + timedelta(seconds=8)).isoformat(),
                         "received_at": (AT + timedelta(seconds=9)).isoformat()}}}}


def quote(at=QUERY_AT):
    return {"received_at": at.isoformat(), "observed_at": at.isoformat(),
            "bid": 100.10, "ask": 100.12, "bid_qty": 2, "ask_qty": 2, "spread_ticks": 2}


def populate_run(root, changed=True, initial="ALLOW"):
    directory = Path(root) / "results" / "new_run_fixture"
    directory.mkdir(parents=True)
    case = fixture_case(initial)
    trade = fixture_trade(case)
    manifest = {"session": {"id": SID, "status": "RUNNING"}, "config": config()}
    run.atomic_json(directory / "manifest.json", manifest)
    run.atomic_json(directory / "llm_cases" / (case["key"] + ".json"), case)
    run.atomic_json(directory / "election_snapshots" / "01.json", election_snapshot(AT))
    run.atomic_json(directory / "election_snapshots" / "02.json", election_snapshot(QUERY_AT - timedelta(seconds=1), changed))
    state = {"version": run.VERSION, "session": manifest["session"], "result_directory": str(directory.resolve()),
             "active": trade, "trades": []}
    run.atomic_json(Path(root) / "runtime" / "run_new" / "fixture.json", {**state, "checksum": run.digest(state)})
    event = {"at": (QUERY_AT - timedelta(seconds=1)).isoformat(), "event": "fixture_observation"}
    (directory / "events.jsonl").write_text(json.dumps(event) + "\n", encoding="utf-8")
    q = quote(QUERY_AT - timedelta(seconds=1))
    fields = ["received_at", "observed_at", "bid", "ask", "bid_qty", "ask_qty", "spread_ticks"]
    (directory / "quotes.csv").write_text(",".join(fields) + "\n" + ",".join(str(q[k]) for k in fields) + "\n", encoding="utf-8")
    return directory, case, trade


def mock_infer(label="ALLOW", completed=None):
    def infer(payload):
        return {"status": "OK", "decision": decision(payload, label), "error": None,
                "completed_at": (completed or QUERY_AT + timedelta(seconds=2)).isoformat(),
                "raw_text": json.dumps(decision(payload, label), ensure_ascii=False)}
    return Mock(side_effect=infer)


def invoke_status(root, directory, label="ALLOW", extra=None, infer=None):
    """실제 CLI 분기를 사용하되 NH 접근과 주문 함수는 호출 시 즉시 실패시킨다."""
    stream = io.StringIO()
    inference = infer or mock_infer(label)
    original_client = run.NHClient
    with ExitStack() as stack:
        stack.enter_context(patch.object(run, "ROOT", Path(root)))
        stack.enter_context(patch.object(run, "now_utc", return_value=QUERY_AT))
        stack.enter_context(patch("sys.stdout", stream))
        orders = stack.enter_context(patch.object(original_client, "send_order", side_effect=AssertionError("조회 주문 금지")))
        credentials = stack.enter_context(patch.object(run, "credentials", side_effect=AssertionError("조회 자격증명 접근 금지")))
        broker = stack.enter_context(patch.object(run, "NHClient", side_effect=AssertionError("조회 계좌 접근 금지")))
        executor = stack.enter_context(patch.object(run, "Executor", side_effect=AssertionError("조회 실행기 접근 금지")))
        stack.enter_context(patch.object(run.QwenLocal, "infer", side_effect=inference))
        code = run.main(["--mode", "status", "--run-dir", str(directory)] + (extra or []))
        proof = {"send_order_calls": orders.call_count, "broker_client_constructions": broker.call_count,
                 "credentials_calls": credentials.call_count, "executor_constructions": executor.call_count,
                 "inference_calls": inference.call_count}
    paths = sorted((directory / "trade_queries").glob("*/report.json"))
    report = json.loads(paths[-1].read_text(encoding="utf-8")) if paths else None
    return {"code": code, "stdout": stream.getvalue(), "proof": proof, "report": report}, inference


class ProgressTests(unittest.TestCase):
    def setUp(self):
        self.case = fixture_case()
        self.trade = fixture_trade(self.case)
        self.link = run.build_trade_link(self.trade, self.case, SID, "shadow", quote(), QUERY_AT)
        self.previous = election_snapshot(AT)
        self.latest = election_snapshot(QUERY_AT - timedelta(seconds=1), True)

    def test_maintained_changed_and_abstain_are_distinct(self):
        for label, expected in (("ALLOW", "MAINTAINED"), ("VETO", "CHANGED"), ("ABSTAIN", "UNDETERMINED")):
            with self.subTest(label=label):
                result = run.evaluate_trade_progress(self.link, self.latest, self.previous, QUERY_AT, mock_infer(label))
                self.assertEqual(result["status"], expected)
                self.assertEqual(result["orders_generated"], 0)

    def test_timestamp_only_update_has_no_new_observation_and_no_model_call(self):
        infer = mock_infer()
        latest = election_snapshot(QUERY_AT - timedelta(seconds=1))
        result = run.evaluate_trade_progress(self.link, latest, self.previous, QUERY_AT, infer)
        self.assertEqual(result["status"], "NO_NEW_OBSERVATION")
        infer.assert_not_called()

    def test_expired_period_does_not_infer(self):
        infer = mock_infer()
        result = run.evaluate_trade_progress(self.link, self.latest, self.previous, AT + timedelta(minutes=60), infer)
        self.assertEqual(result["status"], "EXPIRED")
        infer.assert_not_called()

    def test_old_or_failed_election_is_undetermined(self):
        for latest in (self.previous, {"status": "ERROR", "error": "MOCK_HTTP_FAILURE"}):
            infer = mock_infer()
            result = run.evaluate_trade_progress(self.link, latest, None, QUERY_AT, infer, max_age=300)
            self.assertEqual(result["status"], "UNDETERMINED")
            infer.assert_not_called()

    def test_zero_age_limit_allows_new_content_from_older_relay_for_read_only_review(self):
        latest = election_snapshot(AT + timedelta(seconds=1), True)
        latest.update(received_at=(QUERY_AT - timedelta(seconds=1)).isoformat(),
                      requested_at=(QUERY_AT - timedelta(seconds=2)).isoformat())
        infer = mock_infer()
        result = run.evaluate_trade_progress(self.link, latest, self.previous, QUERY_AT, infer, max_age=0)
        self.assertEqual(result["status"], "MAINTAINED")
        self.assertEqual(result["orders_generated"], 0)
        infer.assert_called_once()
        self.assertEqual(infer.call_args.args[0]["election"]["relay_age_seconds"], 599)

    def test_reevaluation_keeps_original_signal_and_does_not_extend_horizon(self):
        before = copy.deepcopy(self.link)
        infer = mock_infer()
        result = run.evaluate_trade_progress(self.link, self.latest, self.previous, QUERY_AT, infer)
        updated = infer.call_args.args[0]
        self.assertEqual(updated["political"], self.case["payload"]["political"])
        self.assertEqual(updated["proposed_side"], self.case["payload"]["proposed_side"])
        self.assertEqual(updated["horizon_minutes"], 50)
        self.assertEqual(result["original_window_end"], (AT + timedelta(minutes=60)).isoformat())
        self.assertEqual(self.link, before)

    def test_completion_after_original_deadline_is_expired(self):
        result = run.evaluate_trade_progress(self.link, self.latest, self.previous, QUERY_AT,
                    mock_infer(completed=AT + timedelta(minutes=61)))
        self.assertEqual(result["status"], "EXPIRED")
        self.assertIsNotNone(result["reevaluation"])

    def test_changed_prompt_prevents_same_criteria_claim(self):
        self.link["original_llm"]["prompt_sha256"] = "changed"
        infer = mock_infer()
        result = run.evaluate_trade_progress(self.link, self.latest, self.previous, QUERY_AT, infer)
        self.assertEqual(result["status"], "UNDETERMINED")
        infer.assert_not_called()

    def test_model_transport_failure_is_not_abstain(self):
        infer = Mock(return_value={"status": "ERROR", "decision": None, "error": "MOCK_TIMEOUT", "completed_at": QUERY_AT.isoformat()})
        result = run.evaluate_trade_progress(self.link, self.latest, self.previous, QUERY_AT, infer)
        self.assertEqual(result["status"], "UNDETERMINED")
        self.assertIn("MOCK_TIMEOUT", result["reason"])
        self.assertIsNone(result["reevaluation"]["response"]["decision"])


class ExecutionViewTests(unittest.TestCase):
    def test_gate_allowed_order_is_not_approved_entry_without_fill(self):
        case = fixture_case()
        case["policy"] = "gate"
        trade = fixture_trade(case)
        fill = trade["legs"]["entry"].pop("fill")
        trade["legs"]["entry"]["status"] = "ACKNOWLEDGED"
        pending = run.build_trade_link(trade, case, SID, "gate", quote(), QUERY_AT)
        self.assertTrue(pending["llm_allowed_order"])
        self.assertFalse(pending["llm_approved_entry"])
        self.assertIsNone(pending["actual_entry_confirmed"])
        trade["legs"]["entry"].update(status="FILLED", fill=fill)
        entered = run.build_trade_link(trade, case, SID, "gate", quote(), QUERY_AT)
        self.assertTrue(entered["llm_approved_entry"])

    def test_intent_and_acknowledgment_have_distinct_transmission_labels(self):
        case = fixture_case()
        trade = fixture_trade(case)
        trade["legs"]["entry"].pop("fill")
        for status, oid, text in (("INTENT", None, "전송 의도만 확인"), ("ACKNOWLEDGED", "1001", "접수 확인")):
            with self.subTest(status=status):
                trade["legs"]["entry"].update(status=status, broker_id=oid)
                link = run.build_trade_link(trade, case, SID, "shadow", quote(), QUERY_AT)
                stream = io.StringIO()
                with patch("sys.stdout", stream):
                    run.print_trade_original(link)
                self.assertIn(text, stream.getvalue())
                self.assertIn("실제 진입: 미확인", stream.getvalue())

    def test_unverified_original_link_is_not_presented_as_verified_allow(self):
        case = fixture_case()
        case["input_sha256"] = "tampered"
        link = run.build_trade_link(fixture_trade(case), case, SID, "shadow", quote(), QUERY_AT)
        stream = io.StringIO()
        with patch("sys.stdout", stream):
            run.print_trade_original(link)
        self.assertIn("최초 LLM 판단: 원본 연결 미확인", stream.getvalue())
        self.assertNotIn("최초 LLM 판단: ALLOW", stream.getvalue())

    def test_shadow_entry_after_abstain_is_never_llm_approved(self):
        case = fixture_case("ABSTAIN")
        view = run.build_trade_link(fixture_trade(case), case, SID, "shadow", quote(), QUERY_AT)
        self.assertTrue(view["actual_entry_confirmed"])
        self.assertFalse(view["llm_approved_entry"])
        self.assertEqual(view["entry_route"], "S1_RULE")

    def test_allow_completed_after_order_is_not_gate_approval(self):
        case = fixture_case()
        case["completed_at"] = (AT + timedelta(seconds=20)).isoformat()
        view = run.build_trade_link(fixture_trade(case), case, SID, "gate", quote(), QUERY_AT)
        self.assertFalse(view["llm_approved_entry"])
        self.assertEqual(view["decision_timing"], "AFTER_ORDER")

    def test_acknowledgment_is_not_fill(self):
        trade = fixture_trade()
        trade["legs"]["entry"].pop("fill")
        trade["legs"]["entry"]["status"] = "ACKNOWLEDGED"
        result = run.trade_execution_view(trade, quote(), QUERY_AT)
        self.assertEqual(result["state"], "PENDING")
        self.assertIsNone(result["entered"])
        self.assertIsNone(result["pnl"]["gross_usd"])

    def test_partial_fill_and_open_evaluation_are_separate(self):
        trade = fixture_trade()
        opened = run.trade_execution_view(trade, quote(), QUERY_AT)
        self.assertEqual(opened["state"], "OPEN")
        self.assertEqual(opened["pnl"]["kind"], "EVALUATION")
        self.assertAlmostEqual(opened["pnl"]["gross_usd"], 10.)
        trade["legs"]["entry"]["quantity"] = 2
        partial = run.trade_execution_view(trade, quote(), QUERY_AT)
        self.assertEqual(partial["state"], "PARTIAL")
        self.assertEqual(partial["position_quantity"], 1)

    def test_closed_trade_uses_realized_fill_pnl_and_verified_fee_only(self):
        trade = fixture_trade()
        trade.update(completion="CLOSED", estimated_net_pnl_usd=999)
        trade["legs"]["exit"] = {"purpose": "exit", "side": -1, "quantity": 1,
            "submitted_at": (AT + timedelta(minutes=2)).isoformat(), "status": "FILLED", "broker_id": "1002",
            "fill": {"quantity": 1, "price": 100.2, "time": (AT + timedelta(minutes=2, seconds=1)).isoformat(),
                     "received_at": (AT + timedelta(minutes=2, seconds=2)).isoformat()}}
        result = run.trade_execution_view(trade, quote(), QUERY_AT)
        self.assertEqual(result["state"], "CLOSED")
        self.assertEqual(result["pnl"]["kind"], "REALIZED")
        self.assertAlmostEqual(result["pnl"]["gross_usd"], 20.)
        self.assertIsNone(result["pnl"]["net_usd"])
        trade.update(fees_verified=True, observed_fee_usd=4., net_pnl_usd=16.)
        self.assertEqual(run.trade_execution_view(trade, quote(), QUERY_AT)["pnl"]["net_usd"], 16.)

    def test_stale_quotes_never_become_current_evaluation(self):
        result = run.trade_execution_view(fixture_trade(), quote(AT), QUERY_AT)
        self.assertEqual(result["state"], "OPEN")
        self.assertIsNone(result["pnl"]["gross_usd"])

    def test_valuation_uses_sixty_second_quote_limit_and_keeps_quote_time(self):
        for age in (60, 61):
            with self.subTest(age=age):
                quoted_at = QUERY_AT - timedelta(seconds=age)
                result = run.trade_execution_view(fixture_trade(), quote(quoted_at), QUERY_AT)
                if age == 60:
                    self.assertEqual(result["pnl"]["gross_usd"], 10.)
                    self.assertEqual(result["pnl"]["valuation_at"], quoted_at.isoformat())
                else:
                    self.assertIsNone(result["pnl"]["gross_usd"])


class QueryRouteTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory(dir=Path(__file__).parent)
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def test_three_required_query_outputs_generate_zero_orders(self):
        for label, changed, expected in (("ALLOW", True, "판단 유지"), ("VETO", True, "판단 변경"), ("ALLOW", False, "새 관측 없음")):
            with self.subTest(expected=expected):
                root = self.root / expected
                directory, case, trade = populate_run(root, changed)
                files = [directory / "llm_cases" / (case["key"] + ".json"), root / "runtime" / "run_new" / "fixture.json"]
                before = [p.read_bytes() for p in files]
                result, inference = invoke_status(root, directory, label)
                self.assertEqual(result["code"], 0)
                self.assertIn(expected, result["stdout"])
                self.assertLess(result["stdout"].index("최초 LLM 판단"), result["stdout"].index("경과:"))
                self.assertTrue(all(value == 0 for key, value in result["proof"].items() if key != "inference_calls"))
                self.assertEqual(inference.call_count, 1 if changed else 0)
                self.assertEqual([p.read_bytes() for p in files], before)

    def test_new_empty_collect_directory_does_not_hide_active_trade(self):
        directory, _, trade = populate_run(self.root)
        empty = self.root / "results" / "new_run_zzzz_empty_collect"
        run.atomic_json(empty / "manifest.json", {"session": {"id": "empty", "status": "RUNNING"}, "config": config()})
        args = run.make_parser().parse_args(["--mode", "status"])
        with patch.object(run, "ROOT", self.root):
            bundle, selected = run.query_select_run(args, QUERY_AT)
        self.assertEqual(Path(bundle["directory"]), directory.resolve())
        self.assertEqual(selected["trade_id"], trade["id"])
        self.assertEqual(selected["execution"]["state"], "OPEN")

    def test_repeat_query_same_snapshot_does_not_reinfer(self):
        directory, _, _ = populate_run(self.root)
        first, _ = invoke_status(self.root, directory)
        self.assertEqual(first["report"]["progress"]["status"], "MAINTAINED")
        second, infer = invoke_status(self.root, directory)
        self.assertIn("새 관측 없음", second["stdout"])
        infer.assert_not_called()

    def test_query_by_trade_id_and_no_reevaluate(self):
        directory, _, trade = populate_run(self.root)
        result, infer = invoke_status(self.root, directory, extra=["--trade-id", trade["id"], "--no-reevaluate"])
        self.assertEqual(result["report"]["trade_id"], trade["id"])
        self.assertIn("재평가 생략", result["stdout"])
        infer.assert_not_called()


def write_examples():
    stamp = datetime.now(run.KST).strftime("%Y%m%d_%H%M%S")
    out = ROOT / "archive" / "test" / "results" / ("trade_query_validation_" + stamp + "_" + uuid.uuid4().hex[:6])
    out.mkdir(parents=True)
    examples = []
    for index, (label, changed, name) in enumerate((("ALLOW", True, "판단 유지"), ("VETO", True, "판단 변경"), ("ALLOW", False, "새 관측 없음")), 1):
        root = out / ("fixture_" + str(index))
        directory, _, _ = populate_run(root, changed)
        result, _ = invoke_status(root, directory, label)
        assert result["code"] == 0 and name in result["stdout"]
        assert all(count == 0 for key, count in result["proof"].items() if key != "inference_calls")
        examples.append({"scenario": name, **result})
    transcript = "실제 모델·주문을 사용하지 않은 모의 조회 검증입니다.\n\n"
    for example in examples:
        transcript += "[" + example["scenario"] + "]\n" + example["stdout"] + "주문 함수 호출 계측: " + str(example["proof"]["send_order_calls"]) + "건\n\n"
    (out / "examples.txt").write_text(transcript, encoding="utf-8")
    (out / "summary.json").write_text(json.dumps({"synthetic": True, "actual_model_calls": 0,
        "total_order_calls": sum(x["proof"]["send_order_calls"] for x in examples), "examples": examples}, ensure_ascii=False, indent=2), encoding="utf-8")
    print(transcript)
    print("모의 검증 기록:", out)


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    if "--examples" in sys.argv:
        write_examples()
    else:
        unittest.main()
