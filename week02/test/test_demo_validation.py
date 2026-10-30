"""모의 주문 어댑터 오프라인 검증. 네트워크·실제 인증정보 접근 없음.

응답 형식 근거: 제공된 nh-futures-open-api 공개 저장소의 2026-09-09
국내 모의 왕복 fixture. 테스트값은 계좌·이름·IP가 없는 최소값으로 재구성했다.
실제 NH 서버 접수·체결 성공을 검증하는 테스트는 아니다.
"""
from __future__ import annotations

import copy
import contextlib
from types import SimpleNamespace
import json
import unittest
import tempfile
from pathlib import Path
from datetime import datetime, timedelta
from decimal import Decimal
from unittest.mock import patch

import demo_broker as broker
import test_api as api
import test_schedule as schedule

NOW = datetime(2026, 10, 27, 9, 0, tzinfo=api.KST)
SETTINGS = {"NH_ENV": "DEMO", "NH_APP_KEY": "OFFLINE_FAKE_KEY", "NH_APP_SECRET": "OFFLINE_FAKE_SECRET"}
TOKEN = {"access_token": "OFFLINE_FAKE_TOKEN", "token_type": "Bearer", "expires_in": "3600"}


def position_row(**changes):
    row = {"occurs1_sym": "A656C000", "occurs1_trd_div": "1",
           "occurs1_opint_qty": "000000000001.000000000",
           "occurs1_cls_psb_qty": "000000000001.000000000",
           "occurs1_avg_pric": "000000000103.150000000"}
    row.update(changes)
    return row


def order_row(**changes):
    row = {"occurs1_ord_no": "0000000123", "occurs1_org_ord_no": "0000000123",
           "occurs1_sym": "A656C000", "occurs1_trd_div": "1",
           "occurs1_ord_qty": "00000000000001.000000000",
           "occurs1_exec_qty": "00000000000001.000000000",
           "occurs1_rem_ord_qty": "00000000000000.000000000",
           "occurs1_cxl_qty": "00000000000000.000000000",
           "occurs1_ord_sts": "6", "occurs1_ord_div_cd": "1",
           "occurs1_trd_dt": "20261027", "occurs1_avg_exec_pric": "0.000000000",
           "occurs1_exec_pric": "103.150000000",
           "occurs1_exch_rcv_tm": "100000111", "occurs1_exch_exec_tm": "100000222",
           "occurs1_exch_exec_no": "00000000557"}
    row.update(changes)
    return row


def page(rows, next_key=""):
    return {"nrec": str(len(rows)), "Occurs1": rows, "nxt_key": next_key}


class Log:
    def __init__(self):
        self.secrets = ()
        self.events = []

    def emit(self, event, **values):
        self.events.append(api.redact({"event": event, **values}, self.secrets))


class Transport:
    def __init__(self, responses=None):
        self.responses = responses or {}
        self.calls = []

    def __call__(self, path, payload, authorization=None):
        name = path.rsplit("/", 1)[-1]
        self.calls.append((name, copy.deepcopy(payload), authorization))
        options = self.responses.get(name)
        if isinstance(options, list):
            result = options.pop(0)
        elif options is not None:
            result = options
        elif name == "token":
            result = TOKEN
        elif name in ("open-interest", "order-history"):
            result = {"nrec": "0000", "nxt_key": ""}
        else:
            raise AssertionError("준비하지 않은 요청: " + name)
        if isinstance(result, BaseException):
            raise result
        return (200, copy.deepcopy(result)) if not isinstance(result, tuple) else result


