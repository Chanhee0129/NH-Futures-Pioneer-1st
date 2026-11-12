"""Quant adaptive position sizing for the H1 strategy (offline research; the live runner never imports this package).

No LLM decides a quantity here. Quantities come from account capital, volatility, trend state,
book liquidity, margin and stop risk; every decision is reproducible from recorded data.
"""
