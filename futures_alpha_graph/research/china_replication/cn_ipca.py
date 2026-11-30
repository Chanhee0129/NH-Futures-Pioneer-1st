"""China replication — IPCA-5 benchmark (Kelly, Pruitt & Su 2019) and alphas of the F-AB multi-factor portfolios.

  python -m futures_alpha_graph.research.china_replication.cn_ipca      (after evaluate.py)

Characteristics = the raw variables the paper says GPT could use (basis, spot, premium, OHLC, volume, amount, return),
turned into cross-sectional ranks in [-0.5, 0.5] at the D close (+ a constant); missing -> 0 (cross-sectional median).
Two benchmark versions per period (protocol "ipca"):
  investable   Gamma estimated on the polarity window only; test-period factor returns are managed portfolios
               (weights Z_t Gamma (Gamma'Z_t'Z_t Gamma)^-1, known at t) -> a tradable benchmark
  explanatory  Gamma re-estimated on the evaluation window itself (uses the test returns) -> descriptive only
Alpha = intercept of the portfolio's daily gross return on the 5 IPCA factor returns (Newey-West t, lag 5).
Output: reports/china_replication/CHINA_IPCA_RESULTS.csv, artifacts/china_replication/ipca.json
"""
from __future__ import annotations

import pickle

import numpy as np
import pandas as pd

from futures_alpha_graph.research import ipca
from futures_alpha_graph.research.china_replication import evaluate, protocol
from futures_alpha_graph.settings import ARTIFACTS, PKG, now_kst_iso, write_json

OUT = ARTIFACTS / "china_replication"
REP = PKG / "reports" / "china_replication"


def characteristics(D: dict) -> dict:
    p = D["p"]
    idx = D["idx"]
    names = sorted(D["frames"])
    piv = lambda s: p.assign(_v=s).pivot_table(index="date", columns="futuresname", values="_v", aggfunc="first").reindex(index=idx.tz_localize(None), columns=names).set_index(idx)
    g = p.sort_values("date").groupby("futuresname")
    raw = {"prem": p.futures_premium_discount, "basis_spot": p.basis / p.spot_price, "ret1": p["return"],
           "ret5": g["return"].transform(lambda x: x.rolling(5, min_periods=3).sum()),
           "ret20": g["return"].transform(lambda x: x.rolling(20, min_periods=10).sum()),
           "range": (p.high - p.low) / p.close, "oc": (p.close - p.open) / p.open, "logvol": np.log1p(p.volume),
           "logamt": np.log1p(p.amount), "dlogvol": g.volume.transform(lambda x: np.log1p(x).diff()),
           "doi": g.open_interest.transform(lambda x: x.pct_change())}
    M = D["U"]["CN-FULL"]
    ranks = {}
    for k, s in raw.items():
        X = piv(s.replace([np.inf, -np.inf], np.nan)).where(M)
        ranks[k] = X.rank(axis=1, pct=True) - 0.5
    Z = {}
    for t in idx:
        m = M.loc[t]
        cols = m[m].index
        if len(cols) < 8:
            continue
        z = pd.DataFrame({k: ranks[k].loc[t, cols] for k in ranks}).fillna(0.0)
        z["const"] = 1.0
        Z[t] = z
    return Z


def main():
    cfg = protocol.check()
    D = evaluate.load("amount")
    Z = characteristics(D)
    with open(OUT / "eval_cache.pkl", "rb") as fh:
        store = pickle.load(fh)
    rows, info = [], {}
    for tm in ("T1", "T2"):
        R = D["fwd"][tm].where(D["U"]["CN-FULL"])
        for pk, pv in cfg["periods"].items():
            tr = evaluate.window(D["idx"], *pv["polarity"])
            te = evaluate.window(D["idx"], *pv["eval"])
            m_tr = ipca.fit(Z, R, [t for t in tr if t in Z], K=5)
            if not m_tr.get("ok"):
                info[f"{tm}:{pk}"] = m_tr
                continue
            fac_inv = ipca.factor_returns(m_tr, Z, R, [t for t in te if t in Z])
            m_te = ipca.fit(Z, R, [t for t in te if t in Z], K=5)
            fac_exp = ipca.factor_returns(m_te, Z, R, [t for t in te if t in Z]) if m_te.get("ok") else None
            info[f"{tm}:{pk}"] = {"train_r2": m_tr["train_total_r2"], "train_dates": m_tr["n_train_dates"],
                                  "test_r2_refit": m_te.get("train_total_r2"), "test_dates": len(fac_inv)}
            for pname in ("static_LS", "static_LO", "dynamic_LS_refLS", "dynamic_LO_refLS", "dynamic_LS_refLO", "dynamic_LO_refLO"):
                key = ("PORT", pname, tm, pk)
                if key not in store:
                    continue
                y = store[key]["net"]["C0"].reindex(te).fillna(0)
                y.index = y.index
                for ver, fac in (("investable", fac_inv), ("explanatory", fac_exp)):
                    if fac is None:
                        continue
                    a = ipca.alpha(y, fac, 252)
                    rows.append({"timing": tm, "period": pk, "portfolio": pname, "group": "F-AB", "benchmark": ver, **a})
            print(tm, pk, info[f"{tm}:{pk}"], flush=True)
    df = pd.DataFrame(rows)
    REP.mkdir(parents=True, exist_ok=True)
    df.to_csv(REP / "CHINA_IPCA_RESULTS.csv", index=False, encoding="utf-8")
    write_json(OUT / "ipca.json", {"generated_at": now_kst_iso(), "fits": info, "characteristics": ["prem", "basis_spot", "ret1", "ret5", "ret20", "range", "oc",
                                                                                                  "logvol", "logamt", "dlogvol", "doi", "const"]})
    print(df.round(3).to_string())


if __name__ == "__main__":
    main()