class BrokerChecks(unittest.TestCase):
    def make(self, responses=None, settings=None):
        log, transport = Log(), Transport(responses)
        client = broker.DemoBroker(log, transport=transport, now=lambda: NOW,
                                   sleep=lambda _: None, settings=SETTINGS if settings is None else settings)
        client.connect()
        return client, transport, log

    def test_wrong_environment_rejected_before_network(self):
        for value in ("REAL", "", "unknown"):
            with self.subTest(environment=value):
                transport = Transport()
                client = broker.DemoBroker(Log(), transport=transport, now=lambda: NOW,
                                           sleep=lambda _: None, settings={**SETTINGS, "NH_ENV": value})
                with self.assertRaises(broker.BrokerError):
                    client.connect()
                self.assertEqual(transport.calls, [])

    def test_missing_key_rejected_before_network(self):
        transport = Transport()
        client = broker.DemoBroker(Log(), transport=transport, now=lambda: NOW,
                                   settings={"NH_ENV": "DEMO"})
        with self.assertRaises(broker.BrokerError):
            client.connect()
        self.assertEqual(transport.calls, [])

    def test_empty_omitted_occurs_is_valid(self):
        client, _, _ = self.make()
        self.assertEqual(client.positions(), [])
        self.assertEqual(client.orders(), [])

    def test_explicit_empty_list_is_valid(self):
        client, _, _ = self.make({"open-interest": page([]), "order-history": page([])})
        self.assertEqual(client.positions(), [])
        self.assertEqual(client.orders(), [])

    def test_malformed_pages_are_not_empty_positions(self):
        for body in ({"nrec":"1","nxt_key":""}, {"nrec":"0","nxt_key":"","Occurs1":None},
                     {"nrec":"0","nxt_key":"","Occurs1":{}}, {"nrec":"1","nxt_key":"","Occurs1":[]},
                     {"nrec":"0.5","nxt_key":""}, {"nrec":True,"nxt_key":""}):
            with self.subTest(body=body):
                client, _, _ = self.make({"open-interest":body})
                with self.assertRaises(broker.BrokerError):
                    client.positions()

    def test_position_decimal_quantity_and_privacy(self):
        client, _, log = self.make({"open-interest":page([position_row(occurs1_ac_no="PRIVATE_ACCOUNT_SENTINEL", occurs1_user_ip_addr="PRIVATE_IP_SENTINEL")])})
        row = client.positions()[0]
        self.assertEqual((row["symbol"], row["side"], row["quantity"], row["closable"]), ("A656C000","BUY",1,1))
        output = json.dumps([row, log.events], default=str)
        self.assertNotIn("PRIVATE_ACCOUNT_SENTINEL", output)
        self.assertNotIn("PRIVATE_IP_SENTINEL", output)

    def test_fractional_negative_nonfinite_position_quantities_rejected(self):
        for value in ("1.5", "-1", "NaN", "sNaN", "Infinity", "", True):
            with self.subTest(value=value):
                client, _, _ = self.make({"open-interest":page([position_row(occurs1_opint_qty=value)])})
                with self.assertRaises(broker.BrokerError):
                    client.positions()

    def test_unknown_position_side_is_not_short_by_default(self):
        client, _, _ = self.make({"open-interest":page([position_row(occurs1_trd_div="9")])})
        with self.assertRaises(broker.BrokerError):
            client.positions()

    def test_all_position_pages_read(self):
        client, transport, _ = self.make({"open-interest":[page([position_row()],"PAGE2"),page([position_row(occurs1_sym="A6573000")])]})
        self.assertEqual(len(client.positions()),2)
        calls=[call for call in transport.calls if call[0]=="open-interest"]
        self.assertEqual([c[1]["nxt_key"] for c in calls],["","PAGE2"])

    def test_pagination_loop_rejected(self):
        client, _, _ = self.make({"open-interest":[page([],"LOOP"),page([],"LOOP")]})
        with self.assertRaises(broker.BrokerError):
            client.positions()

    def test_filled_order_uses_execution_price_when_average_zero(self):
        client, _, _ = self.make({"order-history":page([order_row()])})
        row=client.orders()[0]
        self.assertEqual((row["id"],row["side"],row["quantity"],row["filled"],row["remaining"]), ("0000000123","BUY",1,1,0))
        self.assertEqual(Decimal(str(row["avg_price"])),Decimal("103.15"))
        self.assertIn("10:00:00.222",row["exchange_filled_time"])
        self.assertIn("10:00:00.111",row["exchange_received_time"])

    def test_order_date_and_status_are_preserved(self):
        client, _, _=self.make({"order-history":page([order_row(occurs1_trd_div="2")])})
        row=client.orders()[0]
        self.assertEqual((row["status"],row["kind"],row["date"],row["side"]),("6","1","20261027","SELL"))

    def test_order_missing_or_invalid_quantity_is_not_zero(self):
        for field in ("occurs1_exec_qty","occurs1_rem_ord_qty","occurs1_ord_qty"):
            row=order_row();row.pop(field)
            client, _, _=self.make({"order-history":page([row])})
            with self.subTest(field=field),self.assertRaises(broker.BrokerError):client.orders()

    def test_inconsistent_new_order_quantities_are_rejected(self):
        for changes in ({"occurs1_rem_ord_qty":"1"},
                        {"occurs1_exec_qty":"0","occurs1_rem_ord_qty":"0"},
                        {"occurs1_cxl_qty":"1"}):
            client,_,_=self.make({"order-history":page([order_row(**changes)])})
            with self.subTest(changes=changes),self.assertRaises(broker.SchemaError):client.orders()

    def test_confirmed_status_does_not_imply_cancelled(self):
        pending=order_row(occurs1_ord_sts="3",occurs1_exec_qty="0",occurs1_rem_ord_qty="1",occurs1_exec_pric="0")
        cancelled=order_row(occurs1_ord_sts="3",occurs1_exec_qty="0",occurs1_rem_ord_qty="0",occurs1_cxl_qty="1",occurs1_exec_pric="0")
        client,_,_=self.make({"order-history":[page([pending]),page([cancelled])]})
        one,two=client.orders()[0],client.orders()[0]
        self.assertEqual(one["status"],two["status"])
        self.assertEqual((one["remaining"],one["cancelled"]),(1,0))
        self.assertEqual((two["remaining"],two["cancelled"]),(0,1))

    def test_market_order_payload_is_one_contract_fas(self):
        client, transport, _=self.make({"order":{"ord_no":"0000000123","msg_cd":"","msg_cntn":""}})
        answer=client.send_order("A656C000","BUY")
        self.assertEqual(answer["id"],"0000000123")
        payload=next(c[1] for c in transport.calls if c[0]=="order")
        self.assertEqual(payload,{"sym":"A656C000","trd_div":"1","ord_tp_cd":"2","ord_qty":"1","ord_pric":"0","exec_cnd_cd":"1"})

    def test_market_sell_uses_side_two(self):
        client, transport, _=self.make({"order":{"ord_no":"0000000124","msg_cd":"0","msg_cntn":""}})
        client.send_order("A656C000","SELL")
        self.assertEqual(next(c[1]["trd_div"] for c in transport.calls if c[0]=="order"),"2")

    def test_rejected_order_is_not_accepted(self):
        client, transport, _=self.make({"order":{"ord_no":"","msg_cd":"5039","msg_cntn":"test rejection"}})
        with self.assertRaises(broker.OrderRejected):client.send_order("A656C000","BUY")
        self.assertEqual(sum(c[0]=="order" for c in transport.calls),1)

    def test_ack_without_order_id_is_unknown(self):
        client, transport, _=self.make({"order":{"msg_cd":"","msg_cntn":""}})
        with self.assertRaises(broker.UnknownOrderOutcome):client.send_order("A656C000","BUY")
        self.assertEqual(sum(c[0]=="order" for c in transport.calls),1)

    def test_send_timeout_never_retries(self):
        client, transport, _=self.make({"order":TimeoutError("do not log sensitive response")})
        with self.assertRaises(broker.UnknownOrderOutcome):client.send_order("A656C000","BUY")
        self.assertEqual(sum(c[0]=="order" for c in transport.calls),1)

    def test_more_than_one_contract_blocked(self):
        client, transport, _=self.make()
        with self.assertRaises(broker.BrokerError):client.send_order("A656C000","BUY",quantity=2)
        self.assertFalse(any(c[0]=="order" for c in transport.calls))

    def test_cancel_is_separate_request_with_original_order(self):
        client, transport, _=self.make({"order-history":page([order_row(occurs1_ord_sts="1",occurs1_exec_qty="0",occurs1_rem_ord_qty="1",occurs1_exec_pric="0")]),"cancel":{"ord_no":"0000000124","msg_cd":"","msg_cntn":""}})
        order=client.orders()[0];answer=client.cancel_order(order)
        self.assertEqual(answer["original_id"],"0000000123")
        payload=next(c[1] for c in transport.calls if c[0]=="cancel")
        self.assertEqual(payload,{"sym":"A656C000","trd_div":"1","ord_qty":"1","org_ord_no":"0000000123"})

    def test_orderable_quantity_decimal(self):
        client, _, _=self.make({"orderable-quantity":{"ord_psb_qty":"2.000000000","cls_psb_qty":"0.000000000","tot_psb_qty":"2.000000000","ord_psb_amt":"123456"}})
        self.assertEqual(client.orderable("A656C000","BUY","103.15"),2)

    def test_route_allowlist_blocks_unknown_before_transport(self):
        client, transport, _=self.make()
        before=len(transport.calls)
        with self.assertRaises(broker.BrokerError):client.request("unknown",{})
        self.assertEqual(len(transport.calls),before)

    def test_request_logs_do_not_include_credentials(self):
        client, _, log=self.make()
        client.positions()
        output=json.dumps(log.events,default=str)
        self.assertTrue(all(value not in output for value in (*SETTINGS.values(),TOKEN["access_token"]) if value!="DEMO"))


