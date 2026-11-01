"""Durable intent-before-send journal. Unknown outcomes are never auto-resubmitted."""
import json
import math
import sqlite3
from datetime import datetime
from pathlib import Path
from ..common import iso, stamp, finite

class ExecutionError(RuntimeError):
    pass

class Ledger:
    def __init__(self, path=":memory:", max_position=1):
        self.db = sqlite3.connect(str(path))
        self.db.row_factory = sqlite3.Row
        self.max_position = max_position
        self.db.executescript("""
        PRAGMA synchronous=FULL;
        CREATE TABLE IF NOT EXISTS orders(
          id TEXT PRIMARY KEY, signal_id TEXT, purpose TEXT, side INTEGER, qty INTEGER,
          submitted TEXT, broker_id TEXT, status TEXT, reason TEXT);
        CREATE TABLE IF NOT EXISTS fills(
          id TEXT PRIMARY KEY, order_id TEXT, qty INTEGER, price REAL,
          executed TEXT, received TEXT);
        CREATE TABLE IF NOT EXISTS control(key TEXT PRIMARY KEY, value TEXT);
        """)
        if self.db.execute("SELECT 1 FROM control WHERE key='synced'").fetchone() is None:
            self.set("synced", False)
        elif self.orders():
            # Every process restart requires a fresh complete broker snapshot.
            self.set("synced", False)

    def set(self, key, value):
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO control VALUES (?,?)",(key,json.dumps(value)))

    def get(self,key,default=None):
        row=self.db.execute("SELECT value FROM control WHERE key=?",(key,)).fetchone()
        return json.loads(row[0]) if row else default

    def orders(self):
        return [dict(r) for r in self.db.execute("SELECT * FROM orders ORDER BY submitted,id")]

    def fills(self):
        return [dict(r) for r in self.db.execute("SELECT * FROM fills ORDER BY received,id")]

    def order(self, oid):
        row=self.db.execute("SELECT * FROM orders WHERE id=?",(oid,)).fetchone()
        if not row:
            raise ExecutionError("unknown_order")
        return dict(row)

    def filled(self, oid):
        return self.db.execute("SELECT COALESCE(SUM(qty),0) FROM fills WHERE order_id=?",(oid,)).fetchone()[0]

    def position(self):
        return self.db.execute("""SELECT COALESCE(SUM(f.qty*o.side),0)
            FROM fills f JOIN orders o ON o.id=f.order_id""").fetchone()[0]

    def pending(self):
        return [o for o in self.orders() if o["status"] not in ("FILLED","CANCELLED","REJECTED")]

    @property
    def state(self):
        if self.get("error"):
            return "UNRESOLVED"
        if not self.get("synced"):
            return "SYNC_REQUIRED"
        pending=self.pending()
        if pending:
            if any(o["status"]=="UNKNOWN" for o in pending):
                return "UNKNOWN"
            if any(o["purpose"]=="exit" for o in pending):
                return "EXIT_PENDING"
            return "PARTIALLY_FILLED" if self.position() else "ENTRY_PENDING"
        return "OPEN" if self.position() else "FLAT"

    def intent(self, oid, signal_id, purpose, side, qty, at):
        if self.db.execute("SELECT 1 FROM orders WHERE id=?",(oid,)).fetchone():
            raise ExecutionError("duplicate_order_intent")
        if not self.get("synced") or self.get("error") or self.pending():
            raise ExecutionError("execution_not_ready")
        if side not in (-1,1) or isinstance(qty,bool) or int(qty)!=qty or qty<=0:
            raise ExecutionError("invalid_quantity_or_side")
        pos=self.position()
        if purpose=="entry":
            if pos or qty>self.max_position or self.get("emergency"):
                raise ExecutionError("entry_risk_block")
        elif purpose=="exit":
            if not pos or pos*side>=0 or qty>abs(pos):
                raise ExecutionError("exit_would_increase_exposure")
        else:
            raise ExecutionError("invalid_purpose")
        with self.db:
            self.db.execute("INSERT INTO orders VALUES (?,?,?,?,?,?,NULL,'INTENT',NULL)",
                            (oid,signal_id,purpose,side,qty,iso(at)))

    def acknowledge(self,oid,broker_id):
        if not broker_id:
            raise ExecutionError("broker_order_number_missing")
        o=self.order(oid)
        if o["broker_id"] and o["broker_id"]!=broker_id:
            raise ExecutionError("broker_order_number_changed")
        if o['broker_id']==broker_id and o['status'] in ('FILLED','CANCELLED','REJECTED','PARTIAL','CANCEL_PENDING'):
            return
        with self.db:
            self.db.execute("UPDATE orders SET broker_id=?,status='ACKNOWLEDGED' WHERE id=?",
                            (broker_id,oid))

    def failure(self,oid,reason,*,definitely_not_sent=False):
        status="REJECTED" if definitely_not_sent else "UNKNOWN"
        with self.db:
            self.db.execute("UPDATE orders SET status=?,reason=? WHERE id=?",(status,reason,oid))
        if self.order(oid)["purpose"]=="exit" or not definitely_not_sent:
            self.set("error",reason)

    def fill(self,fid,oid,qty,price,executed,received):
        o=self.order(oid)
        if not finite(price) or price<=0 or not finite(qty) or isinstance(qty,bool) or int(qty)!=qty or qty<=0:
            raise ExecutionError('invalid_fill')
        existing=self.db.execute("SELECT * FROM fills WHERE id=?",(fid,)).fetchone()
        value=(fid,oid,qty,float(price),iso(executed),iso(received))
        if existing:
            if tuple(existing)!=value:
                self.set("error","conflicting_fill_id")
                raise ExecutionError("conflicting_fill_id")
            return False
        if not o["broker_id"]:
            raise ExecutionError("fill_without_broker_order_number")
        if not finite(price) or price<=0 or isinstance(qty,bool) or int(qty)!=qty or qty<=0:
            raise ExecutionError("invalid_fill")
        if stamp(executed)<stamp(o["submitted"]) or stamp(received)<stamp(executed):
            self.set("error","fill_clock_mismatch")
            raise ExecutionError("fill_clock_mismatch")
        total=self.filled(oid)+qty
        if total>o["qty"]:
            self.set("error","overfill")
            raise ExecutionError("overfill")
        with self.db:
            self.db.execute("INSERT INTO fills VALUES (?,?,?,?,?,?)",value)
            self.db.execute("UPDATE orders SET status=? WHERE id=?",
                            ("FILLED" if total==o["qty"] else "PARTIAL",oid))
        return True

    def request_cancel(self,oid):
        o=self.order(oid)
        if o["status"] in ("FILLED","CANCELLED","REJECTED","CANCEL_PENDING"):
            raise ExecutionError("not_cancellable")
        with self.db:
            self.db.execute("UPDATE orders SET status='CANCEL_PENDING' WHERE id=?",(oid,))

    def confirm_cancel(self,oid,remaining):
        o=self.order(oid)
        if o["status"]!="CANCEL_PENDING" or remaining!=0:
            raise ExecutionError("cancel_not_confirmed")
        with self.db:
            self.db.execute("UPDATE orders SET status='CANCELLED' WHERE id=?",(oid,))

    def vwap(self,oid):
        row=self.db.execute("SELECT SUM(qty*price),SUM(qty) FROM fills WHERE order_id=?",(oid,)).fetchone()
        return row[0]/row[1] if row[1] else None

    def reconcile(self,position,open_order_ids,*,complete=True):
        if not complete:
            self.set("synced",False)
            raise ExecutionError("incomplete_broker_snapshot")
        expected={o["broker_id"] for o in self.pending()}
        if None in expected or position!=self.position() or expected!=set(open_order_ids):
            self.set("synced",False)
            self.set("error","broker_ledger_mismatch")
            raise ExecutionError("broker_ledger_mismatch")
        if any(o["status"] in ("INTENT","UNKNOWN","CANCEL_PENDING") for o in self.pending()):
            self.set("synced",False)
            raise ExecutionError("ambiguous_order_requires_status_and_fills")
        self.set("synced",True)
        self.set("error",None)

    def read_failure(self):
        self.set("synced",False)

    def emergency_stop(self):
        self.set("emergency",True)

    def safe_to_stop(self):
        return self.state=="FLAT" and not self.pending()
