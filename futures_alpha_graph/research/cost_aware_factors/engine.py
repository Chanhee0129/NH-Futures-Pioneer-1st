"""Cost-aware factors — scoring, normalisation, policies, timings and costs (one engine for every factor set).

All matrices are (sessions x series). A position decided at the close of D is held for one session according to
the timing (E0 same day diagnostic, E1 D+1 close, E2 D+1 open -> D+2 open, E3 D+1 close -> D+2 close).
Costs: sum |w_t - w_t-1| x cost_side (held positions pay nothing) + 2 |w_t| cost on the main-contract roll day.
"""
from __future__ import annotations

import pickle

import numpy as np
import pandas as pd

from futures_alpha_graph.factors import paper_factors
from futures_alpha_graph.research.cost_aware_factors import cdsl
from futures_alpha_graph.settings import ARTIFACTS

OUT = ARTIFACTS / "cost_aware_factors"
PPY = 252
HORIZONS = [1, 3, 5, 10, 20]
POLICIES = ["P0", "P1_5", "P1_10", "P1_20", "P2", "P3", "P4"]
TIMINGS = ["E0", "E1", "E2", "E3"]
COSTS = ["C0", "C1", "C2", "C3", "C4"]
TS_GROUPS = {"A", "B", "C"}
NH_ONLY = {"cl", "op", "hi", "lo", "px", "vol", "oi", "ret", "cl2", "dte", "term", "yld", "ktb3y", "ktb10y", "rng"}
SNAPSHOT = {"spot", "basis", "prem", "carry", "kospi", "vkospi", "usdkrw"}
PUBLIC = {"us3m", "us2y", "us10y", "vix", "dxy", "bok", "krwrate"}


class Data:
    def __init__(self):
        with open(OUT / "features.pkl", "rb") as fh:
            d = pickle.load(fh)
        self.__dict__.update(d)
        self.dates = self.idx.tz_localize(None)
        self.ev = cdsl.Evaluator(self.frames, self.idx)
        R = self.R.fillna(0.0)
        Roo = self.Roo.fillna(0.0)
        self.fwd = {"E0": R, "E1": R.shift(-1), "E2": Roo.shift(-2), "E3": R.shift(-2)}
        self.fwd = {k: np.expm1(v.fillna(0.0)) for k, v in self.fwd.items()}
        self.logfwd = {"E1": R, "E2": Roo, "E3": R}
        self.vol60 = (self.R.rolling(60, min_periods=40).std() * np.sqrt(PPY))
        self.cost["C0"] = self.cost["C1"] * 0
        for k in COSTS:
            self.cost[k] = self.cost[k].ffill().fillna(self.cost[k].stack().median() if k != "C0" else 0.0)

    def group_cols(self, g):
        return self.meta["groups"][g]

    def score(self, expr: str, g: str, frames=None, idx=None) -> pd.DataFrame:
        ev = self.ev if frames is None else cdsl.Evaluator(frames, idx)
        cols = self.group_cols(g)
        out = {}
        for c in cols:
            if frames is not None and c not in frames:
                continue
            out[c] = ev.eval(parse(paper_factors.instantiate(expr, c)))
        return pd.DataFrame(out, index=self.idx if idx is None else idx)


def parse(expr: str):
    return cdsl.parse(expr, max_nodes=200, max_depth=14, max_chars=2000)


def accessors_of(expr: str) -> set:
    import ast
    t = ast.parse(expr, mode="eval")
    return {n.func.id for n in ast.walk(t) if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)
            and (n.func.id in cdsl.ACCESSORS or n.func.id == "cumret")}


def timing_of(expr: str) -> str:
    return "E3" if "amt" in accessors_of(expr) else "E2"


def nh_class(expr: str) -> str:
    acc = accessors_of(expr) - {"cumret"}
    if "amt" in acc:
        return "NOT_NH (amt only from data.go.kr D+1 13:00)"
    if acc & PUBLIC:
        return "NH_PLUS_PUBLIC (FRED/BOK) " + ("+ SNAPSHOT" if acc & SNAPSHOT else "")
    if acc & SNAPSHOT:
        return "NH_PLUS_SNAPSHOT (spot/index level after close)"
    return "NH_ONLY"


