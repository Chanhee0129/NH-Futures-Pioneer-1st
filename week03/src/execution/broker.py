"""No real-account order transport exists in this package."""
import os
from pathlib import Path
from .ledger import ExecutionError

class SingleWriter:
    def __init__(self,path):
        self.path=Path(path)
        self.fd=None
    def __enter__(self):
        self.path.parent.mkdir(parents=True,exist_ok=True)
        try:
            self.fd=os.open(str(self.path),os.O_CREAT|os.O_EXCL|os.O_WRONLY)
        except FileExistsError:
            raise ExecutionError("writer_lock_exists_manual_inspection_required")
        os.write(self.fd,str(os.getpid()).encode())
        return self
    def __exit__(self,*args):
        os.close(self.fd)
        self.path.unlink()

class BrokerDemo:
    """Autonomous EIST remains blocked; explicit connectivity checks use NHBrokerDemo."""
    def __init__(self,*,environment="DEMO",enable_demo_orders=False,evidence=None):
        if environment!="DEMO":
            raise ExecutionError("real_account_orders_forbidden")
        if not enable_demo_orders:
            raise ExecutionError("explicit_demo_flag_required")
        # Neither a boolean config nor a fabricated evidence file opens this boundary.
        raise ExecutionError(
            "BROKER_DEMO_BLOCKED: autonomous EIST requires a frozen CLOB market, "
            "available probability history and verified continuous strategy-to-broker integration; "
            "the separate MES demo round-trip and read-only shadow checks do not enable it")

class MockSender:
    """Fault-injection transport only. Must never be used as a real broker."""
    def __init__(self,ledger,send):
        self.ledger,self.send=ledger,send
    def submit(self,oid,signal_id,purpose,side,qty,at,revalidate):
        if not revalidate():
            raise ExecutionError("preflight_failed")
        self.ledger.intent(oid,signal_id,purpose,side,qty,at)
        try:
            broker_id=self.send(oid,side,qty)
        except Exception:
            self.ledger.failure(oid,"response_lost")
            raise ExecutionError("order_outcome_unknown_no_retry")
        self.ledger.acknowledge(oid,broker_id)
        return broker_id
