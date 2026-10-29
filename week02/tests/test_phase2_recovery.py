"""Phase 2 production policy, deterministic clocks and blocked networking.
Legacy fixtures are reused as data/transport scaffolding, then explicitly upgraded.
"""
import copy
import contextlib
import io
import json
import threading
from dataclasses import asdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import Mock, patch

import test_average_prices as support
import test_early_exit_diagnostics as incident
import test_transient_read_recovery as recovery

run = support.run


def at(value):
    return datetime.strptime("20261028"+value, "%Y%m%d%H%M%S").replace(tzinfo=run.KST)


class Phase2RecoveryTests(incident.IncidentCase):
    def harness2(self, *, fault="timeout", api="order-history", count=0, until=None,
                 start="151000", delayed=False):
        h = recovery.TransientReadRecoveryTests.wired_harness(self, fault, failures=0)
        policy = (run.RecoveryPolicy("bounded_delayed", delayed_until="15:35", approval_reference="OFFLINE-TEST")
                  if delayed else run.RecoveryPolicy())
        s = h.session
        s.recovery_policy = policy
        s.store(recovery_policy=asdict(policy), execution_id="offline-phase2", scheduled_close=s.plan.exit.isoformat(),
                api_health="HEALTHY", api_observations={}, operator_attention=False, close_status="SCHEDULED")
        h.broker._read_observer = s.observe_read
        h.wire._read_observer = s.observe_read
        h.wire._read_guard = s.check_read_budget
        base = h.wire.transport.side_effect
        remaining = [count]
        h.failed_reads = []

        def transport(path, payload, authorization=None):
            name = next(k for k,v in run.PATHS.items() if v == path)
            due = name == api and h.moment[0] >= at(start) and (
                h.moment[0] < at(until) if until is not None else remaining[0] > 0)
            if due:
                remaining[0] -= 1
                h.failed_reads.append((h.moment[0], name))
                if fault == "timeout":
                    raise TimeoutError("offline")
                if fault == "disconnect":
                    raise ConnectionResetError("offline")
                if fault == "empty":
                    return 200, {}
                if fault == "auth":
                    return 401, {}
                if fault == "rate":
                    return 429, {}
                if fault == "server":
                    return 503, {}
                if fault == "business":
                    return 200, {"rsp_code":"99999", "rsp_msg":"offline"}
                if fault == "schema":
                    return 200, {"nrec":"1", "nxt_key":"", "Occurs1":[]}
                raise AssertionError(fault)
            status, body = base(path, payload, authorization)
            if name == "order-history":
                for raw, order in zip(body["Occurs1"], h.ledger):
                    raw["occurs1_exch_rcv_tm"] = order["exchange_received_time"].replace(":", "")
            return status, body

        h.wire.transport.side_effect = transport
        return h

    def scheduled(self, h):
        self.assertTrue(h.execute(), h.session.state.get("manual_reason"))
        self.assertEqual([(t.strftime("%H:%M:%S"), side, qty) for t,side,qty in h.sent],
                         [("15:00:00","SELL",10),("15:30:00","BUY",10)])
        self.assertTrue(h.session.state["flat_verified"])
        self.assertEqual(h.session.state["strategy_status"], "COMPLETED")
        self.assertFalse(any(e=="early_exit" for _,e,_ in h.events))
        h.broker.cancel_order.assert_not_called()
        return h

    def blocked(self, h):
        self.assertFalse(h.execute())
        self.assertEqual(len(h.sent),1)
        self.assertTrue(h.session.state["operator_attention"])
        self.assertFalse(h.session.state["flat_verified"])
        self.assertEqual(h.session.state["scheduled_close"],at("153000").isoformat())
        h.broker.cancel_order.assert_not_called()
        return h

    def test_timeout_once(self): self.scheduled(self.harness2(count=1))
    def test_empty_once(self): self.scheduled(self.harness2(fault="empty",count=1))
    def test_connection_once(self): self.scheduled(self.harness2(fault="disconnect",count=1))
    def test_three_failures_recover_without_early_exit(self):
        h=self.scheduled(self.harness2(count=3))
        self.assertTrue(any(e=="degraded_entered" for _,e,_ in h.events))
        self.assertGreaterEqual(h.session.state["recovery_attempts"],1)
    def test_order_history_recovers(self): self.scheduled(self.harness2(count=3,api="order-history"))
    def test_positions_recovers(self): self.scheduled(self.harness2(count=3,api="open-interest"))
    def test_outage_until_1512(self): self.scheduled(self.harness2(until="151200"))
    def test_outage_until_1515(self): self.scheduled(self.harness2(until="151500"))
    def test_outage_until_1529(self): self.scheduled(self.harness2(until="152900"))
    def test_outage_at_1530_saves_attention(self):
        h=self.blocked(self.harness2(until="153100"))
        self.assertEqual(h.session.state["close_status"],"DUE_BLOCKED")
        self.assertEqual(h.session.state["api_health"],"UNAVAILABLE")
        self.assertTrue(any(e=="scheduled_close_due" for _,e,_ in h.events))
        self.assertLess(h.moment[0], at("153010"))
    def test_delayed_opt_in_recovers_before_limit(self):
        h=self.harness2(until="153100",delayed=True)
        self.assertTrue(h.execute(),h.session.state.get("manual_reason"))
        self.assertEqual(len(h.sent),2)
        self.assertGreaterEqual(h.sent[-1][0],at("153100"))
        self.assertLess(h.sent[-1][0],at("153500"))
    def test_default_does_not_start_delayed_exit(self): self.blocked(self.harness2(until="153100"))
    def test_recovery_after_1535_never_sends(self): self.blocked(self.harness2(until="153600",delayed=True))

    def test_abrupt_process_stop_and_restart_reconciles_before_1530(self):
        h=self.harness2(until="151500")
        class SimulatedPowerLoss(BaseException): pass
        old_sleep=h.session.sleep
        def stop(seconds):
            old_sleep(seconds)
            if h.session.state.get("api_health")=="DEGRADED":
                raise SimulatedPowerLoss()
        h.session.sleep=stop
        with contextlib.redirect_stdout(io.StringIO()), self.assertRaises(SimulatedPowerLoss):
            h.session.run({"direction":"SELL"})
        saved=copy.deepcopy(h.session.state)
        run.verify_state_digest(saved)
        h.moment[0]=at("151500")
        guard=Mock(state=saved)
        restored=run.DemoSession(h.broker,h.session.log,guard,h.plan,support.SYMBOL,
            now=lambda:h.moment[0],sleep=old_sleep,wait=h.session.wait,monotonic=lambda:h.moment[0].timestamp(),
            resume=True,quantity=10,allowed_prefixes=("A67",),recovery_policy=run.RecoveryPolicy())
        h.wire._read_observer=restored.observe_read
        h.wire._read_guard=restored.check_read_budget
        with contextlib.redirect_stdout(io.StringIO()): restored.run(resume=True)
        self.assertEqual(restored.state["phase"],"completed")
        self.assertEqual(len(h.sent),2)
        self.assertEqual(h.sent[-1][0],at("153000"))

    def lost_ack(self, *, outage=False, partial=False):
        h=self.harness2(delayed=True)
        send=h.broker.send_order.side_effect
        transport=h.wire.transport.side_effect
        lost=[False]
        def new_send(*args):
            ack=send(*args)
            if args[1]=="BUY":
                lost[0]=True
                if partial: h.ledger[-1].update(filled=4,remaining=6)
                raise run.UnknownOrderOutcome("offline acknowledgement loss")
            return ack
        def new_transport(*args):
            if lost[0] and outage and h.moment[0]<at("153100"):
                raise TimeoutError("offline after acceptance")
            return transport(*args)
        h.broker.send_order.side_effect=new_send
        h.wire.transport.side_effect=new_transport
        return h

    def test_response_loss_reconciles_without_duplicate(self):
        h=self.lost_ack();self.assertTrue(h.execute());self.assertEqual(len(h.sent),2)
    def test_accepted_order_then_outage_read_only_recovery(self):
        h=self.lost_ack(outage=True);self.assertTrue(h.execute(),h.session.state.get("manual_reason"))
        self.assertEqual(len(h.sent),2);h.broker.cancel_order.assert_not_called()
    def test_partial_exit_and_outage_does_not_resend(self):
        h=self.lost_ack(outage=True,partial=True);self.assertFalse(h.execute())
        self.assertEqual(len(h.sent),2);h.broker.cancel_order.assert_not_called()
        self.assertFalse(h.session.state["flat_verified"])

    def changed_position(self, change):
        h=self.harness2(); positions=h.broker.positions.side_effect
        def altered():
            rows=positions()
            if h.moment[0]>=at("153000"):
                if change=="flat": return []
                rows[0].update(change)
            return rows
        h.broker.positions.side_effect=altered
        return h
    def test_external_position_change_blocks(self): self.blocked(self.changed_position({"quantity":9,"closable":9}))
    def test_already_flat_blocks_unmatched_exit(self): self.blocked(self.changed_position("flat"))
    def test_insufficient_closable_blocks(self): self.blocked(self.changed_position({"closable":1}))
    def test_existing_pending_order_blocks(self):
        h=self.harness2();orders=h.broker.orders.side_effect
        def altered():
            rows=orders()
            if h.moment[0]>=at("153000"):
                other=copy.deepcopy(rows[0]);other.update(id="99",filled=0,remaining=10)
                rows.append(other)
            return rows
        h.broker.orders.side_effect=altered;self.blocked(h)
    def test_recovery_at_152959(self): self.scheduled(self.harness2(until="152959"))
    def test_exact_1530(self): self.scheduled(self.harness2())
    def test_latest_validation_delay_crosses_1535(self):
        h=self.harness2(until="153459",delayed=True)
        # Wake just before the limit; snapshot delay passes the hard boundary.
        base_sleep=h.session.sleep; fired=[False]
        def sleep(seconds):
            base_sleep(seconds)
            if h.moment[0]>=at("153400") and not fired[0]:
                fired[0]=True;h.moment[0]=at("153459")
                h.session._clock_wall=h.moment[0];h.session._clock_mono=h.moment[0].timestamp()
        h.session.sleep=sleep
        transport=h.wire.transport.side_effect
        def delayed(*args):
            if h.moment[0]==at("153459"): h.moment[0]+=timedelta(seconds=2)
            return transport(*args)
        h.wire.transport.side_effect=delayed;self.blocked(h)
    def test_exact_1535(self): self.blocked(self.harness2(until="153500",delayed=True))
    def test_read_completion_after_scheduled_time_not_delayed_by_default(self):
        h=self.harness2(until="152959"); base=h.wire.transport.side_effect
        def slow(*args):
            if h.moment[0]>=at("153000"): h.moment[0]+=timedelta(seconds=2)
            return base(*args)
        h.wire.transport.side_effect=slow;self.blocked(h)
    def test_date_change_is_blocked(self):
        h=self.harness2();sleep=h.session.sleep
        def newday(seconds):
            sleep(seconds)
            if h.moment[0]>=at("151000"): h.moment[0]+=timedelta(days=1)
        h.session.sleep=newday;self.blocked(h)
    def test_timezone_equivalent_clock(self):
        h=self.harness2();h.session.now=lambda:h.moment[0].astimezone(timezone.utc)
        self.scheduled(h)
    def test_wall_clock_jump_with_monotonic_disagreement(self):
        h=self.harness2(); mono=[h.moment[0].timestamp()];sleep=h.session.sleep
        h.session.monotonic=lambda:mono[0]
        wait=h.session.wait
        def coordinated_wait(target):
            before=h.moment[0];result=wait(target)
            mono[0]+=(h.moment[0]-before).total_seconds()
            return result
        h.session.wait=coordinated_wait
        def jump(seconds):
            sleep(seconds);mono[0]+=seconds
            if h.moment[0]>=at("151000"): h.moment[0]+=timedelta(seconds=20)
        h.session.sleep=jump;self.blocked(h)
    def test_normal_lifecycle(self): self.scheduled(self.harness2())
    def test_zero_average_does_not_create_confirmed_pnl(self):
        h=self.scheduled(self.harness2());h.session.report(suffix="_corrected")
        result=next(c.args[1] for c in h.session.log.save.call_args_list if c.args[0]=="summary_corrected.json")
        self.assertIsNone(result["gross_pnl_krw"])
    def test_position_direction_mismatch(self): self.blocked(self.changed_position({"side":"BUY"}))
    def test_schema_error_not_transient(self): self.blocked(self.harness2(fault="schema",count=1))
    def test_business_error_not_transient(self): self.blocked(self.harness2(fault="business",count=1))
    def test_auth_failure_not_transient(self):
        h=self.blocked(self.harness2(fault="auth",count=1));self.assertEqual(h.session.state["manual_reason"],"authentication")
    def test_rate_limit_not_transient(self):
        h=self.blocked(self.harness2(fault="rate",count=1));self.assertEqual(h.session.state["manual_reason"],"rate_limit")
    def test_server_503_not_blindly_retried(self):
        h=self.blocked(self.harness2(fault="server",count=1));self.assertEqual(len(h.failed_reads),1)
    def test_duplicate_monitor_start_blocked(self):
        h=self.harness2();h.session._monitor_active=True
        with self.assertRaises(run.OrderNotSent): h.session.run({"direction":"SELL"})
        self.assertEqual(h.sent,[])
    def test_two_threads_cannot_start_same_monitor(self):
        h=self.harness2();ready=threading.Event();release=threading.Event();errors=[]
        preflight=h.session.preflight
        def held(signal):
            ready.set()
            if not release.wait(3): raise AssertionError("Synchronization timeout")
            return preflight(signal)
        h.session.preflight=held
        def worker():
            try: h.session.run({"direction":"SELL"})
            except BaseException as exc: errors.append(type(exc).__name__)
        thread=threading.Thread(target=worker);thread.start()
        try:
            self.assertTrue(ready.wait(3))
            with self.assertRaises(run.OrderNotSent): h.session.run({"direction":"SELL"})
        finally:
            release.set();thread.join(3)
        self.assertFalse(thread.is_alive());self.assertEqual(errors,[])
        self.assertEqual(len(h.sent),2)
    def test_completed_session_cannot_send_again(self):
        h=self.scheduled(self.harness2());h.session.run(resume=True);self.assertEqual(len(h.sent),2)
    def test_saved_entry_identity_does_not_match_latest_order(self):
        h=self.harness2();orders=h.broker.orders.side_effect
        def changed():
            rows=orders()
            if h.moment[0]>=at("151000"): rows[0]["quantity"]=9
            return rows
        h.broker.orders.side_effect=changed;self.blocked(h)
    def test_resume_existing_filled_exit_is_read_only(self):
        h=self.scheduled(self.harness2());h.session.store(phase="exit_pending",flat_verified=False)
        h.session.run(resume=True)
        self.assertEqual(len(h.sent),2);self.assertTrue(h.session.state["flat_verified"])
    def test_restart_after_schedule_cannot_use_normal_wake_tolerance(self):
        h=self.harness2();entry=self.parsed_order(0,side="2");entry["date"]="20261028"
        self.set_observations(h.session,entry);h.ledger.append(entry)
        h.session.store(phase="holding");h.moment[0]=at("153001")
        with contextlib.redirect_stdout(io.StringIO()): h.session.run(resume=True)
        self.assertEqual(h.sent,[])
        self.assertEqual(h.session.state["manual_reason"],"scheduled_close_missed_on_resume")
    def test_monitor_exception_is_persisted_without_abort_order(self):
        h=self.harness2(count=3);sleep=h.session.sleep
        def fail(seconds):
            if h.session.state.get("api_health")=="DEGRADED": raise RuntimeError("offline monitor failure")
            sleep(seconds)
        h.session.sleep=fail;self.blocked(h)
    def test_hash_detects_state_corruption(self):
        h=self.harness2();saved=copy.deepcopy(h.session.state);saved["quantity"]=9
        with self.assertRaises(ValueError): run.verify_state_digest(saved)
    def test_delayed_policy_requires_approval(self):
        with self.assertRaises(ValueError): run.RecoveryPolicy("bounded_delayed",delayed_until="15:35")
    def test_default_policy_is_scheduled_only(self):
        self.assertEqual(run.RecoveryPolicy().mode,"scheduled_only")
    def test_policy_change_on_resume_is_rejected(self):
        h=self.harness2(); h.session.guard.state=copy.deepcopy(h.session.state)
        with self.assertRaises(run.RehearsalError):
            run.DemoSession(h.broker,h.session.log,h.session.guard,h.plan,support.SYMBOL,
                now=lambda:h.moment[0],resume=True,recovery_policy=run.RecoveryPolicy(
                    "bounded_delayed",delayed_until="15:35",approval_reference="OFFLINE"))
    def test_interruption_records_attention_without_liquidating(self):
        h=self.harness2(count=3);sleep=h.session.sleep
        def interrupt(seconds):
            if h.session.state.get("api_health")=="DEGRADED": raise KeyboardInterrupt()
            sleep(seconds)
        h.session.sleep=interrupt;self.blocked(h)

    def test_healthy_operator_interrupt_preserves_existing_verified_cleanup(self):
        h=self.harness2();sleep=h.session.sleep;interrupted=[False]
        def interrupt(seconds):
            sleep(seconds)
            if h.moment[0]>=at("151000") and not interrupted[0]:
                interrupted[0]=True
                raise KeyboardInterrupt()
        h.session.sleep=interrupt
        self.assertFalse(h.execute())  # interrupted strategy is not a successful scheduled run
        self.assertEqual(len(h.sent),2)
        self.assertEqual(h.sent[-1][0],at("151000"))
        self.assertTrue(h.session.state["flat_verified"])
        self.assertEqual(h.session.state["emergency_reason"],"explicit_operator_stop_healthy")

    def test_existing_close_180_second_budget_is_not_reset(self):
        h=self.blocked(self.harness2(start="153000",until="153400",delayed=True))
        self.assertEqual(h.session.state["close_operation_until"],at("153300").isoformat())
        self.assertLess(h.moment[0],at("153310"))

    def test_monitor_retries_have_nonzero_bounded_cadence(self):
        h=self.scheduled(self.harness2(until="151500"))
        attempts=[t for t,e,_ in h.events if e=="recovery_attempt"]
        self.assertGreater(len(attempts),1)
        self.assertTrue(all((b-a).total_seconds()>=30 for a,b in zip(attempts,attempts[1:])))
        self.assertLess(len(h.failed_reads),30)

    def test_health_does_not_replace_holding_or_schedule(self):
        h=self.harness2(count=3); observed=[];emit=h.session.log.emit.side_effect
        def record(event,**values):
            emit(event,**values)
            if event=="degraded_entered":
                observed.append(copy.deepcopy(h.session.state))
        h.session.log.emit.side_effect=record;self.scheduled(h)
        self.assertEqual(observed[0]["strategy_status"],"HOLDING")
        self.assertEqual(observed[0]["api_health"],"DEGRADED")
        self.assertEqual(observed[0]["scheduled_close"],at("153000").isoformat())

    def test_saved_state_roundtrip_and_corruption_before_broker_access(self):
        h=self.harness2();directory=self.directory/"runtime_roundtrip"
        with run.RuntimeGuard(directory) as guard: guard.save(h.session.state)
        with run.RuntimeGuard(directory) as guard:
            self.assertEqual(guard.state["execution_id"],"offline-phase2")
        path=directory/"active.json";data=json.loads(path.read_text(encoding="utf-8"))
        data["quantity"]=9;path.write_text(json.dumps(data),encoding="utf-8")
        with self.assertRaises(ValueError):
            with run.RuntimeGuard(directory): pass
        h.broker.connect.assert_not_called()

    def test_unresolved_exit_intent_on_resume_never_sends(self):
        h=self.scheduled(self.harness2())
        h.session.state["legs"][-1].pop("observation",None)
        h.session.state["legs"][-1]["id"]=None
        h.ledger.pop()
        h.session.store(phase="exit_pending",flat_verified=False)
        with contextlib.redirect_stdout(io.StringIO()): h.session.run(resume=True)
        self.assertEqual(len(h.sent),2)
        self.assertTrue(h.session.state["operator_attention"])

    def test_final_pretransport_state_change_remains_not_sent(self):
        h=self.harness2()
        def save(state):
            if state["phase"]=="exit_pending": h.broker.positions.side_effect=lambda:[]
        h.session.guard.save.side_effect=save;self.blocked(h)
        self.assertTrue(h.session.state["legs"][-1]["not_sent"])

    def test_default_session_constructor_activates_recovery(self):
        h=self.harness2();guard=Mock(state=None)
        session=run.DemoSession(h.broker,h.session.log,guard,h.plan,support.SYMBOL,
                               now=lambda:h.moment[0],monotonic=lambda:h.moment[0].timestamp())
        self.assertEqual(session.state["recovery_policy"]["mode"],"scheduled_only")

    def test_missing_auth_and_expired_token_not_network_recovery(self):
        for response,reason in [((401,{}),"authentication"),
                ((200,{"access_token":"OFFLINE_TOKEN","token_type":"Bearer","expires_in":"1"}),
                 "token_expired_or_insufficient_lifetime")]:
            with self.subTest(reason=reason):
                broker=recovery.Broker(Mock(secrets=()),settings={"NH_APP_KEY":"OFFLINE_ID","NH_APP_SECRET":"OFFLINE_PLACEHOLDER"},
                    now=lambda:at("151000"),transport=Mock(return_value=response))
                with patch.object(run,"settings_problem",return_value=None),self.assertRaises(run.ReadAPIError) as error:
                    broker.ensure_token(30)
                self.assertEqual(error.exception.reason,reason)
                self.assertEqual(broker.transport.call_count,1)

    def test_cli_delayed_policy_without_approval_is_rejected_offline(self):
        with contextlib.redirect_stdout(io.StringIO()),contextlib.redirect_stderr(io.StringIO()),self.assertRaises(SystemExit):
            run.main(["--date","20261028","--recovery-policy","bounded_delayed","--delayed-close-until","15:35"])

    def test_cli_preview_default_policy_has_no_transport(self):
        output=io.StringIO()
        with contextlib.redirect_stdout(output),patch.object(run,"demo_post",side_effect=AssertionError("network forbidden")):
            self.assertEqual(run.main(["--date","20261028"]),0)
            self.assertIn("scheduled_cached_once",output.getvalue())

    def test_initial_entry_partial_then_read_failure_never_guesses_exit(self):
        h=self.harness2();send=h.broker.send_order.side_effect;transport=h.wire.transport.side_effect
        def partial(*args):
            ack=send(*args)
            h.ledger[0].update(filled=4,remaining=6)
            return ack
        def failed(*args):
            if h.ledger: raise TimeoutError("offline partial entry observation")
            return transport(*args)
        h.broker.send_order.side_effect=partial;h.wire.transport.side_effect=failed
        self.blocked(h)

    def test_policy_settings_reject_unsafe_intervals_and_time(self):
        for settings in ({"interval_seconds":0},{"max_interval_seconds":1000},
                         {"mode":"bounded_delayed","delayed_until":"15:36","approval_reference":"OFFLINE"}):
            with self.subTest(settings=settings),self.assertRaises(ValueError): run.RecoveryPolicy(**settings)

    def test_residual_external_fill_after_final_read_is_not_atomic(self):
        h=self.harness2();emit=h.session.log.emit.side_effect;injected=[False]
        def race(event,**values):
            emit(event,**values)
            if event=="reconciliation" and h.session.state["phase"]=="exit_pending" and not injected[0]:
                injected[0]=True
                other=copy.deepcopy(h.ledger[0]);other.update(id="99",side="BUY")
                h.ledger.append(other)
        h.session.log.emit.side_effect=race
        self.assertFalse(h.execute())
        self.assertEqual(len(h.sent),2)
        self.assertEqual(sum(o["filled"]*(1 if o["side"]=="BUY" else -1) for o in h.ledger),10)
        self.assertFalse(h.session.state["flat_verified"])