# ------------------------------------------------------------------------------------------------ normalisation
def ts_z(s: pd.DataFrame) -> pd.DataFrame:
    m = s.rolling(250, min_periods=120).mean()
    sd = s.rolling(250, min_periods=120).std()
    return ((s - m) / sd.where(sd > 1e-12)).clip(-3, 3)


def cs_z(s: pd.DataFrame, E: pd.DataFrame) -> pd.DataFrame:
    v = s.where(E)
    z = v.sub(v.mean(axis=1), axis=0).div(v.std(axis=1).where(lambda x: x > 1e-12), axis=0)
    return z.clip(-3, 3)


def snap_h(h) -> int:
    try:
        h = float(h)
    except (TypeError, ValueError):
        return 5
    return min(HORIZONS, key=lambda x: (abs(x - h), x))


def fwd_h(D: Data, timing: str, h: int) -> pd.DataFrame:
    """h-session forward log return earned by a position decided at D (entry per timing)."""
    base = D.logfwd["E3" if timing == "E3" else ("E1" if timing == "E1" else "E2")].fillna(0.0)
    off = 1 if timing == "E1" else 2
    s = base.rolling(h, min_periods=1).sum()
    return s.shift(-(off + h - 1))


# ------------------------------------------------------------------------------------------------ IC
def ic_stats(z: pd.DataFrame, fw: pd.DataFrame, E: pd.DataFrame, rows, g: str) -> dict:
    fw, E = fw.reindex(columns=z.columns), E.reindex(columns=z.columns).fillna(False)
    zz, ff = z.where(E).loc[rows], fw.where(E).loc[rows]
    ok = zz.notna() & ff.notna()
    if ok.sum().sum() < 60:
        return {"ic": None, "rank_ic": None, "icir": None, "hit": None, "n": int(ok.sum().sum())}
    if g in TS_GROUPS:
        a, b = zz[ok].stack(), ff[ok].stack()
        ic = float(np.corrcoef(a, b)[0, 1])
        ric = float(pd.Series(a.to_numpy()).rank().corr(pd.Series(b.to_numpy()).rank()))
        yrs = pd.DataFrame({"a": a, "b": b, "y": [d.year for d in a.index.get_level_values(0)]})
        per = yrs.groupby("y").apply(lambda q: q.a.corr(q.b) if len(q) > 30 else np.nan).dropna()
        icir = float(per.mean() / per.std()) if len(per) > 1 and per.std() > 0 else None
        hit = float((np.sign(a) == np.sign(b)).mean())
        return {"ic": ic, "rank_ic": ric, "icir": icir, "hit": hit, "n": int(ok.sum().sum()), "pos_share": float((per > 0).mean()) if len(per) else None}
    keep = ok.sum(axis=1) >= 20
    zr, fr = zz[keep].rank(axis=1), ff[keep].where(ok[keep]).rank(axis=1)
    ric = zr.corrwith(fr, axis=1).dropna()
    pic = zz[keep].corrwith(ff[keep].where(ok[keep]), axis=1).dropna()
    dm = ff.where(ok).sub(ff.where(ok).mean(axis=1), axis=0)
    za, fb = zz.where(ok).stack(), dm.stack()
    j = pd.concat([za, fb], axis=1, join="inner").dropna()
    hit = float((np.sign(j.iloc[:, 0]) == np.sign(j.iloc[:, 1])).mean()) if len(j) else None
    return {"ic": float(pic.mean()) if len(pic) else None, "rank_ic": float(ric.mean()) if len(ric) else None,
            "icir": float(ric.mean() / ric.std()) if len(ric) > 2 and ric.std() > 0 else None, "hit": hit,
            "n": int(len(ric)), "pos_share": float((ric > 0).mean()) if len(ric) else None}


