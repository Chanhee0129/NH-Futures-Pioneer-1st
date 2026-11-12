"""H3: Polymarket event-conditioned trading for the week03 MGC/MCL single-instrument strategy.

    gamma.py         read the Gamma recorder output (read-only), probability changes from real observations only
    transmission.py  asynchronous Claude analysis of each event's economic transmission path to gold / crude
    h3.py            H3 decision: conditions A-G, every WAIT reason recorded
    runner.py        separate executor (H1 + H3) with a single-order-owner guard; reuses the existing order machine
    replay.py        offline replay of recorded Gamma data and NH bars; never sends orders

H3's predictive power is NOT verified: there is no Polymarket price history before 2026-11-12 17:05 KST
and the CLOB API answers HTTP 451 from this network. Every H3 record carries edge_status UNVERIFIED.
"""
