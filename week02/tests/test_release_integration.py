"""Release checks through execute_demo, real DemoSession and real DemoBroker.
Only authentication, frozen signal and HTTP transport are replaced. Networking is blocked.
"""
import contextlib
import io
from types import SimpleNamespace
from unittest.mock import Mock, patch

import test_average_prices as support
import test_early_exit_diagnostics as incident
import test_phase2_recovery as phase2

run = support.run


class ReleaseIntegrationTests(incident.IncidentCase):
    def integrated(self, *, fault_count=0, until=None, lost_ack=False):
        h = phase2.Phase2RecoveryTests.harness2(self, count=fault_count, until=until)
        read_transport = h.wire.transport.side_effect
        log, guard = h.session.log, h.session.guard
        sleep, wait = h.session.sleep, h.session.wait
        calls = []
        parser = self.broker([])

        def transport(path, payload, authorization=None):
            name = next(k for k,v in run.PATHS.items() if v == path)
            calls.append((h.moment[0], name))
            if name == "cancel":
                raise AssertionError("Unexpected cancellation in release scenarios")
            if name != "order":
                return read_transport(path, payload, authorization)
            side = {"1":"BUY", "2":"SELL"}[payload["trd_div"]]
            quantity = int(payload["ord_qty"])
            h.sent.append((h.moment[0],side,quantity))
            row = support.order_row(0,side=payload["trd_div"],quantity=quantity,filled=quantity,
                                    order_id=str(len(h.ledger)+1))
            row.update(occurs1_trd_dt="20261028",occurs1_exch_rcv_tm=h.moment[0].strftime("%H%M%S"))
            parser._rows.return_value=[row]
            h.ledger.append(parser.orders()[0])
            if side=="BUY" and lost_ack:
                raise TimeoutError("offline response loss AFTER acceptance")
            return 200,{"ord_no":row["occurs1_ord_no"]}

        broker = run.DemoBroker(log, settings={"NH_APP_KEY":"OFFLINE_TEST_IDENTIFIER"},
            now=lambda:h.moment[0],sleep=sleep,transport=transport,max_order_quantity=10)
        broker.connect=Mock(return_value=broker)
        broker.ensure_token=Mock()
        broker.orderable=Mock(return_value=10)
        original_session=run.DemoSession

        def factory(*args,**kwargs):
            kwargs.update(now=lambda:h.moment[0],sleep=sleep,wait=wait,monotonic=lambda:h.moment[0].timestamp())
            h.session=original_session(*args,**kwargs)
            return h.session

        args=SimpleNamespace(resume=False,quantity=10,strategy_run=True,symbol=support.SYMBOL,date="20261028")
        with patch.object(run,"RuntimeGuard",return_value=guard), \
             patch.object(run,"DemoBroker",return_value=broker), \
             patch.object(run,"DemoSession",side_effect=factory), \
             patch.object(run,"prepare_signal",return_value={"direction":"SELL"}), \
             patch.object(run,"save_market_history"),contextlib.redirect_stdout(io.StringIO()):
            success=run.execute_demo(args,log,h.plan)
        self.assertIsInstance(h.session,original_session)
        self.assertEqual(h.session.state["recovery_policy"]["mode"],"scheduled_only")
        self.assertEqual(broker.orders_sent,len(h.sent))
        self.assertFalse(any(name=="cancel" for _,name in calls))
        return success,h,broker,calls

    def assert_scheduled(self,**kwargs):
        ok,h,broker,calls=self.integrated(**kwargs)
        self.assertTrue(ok,h.session.state.get("manual_reason"))
        self.assertEqual([(t.strftime("%H:%M:%S"),side,q) for t,side,q in h.sent],
                         [("15:00:00","SELL",10),("15:30:00","BUY",10)])
        self.assertTrue(h.session.state["flat_verified"])
        self.assertGreater(sum(name=="order-history" for _,name in calls),4)
        self.assertFalse(any(e=="early_exit" for _,e,_ in h.events))

    def test_production_constructor_and_broker_normal_schedule(self): self.assert_scheduled()
    def test_real_read_retry_exhaustion_does_not_abort_close(self): self.assert_scheduled(fault_count=3)
    def test_real_adapter_recovers_1515_then_closes_1530(self): self.assert_scheduled(until="151500")
    def test_real_adapter_recovers_1529_then_closes_1530(self): self.assert_scheduled(until="152900")
    def test_real_adapter_outage_at_1530_requires_handoff(self):
        ok,h,_,_=self.integrated(until="153100")
        self.assertFalse(ok);self.assertEqual(len(h.sent),1)
        self.assertEqual(h.session.state["close_status"],"DUE_BLOCKED")
        self.assertTrue(h.session.state["operator_attention"])
    def test_real_mutation_response_loss_is_not_retransmitted(self): self.assert_scheduled(lost_ack=True)
    def test_unused_positive_average_is_only_audit_data(self):
        row=support.order_row("999.99")
        row.update(occurs1_per_exec_qty="999999",occurs1_ptt_exec_cnt="999999")
        order=self.broker([row]).orders()[0]
        self.assertEqual(order["raw_avg_exec_price"],"999.99")
        self.assertEqual(order["reported_avg_price"],"999.99")
        self.assertEqual(order["avg_exec_price_status"],"positive")
        self.assertEqual(order["execution_price"],"107.85")
        self.assertEqual(order["fill_price"],"107.85")
        self.assertEqual(order["filled"],10)
        self.assertEqual(order["average_field_usage"],"unused_provider_confirmed")
        self.assertIsNone(order["avg_price"])
        self.assertIsNone(run.verified_order_average(order))
    def test_unused_average_cannot_supply_missing_execution_quote(self):
        row=support.order_row("107.85");row.pop("occurs1_exec_pric")
        order=self.broker([row]).orders()[0]
        self.assertIsNone(order["fill_price"])
        self.assertEqual(order["price_source"],"unavailable")
        self.assertIsNone(run.verified_order_average(order))


