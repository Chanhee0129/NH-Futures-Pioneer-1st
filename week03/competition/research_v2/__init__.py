"""research_v2: offline comparison of the live H1 rule with four quantitative models.

    A  order-flow / quote imbalance      (ofi.py)
    B  logistic direction forecast 5/10/20 min   (models.py)
    C  regime switching (2-state Gaussian HMM + simple classifier)   (models.py)
    D  cost-sensitive meta-labelling of H1 signals   (models.py)

Everything here is read-only research: recorded bars and the recorded quote capture are
opened for reading, nothing connects to NH, nothing subscribes to market data, no order
path is imported, and nothing under the running runner's runtime folder is written.
The live strategy code and config are imported, never modified.
"""
