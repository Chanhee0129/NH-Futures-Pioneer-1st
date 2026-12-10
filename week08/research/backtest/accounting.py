"""Original independent Decimal accounting: one adverse tick on each leg."""
from .common import SPECS
from decimal import Decimal as D

def value(side,entry,exit,asset,q=1):
    sp=SPECS[asset];side=D(str(side));qty=D(str(q));e=D(str(entry));x=D(str(exit));mult=D(str(sp['multiplier']));tick=D(str(sp['tick']));fee=D(str(sp['commission_side']))*2*qty*abs(side)
    gross=side*(x-e)*mult*qty;afterfee=gross-fee;slipped_entry=e+side*tick;slipped_exit=x-side*tick;net=side*(slipped_exit-slipped_entry)*mult*qty-fee
    assert afterfee-net==2*tick*mult*qty*abs(side)
    return dict(A_USD=float(gross),B_USD=float(afterfee),C_USD=float(net),commission_USD=float(fee),slippage_USD=float(afterfee-net),C_entry=float(slipped_entry),C_exit=float(slipped_exit))