def export_scenarios(target):
    """Run offline scenarios; preserve prior artefacts by exclusive-create output."""
    import hashlib
    scenarios=[
        ("one_timeout",{"count":1}), ("three_timeouts",{"count":3}),
        ("three_position_timeouts",{"count":3,"api":"open-interest"}),
        ("recover_1512",{"until":"151200"}), ("recover_1515",{"until":"151500"}),
        ("recover_1529",{"until":"152900"}), ("recover_152959",{"until":"152959"}),
        ("scheduled_only_outage_at_1530",{"until":"153100"}),
        ("approved_delayed_recover_1531",{"until":"153100","delayed":True}),
        ("approved_delayed_outage_past_1535",{"until":"153600","delayed":True}),
        ("close_budget_not_reset",{"start":"153000","until":"153400","delayed":True}),
        ("auth_failure",{"fault":"auth","count":1}),
        ("rate_limit",{"fault":"rate","count":1}),
        ("lost_ack",None), ("lost_ack_then_outage",None), ("partial_then_outage",None)]
    rows=[]
    for name,kwargs in scenarios:
        case=Phase2RecoveryTests();case.setUp()
        try:
            h=(case.harness2(**kwargs) if kwargs is not None else case.lost_ack(
                outage=name!="lost_ack",partial=name=="partial_then_outage"))
            ok=h.execute();s=h.session.state
            rows.append({"scenario":name,"success":ok,"returned_at":h.moment[0].isoformat(),
                "orders":[{"at":t.isoformat(),"side":side,"quantity":q} for t,side,q in h.sent],
                "mock_cancel_calls":h.broker.cancel_order.call_count,
                "phase":s["phase"],"strategy_status":s["strategy_status"],"api_health":s["api_health"],
                "policy":s["recovery_policy"],"scheduled_close":s["scheduled_close"],
                "flat_verified":s["flat_verified"],"operator_attention":s["operator_attention"],
                "manual_reason":s.get("manual_reason"),"close_status":s["close_status"],
                "close_operation_until":s.get("close_operation_until"),
                "last_verified_position":s.get("last_verified_position"),
                "position_verified_at":s.get("position_verified_at"),
                "api_observations":s["api_observations"],
                "events":[{"at":t.isoformat(),"event":e} for t,e,_ in h.events if e in {
                    "degraded_entered","recovery_attempt","recovery_succeeded","recovery_failed",
                    "scheduled_close_due","close_blocked","close_submitted","close_verified",
                    "manual_attention_required","early_exit"}],
                "mock_exchange_net_quantity":sum(o["filled"]*(1 if o["side"]=="BUY" else -1) for o in h.ledger)})
        finally:
            case.tearDown();case.doCleanups()
    path=Path(target);path.parent.mkdir(parents=True,exist_ok=True)
    result={"evidence_type":"OFFLINE_MOCK_NOT_ACTUAL_INCIDENT","verified_on":"2026-10-29",
            "clock":"Synthetic 2026-10-28 KST; immediate responses except injected backoff/delay",
            "run_py_sha256":hashlib.sha256(support.WEEK.joinpath("run.py").read_bytes()).hexdigest(),
            "external_notification_sent":False,"scenarios":rows}
    with path.open("x",encoding="utf-8") as stream: json.dump(result,stream,ensure_ascii=False,indent=2)
    print("Exported",len(rows),"offline scenarios")


if __name__=="__main__":
    import argparse
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--export",required=True)
    export_scenarios(parser.parse_args().export)