class TransportChecks(unittest.TestCase):
    class Response:
        code = 200
        def __init__(self, body=b'{"nrec":"0","nxt_key":""}'):
            self.body = body
        def __enter__(self): return self
        def __exit__(self, *args): return False
        def read(self, size): return self.body[:size]

    def test_network_path_and_auth_guard(self):
        with patch.object(broker.request,"build_opener",side_effect=AssertionError("네트워크 금지")):
            with self.assertRaises(broker.BrokerError):broker.demo_post("https://example.invalid/order",{})
            with self.assertRaises(broker.BrokerError):broker.demo_post(broker.PATHS["order"],{})

    def test_fixed_demo_host_no_redirect_and_timeout(self):
        captured={}
        def opened(req,timeout):
            captured.update(url=req.full_url,timeout=timeout,authorization=req.get_header("Authorization"))
            return self.Response()
        opener=type("Opener",(),{"open":staticmethod(opened)})()
        with patch.object(broker.request,"build_opener",return_value=opener) as build:
            status,body=broker.demo_post(broker.PATHS["open-interest"],{"nxt_key":""},"Bearer OFFLINE_FAKE_TOKEN")
        self.assertEqual(status,200)
        self.assertEqual(captured["url"],"https://apidemo.futures.co.kr/trade/v1/domestic/open-interest")
        self.assertEqual(captured["timeout"],5)
        self.assertIsInstance(build.call_args.args[0],api.NoRedirect)
        self.assertIsNone(build.call_args.args[0].redirect_request(None,None,302,"redirect",{},"https://example.invalid"))

    def test_response_size_cap(self):
        response=self.Response(b"x"*2_000_001)
        opener=type("Opener",(),{"open":staticmethod(lambda *args,**kwargs:response)})()
        with patch.object(broker.request,"build_opener",return_value=opener):
            with self.assertRaises(broker.SchemaError):broker.demo_post(broker.PATHS["price"],{},"Bearer FAKE")

    def test_http_timeout_does_not_retry(self):
        sent=[]
        def opened(*args,**kwargs):
            sent.append(1);raise TimeoutError("offline timeout")
        opener=type("Opener",(),{"open":staticmethod(opened)})()
        with patch.object(broker.request,"build_opener",return_value=opener):
            with self.assertRaises(TimeoutError):broker.demo_post(broker.PATHS["order"],{},"Bearer FAKE")
        self.assertEqual(len(sent),1)

    def test_http_uncertainty_is_not_rejection(self):
        for response in ((500,{"msg_cd":"5039"}),(302,{"msg_cd":""}),(200,[])):
            log,transport=Log(),Transport({"order":response})
            client=broker.DemoBroker(log,settings=SETTINGS,transport=transport,now=lambda:NOW,sleep=lambda _:None).connect()
            with self.subTest(response=response),self.assertRaises(broker.UnknownOrderOutcome):
                client.send_order("A656C000","BUY")
            self.assertEqual(sum(c[0]=="order" for c in transport.calls),1)

    def test_cancel_timeout_does_not_retry(self):
        transport=Transport({"cancel":TimeoutError("offline timeout")})
        client=broker.DemoBroker(Log(),settings=SETTINGS,transport=transport,now=lambda:NOW,sleep=lambda _:None).connect()
        with self.assertRaises(broker.UnknownOrderOutcome):
            client.cancel_order({"id":"123","symbol":"A656C000","side":"BUY","remaining":1})
        self.assertEqual(sum(c[0]=="cancel" for c in transport.calls),1)

    def test_token_refresh_retains_redaction_and_checks_expiry(self):
        clock=[NOW]
        token2={**TOKEN,"access_token":"OFFLINE_SECOND_TOKEN"}
        transport=Transport({"token":[TOKEN,token2]});log=Log()
        client=broker.DemoBroker(log,settings=SETTINGS,transport=transport,now=lambda:clock[0],sleep=lambda _:None).connect()
        clock[0]+=timedelta(seconds=3590)
        client.ensure_token(30)
        self.assertIn(TOKEN["access_token"],log.secrets)
        self.assertIn(token2["access_token"],log.secrets)
        self.assertEqual(sum(c[0]=="token" for c in transport.calls),2)
        self.assertNotIn(token2["access_token"],json.dumps(log.events))

    def test_no_token_expiry_rejected(self):
        transport=Transport({"token":{"access_token":"OFFLINE_FAKE_TOKEN","token_type":"Bearer"}})
        client=broker.DemoBroker(Log(),settings=SETTINGS,transport=transport,now=lambda:NOW,sleep=lambda _:None)
        with self.assertRaises(broker.SchemaError):client.connect()

    def test_zero_or_malformed_order_number_is_unknown(self):
        for number in ("0000000000","abc",None,True):
            transport=Transport({"order":{"ord_no":number,"msg_cd":"","msg_cntn":""}})
            client=broker.DemoBroker(Log(),settings=SETTINGS,transport=transport,now=lambda:NOW,sleep=lambda _:None).connect()
            with self.subTest(number=number),self.assertRaises(broker.UnknownOrderOutcome):client.send_order("A656C000","BUY")

    def test_fok_and_extra_mutation_fields_rejected_locally(self):
        transport=Transport();client=broker.DemoBroker(Log(),settings=SETTINGS,transport=transport,now=lambda:NOW,sleep=lambda _:None).connect()
        base={"sym":"A656C000","trd_div":"1","ord_qty":"1","ord_tp_cd":"2","ord_pric":"0","exec_cnd_cd":"1"}
        for payload in ({**base,"exec_cnd_cd":"2"},{**base,"ord_qty":"2"},{**base,"unexpected":"x"}):
            with self.subTest(payload=payload),self.assertRaises(broker.BrokerError):client.request("order",payload)
        self.assertFalse(any(c[0]=="order" for c in transport.calls))


