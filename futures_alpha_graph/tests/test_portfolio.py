"""Cross-sectional portfolio engine and budget guard tests (offline)."""
import numpy as np
import pandas as pd
import pytest

from futures_alpha_graph.backtest import portfolio as pf


def _panel(T=60, N=20, seed=0):
    rng = np.random.default_rng(seed)
    idx = pd.date_range("2026-07-01", periods=T, freq="D", tz="UTC")
    cols = [f"P{i:02d}" for i in range(N)]
    return idx, cols, pd.DataFrame(rng.normal(0, 1, (T, N)), index=idx, columns=cols)


def test_decile_weights_ls_lo():
    s = pd.Series(np.arange(20.0), index=[f"P{i}" for i in range(20)])
    w = pf.decile_weights(s, long_only=False)
    assert w[["P18", "P19"]].tolist() == [0.5, 0.5] and w[["P0", "P1"]].tolist() == [-0.5, -0.5]
    assert w.sum() == pytest.approx(0) and (w != 0).sum() == 4
    lo = pf.decile_weights(s, long_only=True)
    assert lo.sum() == pytest.approx(1) and (lo < 0).sum() == 0


def test_perfect_signal_positive_and_costs_reduce():
    idx, cols, fwd = _panel()
    scores = fwd.copy()                       # oracle score (test only): should earn a positive spread
    zero = pd.Series(0.0, index=cols)
    r0, _ = pf.run_portfolio(scores, fwd * 0.01, zero, long_only=False)
    r1, _ = pf.run_portfolio(scores, fwd * 0.01, pd.Series(0.001, index=cols), long_only=False)
    assert r0["net"].mean() > 0
    assert (r1["net"] <= r0["net"] + 1e-12).all() and r1["cost"].sum() > 0


def test_dynamic_polarity_uses_only_realised_returns():
    idx = pd.date_range("2026-07-01", periods=5, freq="D", tz="UTC")
    net = pd.Series([0.01, -0.05, 0.02, 0.02, 0.02], index=idx)
    single = {"F": {"ls": pd.DataFrame({"net": net})}}
    pol = pf.dynamic_polarity(single, "ls", realised_lag=2)["F"]
    # at t index 2 only net[0] is known (lag 2): +; at t=3 net[0]+net[1] < 0: -
    assert pol.iloc[0] == 0 and pol.iloc[1] == 0 and pol.iloc[2] == 1 and pol.iloc[3] == -1
    # changing a future return must not change earlier polarity
    net2 = net.copy()
    net2.iloc[4] = -1.0
    pol2 = pf.dynamic_polarity({"F": {"ls": pd.DataFrame({"net": net2})}}, "ls", 2)["F"]
    assert (pol2.iloc[:5] == pol.iloc[:5]).all()


def test_contract_feasibility_rounds_to_zero_for_large_notional():
    w = pd.Series({"A": 0.5, "B": -0.5})
    out = pf.contract_feasibility(w, pd.Series({"A": 300_000.0, "B": 20_000.0}), pd.Series({"A": 20000, "B": 2000}),
                                  100_000)
    assert "A" in out["products_rounded_to_zero"] and out["contracts"]["B"] == -2


def test_budget_guard_blocks(monkeypatch):
    from futures_alpha_graph.research import llm
    monkeypatch.setattr(llm, "spent_usd", lambda: 49.9)
    with pytest.raises(llm.BudgetExceeded):
        llm.check_budget(0.5, essential=True)
    monkeypatch.setattr(llm, "spent_usd", lambda: 41.0)
    with pytest.raises(llm.BudgetExceeded):
        llm.check_budget(0.1, essential=False)
    llm.check_budget(0.1, essential=True)
