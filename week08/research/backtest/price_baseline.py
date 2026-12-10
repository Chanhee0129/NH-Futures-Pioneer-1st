"""Price-only signal. This module never reads Kalshi/ranking/LLM data."""
from decimal import Decimal
from .common import START, END, pd, cutoff, contract, previous_open, completed_close, is_open


def run(bars):
    rows = []
    for day in pd.date_range(START, END):
        for asset in ['ZT', 'MES']:
            symbol = contract(asset, day)
            prior = previous_open(day, asset)
            cur = completed_close(bars, symbol, day)
            prev = completed_close(bars, symbol, prior)
            opened = is_open(cutoff(day) + pd.Timedelta(minutes=5), asset)
            action = ('CLOSED_NO_ENTRY' if not opened else
                      'INPUT_UNAVAILABLE' if cur is None or prev is None else
                      'BUY' if Decimal(str(cur.close)) > Decimal(str(prev.close)) else
                      'SELL' if Decimal(str(cur.close)) < Decimal(str(prev.close)) else 'WAIT')
            rows.append(dict(date=str(day.date()), asset=asset, strategy='P-Price', action=action,
                             strict_action=action, contract=symbol,
                             current_signal_bar_end=(cur.start_utc + pd.Timedelta(minutes=5)).isoformat() if cur is not None else None,
                             previous_signal_bar_end=(prev.start_utc + pd.Timedelta(minutes=5)).isoformat() if prev is not None else None,
                             current_signal_contract=symbol, previous_signal_contract=symbol))
    return pd.DataFrame(rows)
