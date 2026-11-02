"""Quote-driven local execution; fills are always after signal availability."""
import math
from datetime import timedelta
from ..common import stamp, iso, KST, session_reason
from ..strategy.risk import entry_guard
from ..strategy.signals import decision
from .ledger import Ledger
from ..instruments import trade_spec, trade_symbol
from decimal import Decimal

def dec(value):
    return Decimal(str(value))

class PaperBroker:
    def __init__(self,config,variant,*,slippage_ticks=0,commission=0,decision_fn=None):
        self.config,self.variant=config,variant
        self.spec=trade_spec(config)
        self.slippage_ticks,self.commission=slippage_ticks,commission
        self.ledger=Ledger()
        self.ledger.reconcile(0,[])
        self.pending_signal=None
        self.open_trade=None
        self.trades=[]
        self.positions=[]
        self.rejections=[]
        self.daily_entries={}
        self.daily_pnl={}
        self.exit_signal=None
        self.decision_fn=decision_fn or (lambda store, at, variant: decision(store, at, variant))

    def day(self,now):
        return stamp(now).astimezone(KST).date().isoformat()

    def guard(self,now):
        day=self.day(now)
        return entry_guard(now,self.config,variant=self.variant,
            entries=self.daily_entries.get(day,0),daily_pnl=self.daily_pnl.get(day,0),
            occupied=self.ledger.state!="FLAT" or self.pending_signal is not None,
            emergency=self.ledger.get("emergency",False))

    def signal(self,row,now):
        if not row["valid"]:
            return
        reason=self.guard(now)
        if reason:
            self.rejections.append({"signal_id":row["signal_id"],"at":iso(now),"reason":reason})
            return
        self.pending_signal=dict(row)

    def clock(self,now):
        if self.pending_signal and (stamp(now)-stamp(self.pending_signal["decision_timestamp"])).total_seconds()>self.config["risk"]["entry_timeout_seconds"]:
            self.rejections.append({"signal_id":self.pending_signal["signal_id"],"at":iso(now),"reason":"entry_quote_timeout"})
            self.pending_signal=None
        if self.open_trade and self.exit_signal is None:
            t=self.open_trade
            if self.ledger.get("emergency"):
                self.exit_signal=(stamp(now),"emergency_stop")
            elif (stamp(now)-stamp(t["entry_time"])).total_seconds()>=self.config["risk"]["holding_seconds"]:
                self.exit_signal=(stamp(now),"max_holding")
            elif session_reason(now,self.config,event_required=self.variant!="B0"):
                self.exit_signal=(stamp(now),"session_or_event_end")

    def quote(self,q,store):
        now=stamp(q["received_at"])
        self.clock(now)
        # Invalid data blocks fills but never clears a position or a pending exit.
        if store.quote_reason(q,now) or session_reason(now,self.config,event_required=False):
            return
        if self.open_trade:
            t=self.open_trade
            mark=q["bid"] if t["side"]==1 else q["ask"]
            move=(dec(mark)-dec(t['entry_price']))*t['side']
            unreal=float(move*dec(self.spec['multiplier']))
            if self.exit_signal is None:
                reason=None
                if move<=-t["stop_ticks"]*dec(self.spec['tick']):
                    reason="stop"
                elif move>=t["take_ticks"]*dec(self.spec['tick']):
                    reason="take_profit"
                elif self.daily_pnl.get(self.day(now),0)+unreal <= -self.config["risk"]["daily_loss_usd"]:
                    reason="daily_loss_limit"
                if reason:
                    self.exit_signal=(now,reason)
            # A quote triggering a stop is not also assumed to fill it.
            if self.exit_signal and now>self.exit_signal[0] and stamp(q["observed_at"])>=self.exit_signal[0]:
                self._exit(q,now,self.exit_signal[1])
            self.positions.append({"at":iso(now),"quantity":self.ledger.position(),"state":self.ledger.state,
                                   "unrealized_pnl":unreal if self.open_trade else 0})
            return
        if self.pending_signal:
            s=self.pending_signal
            submitted=stamp(s["decision_timestamp"])
            if now<=submitted or stamp(q["observed_at"])<submitted:
                return
            # Re-evaluate all entry gates at the next executable quote.
            fresh=self.decision_fn(store,now,self.variant)
            self.pending_signal=None
            reason=self.guard(now)
            if s.get("source") == "POLITICAL_PROBABILITY_ONLY" and fresh["signal_id"] != s["signal_id"]:
                reason = reason or "political_candidate_changed"
            if reason or not fresh["valid"] or fresh["direction"]!=s["direction"]:
                self.rejections.append({"signal_id":s["signal_id"],"at":iso(now),
                                        "reason":reason or fresh["reason"] or "direction_changed"})
                return
            side=s["direction"]
            reference=q["ask"] if side==1 else q["bid"]
            price=float(dec(reference)+side*dec(self.spec['tick'])*self.slippage_ticks)
            oid=s["signal_id"]+"-entry"
            self.ledger.intent(oid,s["signal_id"],"entry",side,1,now)
            self.ledger.acknowledge(oid,"LOCAL-"+oid)
            self.ledger.fill(oid+"-fill",oid,1,price,now,now)
            day=self.day(now)
            self.daily_entries[day]=self.daily_entries.get(day,0)+1
            self.open_trade={"signal_id":s["signal_id"],"symbol":trade_symbol(self.config),"side":side,"entry_time":iso(now),
                 "entry_reference":reference,"entry_price":price,"entry_order_id":oid,
                 "stop_ticks":s["stop_ticks"],
                 "take_ticks":math.ceil(s["stop_ticks"]*self.config["risk"]["take_profit_multiple"]),
                 "decision_timestamp":s["decision_timestamp"],"shock_5m":s.get("shock_5m")}
            if s.get("source") == "POLITICAL_PROBABILITY_ONLY":
                self.open_trade["political_candidate"] = dict(s)

    def _exit(self,q,now,reason):
        t=self.open_trade
        reference=q["bid"] if t["side"]==1 else q["ask"]
        price=float(dec(reference)-t["side"]*dec(self.spec['tick'])*self.slippage_ticks)
        oid=t["signal_id"]+"-exit"
        self.ledger.intent(oid,t["signal_id"],"exit",-t["side"],1,self.exit_signal[0])
        self.ledger.acknowledge(oid,"LOCAL-"+oid)
        self.ledger.fill(oid+"-fill",oid,1,price,now,now)
        gross=float((dec(price)-dec(t["entry_price"]))*t["side"]*dec(self.spec['multiplier']))
        reference_gross=float((dec(reference)-dec(t["entry_reference"]))*t["side"]*dec(self.spec['multiplier']))
        other_fees=2*(self.config['costs']['other_verified_fees_per_side_usd'] or 0)
        net=gross-2*self.commission-other_fees
        self.trades.append({**t,"strategy":self.variant,"quantity":1,"exit_time":iso(now),
            "exit_price":price,"exit_reference":reference,"exit_reason":reason,
            "gross_pnl":gross,"reference_gross_pnl":reference_gross,
            "slippage_cost":reference_gross-gross,"commission":2*self.commission,
            "net_pnl":net,'other_fees':other_fees,"cost_status":"ASSUMED_SCENARIO",
            "fill_source":"LOCAL_SIMULATION","slippage_ticks_per_side":self.slippage_ticks,
            "commission_per_side":self.commission,
            "signal_to_fill_seconds":(stamp(t["entry_time"])-stamp(t["decision_timestamp"])).total_seconds()})
        day=self.day(now)
        self.daily_pnl[day]=self.daily_pnl.get(day,0)+net
        self.open_trade=None
        self.exit_signal=None

    def finish(self,now):
        self.clock(now)
        return {"state":self.ledger.state,"remaining_quantity":self.ledger.position(),
                "pending_entry":self.pending_signal is not None,
                "unclosed_risk":bool(self.open_trade),
                "safe_to_stop":self.ledger.safe_to_stop() and self.pending_signal is None}
