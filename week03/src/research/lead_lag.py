"""Exploratory temporal association; never a proof of structural causality."""
import numpy as np
from ..common import stamp


def correlation(x, y):
    x, y = np.asarray(x, dtype=float), np.asarray(y, dtype=float)
    valid = np.isfinite(x)&np.isfinite(y)
    x,y=x[valid],y[valid]
    return float(np.corrcoef(x,y)[0,1]) if len(x)>=3 and np.std(x)>1e-12 and np.std(y)>1e-12 else None


def granger(rows, config):
    p = config["research_peco"]
    if (len(rows) < p["minimum_rows"] or
        len({r["event_id"] for r in rows}) < p["minimum_independent_events"] or
        any(r["data_kind"] == "SYNTHETIC" for r in rows)):
        return {"status":"BLOCKED_INDEPENDENT_HISTORY_INSUFFICIENT", "causal_proof":False}
    from statsmodels.tsa.stattools import adfuller, grangercausalitytests
    # Never concatenate separate events or silently close gaps into an artificial lag.
    groups = {}
    for row in rows:
        groups.setdefault(row["event_id"], []).append(row)
    output = []
    for event, group in groups.items():
        if len(group) < p["minimum_rows"]:
            continue
        gaps = np.diff([stamp(r["at"]).timestamp() for r in group])
        if not len(gaps) or not np.allclose(gaps, gaps[0]) or gaps[0] <= 0:
            output.append({"event":event,"status":"BLOCKED_IRREGULAR_TIME_GRID"})
            continue
        a = np.array([[r["oil_return"],r["shock_S"]] for r in group])
        try:
            if not np.isfinite(a).all():
                raise ValueError("nonfinite")
            adf = [float(adfuller(a[:,i], autolag="AIC")[1]) for i in range(2)]
            transformed = []
            for i,pvalue in enumerate(adf):
                transformed.append(np.diff(a[:,i]) if pvalue>.05 else a[1:,i])
            a = np.column_stack(transformed)
            if any(adfuller(a[:,i],autolag="AIC")[1]>.05 for i in range(2)):
                output.append({"event":event,"status":"BLOCKED_STATIONARITY_UNRESOLVED"})
                continue
            for direction, data in (("POLITICAL_TO_OIL",a),("OIL_TO_POLITICAL",a[:,::-1])):
                tests = grangercausalitytests(data, maxlag=p["granger_lags"], verbose=False)
                for lag,result in tests.items():
                    output.append({"event":event, "direction":direction, "lag":lag,
                                   "p_raw":float(result[0]["ssr_ftest"][1]), "adf_p":adf})
        except (ValueError, np.linalg.LinAlgError):
            output.append({"event":event,"status":"BLOCKED_DEGENERATE_SERIES"})
    tests = [r for r in output if "p_raw" in r]
    for r in tests:
        r["p_bonferroni"] = min(1,r["p_raw"]*len(tests))
    return {"status":"EXPLORATORY" if tests else "BLOCKED_INSUFFICIENT_REGULAR_EVENT_HISTORY",
            "causal_proof":False, "tests":output}


def hac_regression(rows, config):
    p = config["research_peco"]
    if len(rows)<p["minimum_rows"] or len({r["event_id"] for r in rows})<p["minimum_independent_events"] or any(r["data_kind"]=="SYNTHETIC" for r in rows):
        return {"status":"BLOCKED_INDEPENDENT_HISTORY_INSUFFICIENT"}
    import statsmodels.api as sm
    x=np.array([[1,r["shock_S"],r["shock_H"]] for r in rows],dtype=float)
    y=np.array([r["forward_return"] for r in rows])
    if not np.isfinite(x).all() or np.linalg.matrix_rank(x)<3 or np.linalg.cond(x)>1e6:
        return {"status":"BLOCKED_COLLINEARITY"}
    fit=sm.OLS(y,x).fit(cov_type="HAC",cov_kwds={"maxlags":max(1,rows[0]["horizon_minutes"])})
    return {"status":"EXPLORATORY_HAC_NOT_CAUSAL", "coefficients":fit.params.tolist(),
            "hac_standard_errors":fit.bse.tolist(), "p_values":fit.pvalues.tolist(),
            "condition_number":float(np.linalg.cond(x)),
            "warning":"HAC mitigates overlap; it does not create independent elections."}