# ------------------------------------------------------------------------------------------------ policies
def ts_positions(s: np.ndarray, policy: str, er: np.ndarray | None = None, c: np.ndarray | None = None) -> np.ndarray:
    T, N = s.shape
    P = np.zeros((T, N))
    sgn = np.sign(np.nan_to_num(s))
    if policy == "P0":
        return sgn
    if policy.startswith("P1"):
        k = int(policy.split("_")[1])
        cur = np.zeros(N)
        for t in range(T):
            if t % k == 0:
                cur = sgn[t]
            P[t] = cur
        return P
    if policy == "P4":
        x = np.nan_to_num(s)
        return np.where(x > 1, 1.0, np.where(x < -1, -1.0, 0.0))
    cur = np.zeros(N)
    for t in range(T):
        x = np.nan_to_num(s[t])
        if policy == "P2":
            enter = np.where(x > 1, 1.0, np.where(x < -1, -1.0, 0.0))
            keep = (cur != 0) & (np.sign(x) == cur) & (np.abs(x) >= 0.25)
        else:  # P3
            e = np.nan_to_num(er[t])
            cc = np.nan_to_num(c[t])
            enter = np.where(e > 2 * cc, 1.0, np.where(e < -2 * cc, -1.0, 0.0))
            keep = (cur != 0) & (np.sign(e) == cur) & (np.abs(e) >= cc)
        cur = np.where(enter != 0, enter, np.where(keep, cur, 0.0))
        P[t] = cur
    return P


def cs_weights(s: np.ndarray, valid: np.ndarray, policy: str, er=None, c=None, min_n: int = 20) -> np.ndarray:
    T, N = s.shape
    W = np.zeros((T, N))
    curL, curS = np.zeros(N, bool), np.zeros(N, bool)
    k_reb = int(policy.split("_")[1]) if policy.startswith("P1") else 1
    for t in range(T):
        ok = valid[t] & np.isfinite(s[t])
        n = int(ok.sum())
        if n < min_n:
            curL[:], curS[:] = False, False
            continue
        idx = np.where(ok)[0]
        o = idx[np.argsort(s[t, idx], kind="mergesort")]
        k10, k25 = max(1, int(0.10 * n)), max(1, int(0.25 * n))
        top10, bot10 = np.zeros(N, bool), np.zeros(N, bool)
        top10[o[-k10:]], bot10[o[:k10]] = True, True
        top25, bot25 = np.zeros(N, bool), np.zeros(N, bool)
        top25[o[-k25:]], bot25[o[:k25]] = True, True
        if policy == "P0" or (policy.startswith("P1") and t % k_reb == 0):
            curL, curS = top10, bot10
        elif policy.startswith("P1"):
            curL, curS = curL & ok, curS & ok
        elif policy == "P2":
            curL = top10 | (curL & top25)
            curS = (bot10 | (curS & bot25)) & ~curL
        elif policy == "P3":
            e, cc = np.nan_to_num(er[t]), np.nan_to_num(c[t])
            curL = (top10 & (e > 2 * cc)) | (curL & top25 & (e > cc))
            curS = ((bot10 & (e < -2 * cc)) | (curS & bot25 & (e < -cc))) & ~curL
        nl, ns = curL.sum(), curS.sum()
        if nl:
            W[t, curL] = 0.5 / nl
        if ns:
            W[t, curS] = -0.5 / ns
    return W


def size_ts(P: np.ndarray, vol: np.ndarray, valid: np.ndarray) -> np.ndarray:
    P = np.where(valid, P, 0.0)
    lev = np.minimum(0.10 / np.where(np.isfinite(vol) & (vol > 0), vol, np.inf), 4.0)
    n = valid.sum(axis=1, keepdims=True)
    return np.where(n > 0, P * lev / np.maximum(n, 1), 0.0)