class FakeClock:
    def __init__(self):
        self.at=NOW+timedelta(minutes=49)
        self.elapsed=0.0
    def now(self): return self.at
    def sleep(self,seconds):
        self.at+=timedelta(seconds=seconds);self.elapsed+=seconds
    def wait(self,target):
        if target>self.at:self.sleep((target-self.at).total_seconds())
        return self.at
    def monotonic(self): return self.elapsed


class MemoryGuard:
    def __init__(self,state=None):self.state=copy.deepcopy(state);self.saves=[]
    def save(self,state):self.state=copy.deepcopy(state);self.saves.append(copy.deepcopy(state))


class ControllerLog(Log):
    def __init__(self,directory):
        super().__init__();self.directory=Path(directory);self.saved={}
    def save(self,name,value):self.saved[name]=copy.deepcopy(value)


class FakeBroker:
    def __init__(self,clock,modes=None,cancel_fill=False):
        self.clock=clock;self.modes=list(modes or ["fill","fill"])
        self.cancel_fill=cancel_fill;self.rows=[];self.sent=[];self.cancelled=[]
        self.last_request={};self.orders_sent=0;self.external_positions=[];self.settings=SETTINGS
    def connect(self):return self
    def ensure_token(self,*args): pass
    def orders(self):return copy.deepcopy(self.rows)
    def positions(self):
        net=sum(r["filled"]*(1 if r["side"]=="BUY" else -1) for r in self.rows)
        return copy.deepcopy(self.external_positions)+([] if not net else [{"symbol":"A656C000","side":"BUY" if net>0 else "SELL","quantity":abs(net),"closable":abs(net),"avg_price":"103.15"}])
    def orderable(self,*args):return 10
    def request(self,name,payload):
        assert name=="price"
        return {"sym_exch":"A656C000","lst_trd_dt":"20261215","mltplr":"1000000","last_pric":"103.15"}
    def send_order(self,symbol,side,quantity=1):
        self.sent.append((symbol,side,quantity));self.orders_sent+=1
        now=self.clock.now();self.last_request={"sent_at":now.isoformat()}
        mode=self.modes.pop(0) if self.modes else "fill"
        if mode=="reject":raise broker.OrderRejected("offline rejection")
        if mode=="unknown_none":raise broker.UnknownOrderOutcome("offline unknown")
        filled=mode in {"fill","unknown_fill"}
        row={"id":str(len(self.sent)).zfill(10),"symbol":symbol,"side":side,"quantity":quantity,
             "filled":1 if filled else 0,"remaining":0 if filled else 1,"cancelled":0,
             "status":"6" if filled else "1","kind":"1","date":now.strftime("%Y%m%d"),
             "avg_price":"103.15" if len(self.sent)==1 else "103.17","original_id":None,
             "exchange_execution_id":str(len(self.sent)),"source":"R","exchange_received_time":now.strftime("%H:%M:%S"),
             "exchange_filled_time":now.strftime("%H:%M:%S") if filled else None}
        self.rows.append(row)
        if mode=="unknown_fill":raise broker.UnknownOrderOutcome("offline unknown but filled")
        return {"id":row["id"],"sent_at":now.isoformat(),"received_at":now.isoformat(),"side":side,"quantity":1}
    def cancel_order(self,order):
        self.cancelled.append(order["id"])
        row=next(r for r in self.rows if r["id"]==order["id"])
        row.update(remaining=0,filled=1 if self.cancel_fill else 0,cancelled=0 if self.cancel_fill else 1,status="6" if self.cancel_fill else "3")
        if self.cancel_fill:row["exchange_filled_time"]=self.clock.now().strftime("%H:%M:%S")
        return {"id":"9999999999","original_id":row["id"]}


