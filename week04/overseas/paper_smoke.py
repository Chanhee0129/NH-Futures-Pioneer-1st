"""Real quotes, simulated executions. This object has no NH write capability."""
from decimal import Decimal
from copy import deepcopy
from .demo_execution import positions,Rejected
from .catalog import account_snapshot
from .market import KST
from week03.archive.src.execution.nh_demo import number


class PaperSmokeBroker:
    is_simulated=True
    wire_requests=0
    wire_acks=0
    def __init__(self,risk):
        self.risk=risk;self.clock=risk.client.clock;self.orders=[];self.position={}
        self.fee=Decimal(0);self.gross=Decimal(0);self.cashflow={}
    def snapshot(self):
        # Account isolation continues to be checked against real read-only responses.
        actual=account_snapshot(self.risk.client)
        if positions(actual['positions']) or actual['pending']:raise ValueError('PAPER_REAL_ACCOUNT_NOT_FLAT')
        if not any(self.position.values()):self.gross=sum(self.cashflow.values(),Decimal(0))
        return {'orders':deepcopy(self.orders),'pending':[],
                'positions':[{'occurs1_sym':s,'occurs1_opint_qty':str(abs(q)),
                              'occurs1_trd_tp':'1' if q>0 else '2'} for s,q in self.position.items() if q],
                'deposit':{'cur_cd':'USD','fee':str(self.fee),'etc_fee':'0','cls_pl_amt':str(self.gross),
                           'dps_aset_amt':str(Decimal(100000)+self.gross-self.fee)}}
    def place(self,req,closing=False,cancel_id=None):
        try:return self._place_checked(req,closing,cancel_id)
        except ValueError:raise Rejected('PAPER_PRECHECK_FAILED') from None

    def _place_checked(self,req,closing=False,cancel_id=None):
        if cancel_id:raise ValueError('PAPER_NO_PENDING_ORDER')
        self.risk._window(closing)
        q=self.risk.exit_book(req['symbol']) if closing else self.risk.books()[req['symbol']]
        buy=req['side']=='BUY';touch=q['ask' if buy else 'bid']
        if (buy and number(req['limit_price'])<touch) or (not buy and number(req['limit_price'])>touch):
            raise Rejected('PAPER_LIMIT_NOT_MARKETABLE')
        if q['ask_qty' if buy else 'bid_qty']<req['quantity']:raise Rejected('PAPER_SIZE')
        self.risk._envelope(req['symbol'],touch)
        if closing:
            pos=self.position.get(req['symbol'],0)
            if not pos or (pos>0)==buy or abs(pos)<req['quantity']:raise ValueError('PAPER_CLOSE_EXPOSURE')
        qty=req['quantity'];symbol=req['symbol'];oid=str(800000+len(self.orders)+1)
        self.position[symbol]=self.position.get(symbol,0)+(qty if buy else -qty)
        mult=number(self.risk.contracts[symbol]['multiplier'])
        self.cashflow[symbol]=self.cashflow.get(symbol,Decimal(0))+(-1 if buy else 1)*qty*touch*mult
        self.fee+=2*qty
        stamp=self.clock().astimezone(KST).strftime('%Y%m%d%H%M%S')
        row={f'occurs1_{k}':str(v) for k,v in dict(ord_no=oid,sym=symbol,trd_tp='1' if buy else '2',
             ord_qty=qty,exec_qty=qty,ord_rem_qty=0,cxl_qty=0,ord_avg_pric=touch,exec_no=oid+'1',
             ord_pric=req['limit_price'],ord_sts=6,qt_tp=1,org_ord_no=0,ord_rcv_tm=stamp,exec_tm=stamp).items()}
        self.orders.append(row);return oid