def positions(D: Data, g: str, s: pd.DataFrame, policy: str, beta: float | None = None, h: int = 5,
              ts_signal: pd.DataFrame | None = None) -> pd.DataFrame:
    cols = s.columns
    E = D.elig[g].reindex(columns=cols).fillna(False).to_numpy(bool)
    c3 = D.cost["C3"].reindex(columns=cols).to_numpy(float)
    er = None if beta is None else s.to_numpy(float) * beta
    cc = c3   # P3 compares the expected h-session return with the per-side cost
    if g in TS_GROUPS:
        P = ts_positions(s.to_numpy(float), policy, er, cc)
        W = size_ts(P, D.vol60.reindex(columns=cols).to_numpy(float), E & np.isfinite(s.to_numpy(float)))
    elif policy == "P4":
        # single stocks, P4: own-history (time-series) z of the raw factor, three-state, vol-scaled like the TS classes
        x = (ts_signal if ts_signal is not None else s).reindex(columns=cols)
        P = ts_positions(x.to_numpy(float), "P4")
        W = size_ts(P, D.vol60.reindex(columns=cols).to_numpy(float), E & np.isfinite(x.to_numpy(float)))
    else:
        W = cs_weights(s.to_numpy(float), E, policy, er, cc)
    return pd.DataFrame(W, index=s.index, columns=cols)


def pnl(D: Data, W: pd.DataFrame, timing: str) -> dict:
    """Daily gross return, turnover, roll exposure and per-cost net returns."""
    cols = W.columns
    f = D.fwd[timing].reindex(columns=cols).fillna(0.0)
    gross = (W * f).sum(axis=1)
    dW = W.diff().abs()
    dW.iloc[0] = W.iloc[0].abs()
    rollx = 2 * W.abs() * D.roll.reindex(columns=cols).astype(float).shift(-1).fillna(0.0)
    out = {"gross": gross, "turnover": dW.sum(axis=1), "gross_exposure": W.abs().sum(axis=1)}
    for k in COSTS:
        c = D.cost[k].reindex(columns=cols)
        out[k] = gross - (dW * c).sum(axis=1) - (rollx * c).sum(axis=1)
    out["cost_units"] = (dW * D.cost["C3"].reindex(columns=cols)).sum(axis=1) + (rollx * D.cost["C3"].reindex(columns=cols)).sum(axis=1)
    out["trade_units"] = dW.sum(axis=1) + rollx.sum(axis=1)
    out["pnl_by_instrument"] = (W * f).sum(axis=0)
    return out


def perf(r: pd.Series) -> dict:
    r = r.dropna()
    if len(r) < 40 or r.std() == 0:
        return {"n": int(len(r)), "sharpe": 0.0 if len(r) >= 40 else None, "ann_return": float(r.mean() * PPY) if len(r) else None,
                "ann_vol": 0.0, "mdd": 0.0, "sortino": None, "calmar": None, "profit_factor": None}
    eq = (1 + r.clip(lower=-0.99)).cumprod()
    mdd = float((eq / eq.cummax() - 1).min())
    dn = r[r < 0].std()
    ann = float(r.mean() * PPY)
    return {"n": int(len(r)), "sharpe": float(r.mean() / r.std() * np.sqrt(PPY)), "ann_return": ann,
            "ann_vol": float(r.std() * np.sqrt(PPY)), "mdd": mdd, "sortino": float(r.mean() / dn * np.sqrt(PPY)) if dn and dn > 0 else None,
            "calmar": float(ann / abs(mdd)) if mdd < 0 else None,
            "profit_factor": float(r[r > 0].sum() / -r[r < 0].sum()) if (r < 0).any() else None}


def nw_t(r: pd.Series, lags: int = 10) -> float | None:
    r = r.dropna().to_numpy()
    n = len(r)
    if n < 60 or r.std() == 0:
        return None
    e = r - r.mean()
    v = (e @ e) / n
    for L in range(1, lags + 1):
        v += 2 * (1 - L / (lags + 1)) * (e[L:] @ e[:-L]) / n
    return float(r.mean() / np.sqrt(v / n)) if v > 0 else None