class ControllerChecks(unittest.TestCase):
    def setUp(self):
        self.temporary=tempfile.TemporaryDirectory();self.addCleanup(self.temporary.cleanup)
        self.plan=schedule.make_schedule("20261027","09:50","10:00","10:30")
    def make(self,modes=None,cancel_fill=False,guard=None,clock=None,broker_object=None,resume=False):
        clock=clock or FakeClock();guard=guard or MemoryGuard()
        service=broker_object or FakeBroker(clock,modes,cancel_fill)
        log=ControllerLog(self.temporary.name)
        session=schedule.DemoSession(service,log,guard,self.plan,"A656C000",now=clock.now,sleep=clock.sleep,wait=clock.wait,monotonic=clock.monotonic,resume=resume)
        return session,service,clock,guard,log
    def signal(self,side="BUY"):return {"direction":side,"previous_close":"103.10","cutoff_price":"103.15","return":"0.0004"}
    def test_long_roundtrip_one_entry_one_exit(self):
        session,service,clock,_,_=self.make()
        session.run(self.signal())
        self.assertEqual([s[1] for s in service.sent],["BUY","SELL"])
        self.assertEqual(session.state["phase"],"completed")
        self.assertTrue(session.state["flat_verified"])
        self.assertEqual(clock.now(),self.plan.exit)
    def test_short_roundtrip_one_entry_one_exit(self):
        session,service,_,_,_=self.make();session.run(self.signal("SELL"))
        self.assertEqual([s[1] for s in service.sent],["SELL","BUY"])
        self.assertEqual(session.state["phase"],"completed")
    def test_zero_signal_has_no_orders(self):
        session,service,_,_,_=self.make();session.run(self.signal("NO_TRADE"))
        self.assertEqual(service.sent,[]);self.assertEqual(session.state["phase"],"no_trade")
        self.assertTrue(session.state["flat_verified"])
    def test_rejected_entry_no_exit_order(self):
        session,service,_,_,_=self.make(["reject"]);session.run(self.signal())
        self.assertEqual(len(service.sent),1);self.assertEqual(session.state["phase"],"entry_unfilled")
    def test_unknown_ack_resolves_filled_entry_without_resend(self):
        session,service,_,_,_=self.make(["unknown_fill","fill"]);session.run(self.signal())
        self.assertEqual(len(service.sent),2);self.assertEqual(session.state["phase"],"completed")
    def test_unknown_ack_without_history_never_resends_or_claims_flat(self):
        session,service,_,_,_=self.make(["unknown_none"])
        with self.assertRaises(schedule.RehearsalError):session.run(self.signal())
        session.abort()
        self.assertEqual(len(service.sent),1);self.assertEqual(session.state["phase"],"attention")
        self.assertFalse(session.state["flat_verified"])
    def test_pending_entry_is_cancelled_and_no_exit_order(self):
        session,service,_,_,_=self.make(["pending"]);session.run(self.signal())
        self.assertEqual(len(service.sent),1);self.assertEqual(len(service.cancelled),1)
        self.assertEqual(session.state["phase"],"entry_unfilled");self.assertTrue(session.state["flat_verified"])
    def test_entry_fill_during_cancel_is_then_closed(self):
        session,service,_,_,_=self.make(["pending","fill"],cancel_fill=True);session.run(self.signal())
        self.assertEqual(len(service.sent),2);self.assertEqual(len(service.cancelled),1)
        self.assertEqual(session.state["phase"],"completed")
    def test_resume_after_entry_ack_does_not_send_second_entry(self):
        session,service,clock,guard,_=self.make()
        orders=session.preflight(self.signal());clock.wait(self.plan.entry)
        session.send("entry","BUY",orders)
        clock.sleep(10)
        restored,_,_,_,_=self.make(guard=MemoryGuard(guard.state),clock=clock,broker_object=service,resume=True)
        restored.run(resume=True)
        self.assertEqual([s[1] for s in service.sent],["BUY","SELL"])
        self.assertEqual(restored.state["phase"],"completed")
    def test_resume_after_exit_ack_does_not_send_duplicate_close(self):
        session,service,clock,guard,_=self.make()
        orders=session.preflight(self.signal());clock.wait(self.plan.entry)
        leg=session.send("entry","BUY",orders);self.assertEqual(session.poll(leg)["filled"],1)
        clock.wait(self.plan.exit);session.send("exit","SELL",service.orders())
        restored,_,_,_,_=self.make(guard=MemoryGuard(guard.state),clock=clock,broker_object=service,resume=True)
        restored.run(resume=True)
        self.assertEqual(len(service.sent),2);self.assertTrue(restored.state["flat_verified"])
    def test_new_run_blocked_with_unresolved_previous_run(self):
        _,service,clock,guard,_=self.make()
        with self.assertRaises(schedule.RehearsalError):self.make(guard=MemoryGuard(guard.state),clock=clock,broker_object=service)
        self.assertEqual(service.sent,[])
    def test_unknown_close_stays_unresolved_without_extra_close(self):
        session,service,_,_,_=self.make(["fill","unknown_none"])
        with self.assertRaises(schedule.RehearsalError):session.run(self.signal())
        session.abort()
        self.assertEqual(len(service.sent),2);self.assertEqual(session.state["phase"],"attention")
        self.assertFalse(session.state["flat_verified"]);self.assertEqual(service.positions()[0]["quantity"],1)
    def test_cancelled_close_retries_only_after_reconciliation(self):
        session,service,_,_,_=self.make(["fill","pending","fill"]);session.run(self.signal())
        self.assertEqual([s[1] for s in service.sent],["BUY","SELL","SELL"])
        self.assertEqual(len(service.cancelled),1);self.assertTrue(session.state["flat_verified"])
    def test_existing_position_blocks_new_order(self):
        session,service,_,_,_=self.make()
        service.external_positions=[{"symbol":"A656C000","side":"BUY","quantity":1,"closable":1,"avg_price":"103.15"}]
        with self.assertRaises(schedule.RehearsalError):session.run(self.signal())
        self.assertEqual(service.sent,[])
    def test_late_entry_is_skipped(self):
        session,service,clock,_,_=self.make()
        def late(target):clock.wait(target+timedelta(seconds=3));return clock.now()
        session.wait=late;session.run(self.signal())
        self.assertEqual(service.sent,[]);self.assertEqual(session.state["phase"],"not_entered")
    def test_unknown_ack_ambiguous_new_orders_blocked(self):
        session,service,clock,_,_=self.make(["unknown_fill"])
        baseline=session.preflight(self.signal());clock.wait(self.plan.entry)
        leg=session.send("entry","BUY",baseline)
        other=copy.deepcopy(service.rows[0]);other["id"]="0000000002";service.rows.append(other)
        with self.assertRaises(schedule.RehearsalError):session.resolve(leg,service.orders())
        self.assertEqual(len(service.sent),1)
    def test_unknown_ack_rejects_old_manual_or_untimed_order(self):
        for changes in ({"exchange_received_time":"09:55:00"},{"source":"H"},{"exchange_received_time":None}):
            session,service,clock,_,_=self.make(["unknown_fill"])
            baseline=session.preflight(self.signal());clock.wait(self.plan.entry)
            leg=session.send("entry","BUY",baseline)
            service.rows[0].update(changes)
            with self.subTest(changes=changes),self.assertRaises(schedule.RehearsalError):session.resolve(leg,service.orders())
            self.assertIsNone(leg["id"])

    def test_pre_entry_recheck_detects_position_added_after_preflight(self):
        session,service,clock,_,_=self.make()
        def wait(target):
            result=clock.wait(target)
            if target==self.plan.ready_by-timedelta(seconds=15):
                service.external_positions=[{"symbol":"A656C000","side":"BUY","quantity":1,"closable":1,"avg_price":"103.15"}]
            return result
        session.wait=wait
        with self.assertRaises(schedule.RehearsalError):session.run(self.signal())
        self.assertEqual(service.sent,[])

    def test_error_logging_or_state_failure_still_invokes_abort(self):
        clock=FakeClock();service=FakeBroker(clock);guard=MemoryGuard()
        class BrokenLog(ControllerLog):
            def emit(self,event,**values):
                if event=="demo_error":raise OSError("offline disk error")
                super().emit(event,**values)
        class StubSession:
            def __init__(self):self.state={"phase":"holding","flat_verified":False};self.aborted=0
            def store(self,**values):
                if "last_error" in values:raise OSError("offline disk error")
                self.state.update(values)
            def run(self,*args,**kwargs):raise RuntimeError("offline failure after entry")
            def abort(self):self.aborted+=1;self.state["phase"]="attention"
            def report(self):pass
        stub=StubSession();log=BrokenLog(self.temporary.name)
        args=SimpleNamespace(resume=False,symbol="A656C000")
        with patch.object(schedule,"RuntimeGuard",return_value=contextlib.nullcontext(guard)),patch.object(schedule,"DemoBroker",return_value=service),patch.object(schedule,"DemoSession",return_value=stub),patch.object(schedule,"prepare_signal",return_value=self.signal()):
            result=schedule.execute_demo(args,log,self.plan)
        self.assertFalse(result);self.assertEqual(stub.aborted,1);self.assertEqual(service.sent,[])

    def test_resume_with_different_credentials_blocked_before_session(self):
        clock=FakeClock();service=FakeBroker(clock)
        guard=MemoryGuard({"phase":"holding","schedule":self.plan.public(),"owner_fingerprint":"OTHER_OWNER"})
        args=SimpleNamespace(resume=True,symbol="A656C000")
        log=ControllerLog(self.temporary.name)
        with patch.object(schedule,"RuntimeGuard",return_value=contextlib.nullcontext(guard)),patch.object(schedule,"DemoBroker",return_value=service),patch.object(schedule,"DemoSession",side_effect=AssertionError("must not construct a session")):
            result=schedule.execute_demo(args,log,self.plan)
        self.assertFalse(result);self.assertEqual(service.sent,[])

    def test_failure_report_does_not_invent_pnl(self):
        session,_,_,_,log=self.make();session.store(phase="attention")
        session.report()
        self.assertIsNone(log.saved["summary.json"]["gross_pnl_krw"])
        self.assertFalse(log.saved["summary.json"]["flat_verified"])
    def test_runtime_guard_failed_os_lock_blocks_loading_state(self):
        target="msvcrt.locking" if schedule.os.name=="nt" else "fcntl.flock"
        with patch(target,side_effect=OSError("locked")):
            with self.assertRaises(schedule.RehearsalError):
                with schedule.RuntimeGuard(Path(self.temporary.name)/"runtime"):pass


if __name__ == "__main__":
    unittest.main(verbosity=2)
