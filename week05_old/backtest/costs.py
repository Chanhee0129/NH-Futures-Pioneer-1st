from dataclasses import dataclass
from week05_old.models import finite


@dataclass(frozen=True)
class Costs:
    commission_per_side: float
    spread_ticks: float
    slippage_ticks_per_side: float
    label: str = 'ASSUMPTION_NOT_ACCOUNT_FEE'

    def __post_init__(self):
        if not finite(self.commission_per_side,self.spread_ticks,self.slippage_ticks_per_side) or min(self.commission_per_side,self.spread_ticks,self.slippage_ticks_per_side)<0:
            raise ValueError('INVALID_COSTS')

    def round_trip(self,instrument):
        return 2*self.commission_per_side+(self.spread_ticks+2*self.slippage_ticks_per_side)*instrument.tick_value

    def fill(self,price,side,instrument,quote=None):
        sign=1 if side=='LONG' else -1
        # A real ask/bid already includes spread. Never add a second spread charge.
        base=(quote.ask if sign>0 else quote.bid) if quote is not None else price+sign*self.spread_ticks/2*instrument.tick
        return base+sign*self.slippage_ticks_per_side*instrument.tick


def scenarios(commission=1.0):
    return {'fee_only':Costs(commission,0,0), 'spread':Costs(commission,2,0),
            **{f'slip_{n}':Costs(commission,2,n) for n in (1,2,3)},
            'stress':Costs(commission*2,4,5)}