def export_review(path):
    import hashlib
    import json
    from collections import Counter
    from pathlib import Path
    scenarios=[]
    for name,kwargs in [
        ("normal",{}),("three_failures",{"fault_count":3}),
        ("recover_1515",{"until":"151500"}),("recover_1529",{"until":"152900"}),
        ("blocked_at_1530",{"until":"153100"}),("lost_ack",{"lost_ack":True})]:
        case=ReleaseIntegrationTests();case.setUp()
        try:
            ok,h,broker,calls=case.integrated(**kwargs)
            case.assertEqual(ok,name!="blocked_at_1530")
            case.assertEqual(broker.orders_sent,1 if name=="blocked_at_1530" else 2)
            if ok: case.assertEqual(h.sent[-1][0].strftime("%H:%M:%S"),"15:30:00")
            scenarios.append({"name":name,"success":ok,"phase":h.session.state["phase"],
                "api_health":h.session.state["api_health"],"close_status":h.session.state["close_status"],
                "policy":h.session.state["recovery_policy"],"operator_attention":h.session.state["operator_attention"],
                "manual_reason":h.session.state.get("manual_reason"),"flat_verified":h.session.state["flat_verified"],
                "transmissions":[{"at":t.isoformat(),"side":side,"quantity":q} for t,side,q in h.sent],
                "mock_requests_per_api":dict(Counter(name for _,name in calls)),
                "events":[{"at":t.isoformat(),"event":e} for t,e,_ in h.events if e in {
                    "degraded_entered","recovery_succeeded","scheduled_close_due","close_verified","manual_attention_required"}]})
        finally:
            case.tearDown();case.doCleanups()
    result={"evidence_type":"OFFLINE_MOCK_REAL_SESSION_AND_BROKER",
            "source_sha256":hashlib.sha256((support.WEEK/"run.py").read_bytes().replace(b"\r\n",b"\n")).hexdigest(),
            "source_hash_format":"UTF-8 LF (Git blob); CRLF checkout normalized",
            "authentication_and_frozen_signal_mocked":True,"network_blocked":True,
            "real_api_calls":0,"clock":"Synthetic 2026-10-28 KST, immediate transport plus configured backoff",
            "scenarios":scenarios}
    target=Path(path);target.parent.mkdir(parents=True,exist_ok=True)
    with target.open("x",encoding="utf-8") as stream: json.dump(result,stream,indent=2)
    print("Exported",len(scenarios),"validated offline integration scenarios")


if __name__=="__main__":
    import argparse
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--export",required=True)
    export_review(parser.parse_args().export)
