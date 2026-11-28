"""Probabilistic and Deflated Sharpe Ratio (Bailey & López de Prado, 2014, JPM 40(5), Eq. 1-2).

All Sharpe inputs are per-period (daily here), not annualised. Kurtosis is raw (3 for normal).
"""
from __future__ import annotations

import math

import numpy as np
from scipy.stats import norm

EULER_GAMMA = 0.5772156649015329


def expected_max_sr(var_sr: float, n_trials: float) -> float:
    """SR0 = sqrt(V[SR]) * ((1-g) * Z^-1(1 - 1/N) + g * Z^-1(1 - 1/(N e)))."""
    if n_trials <= 1 or var_sr <= 0:
        return 0.0
    return math.sqrt(var_sr) * ((1 - EULER_GAMMA) * norm.ppf(1 - 1 / n_trials)
                                + EULER_GAMMA * norm.ppf(1 - 1 / (n_trials * math.e)))


def psr(sr: float, sr0: float, t: int, skew: float, kurt: float) -> float:
    if t < 3:
        return float("nan")
    denom = 1 - skew * sr + (kurt - 1) / 4 * sr * sr
    if denom <= 0:
        return float("nan")
    return float(norm.cdf((sr - sr0) * math.sqrt(t - 1) / math.sqrt(denom)))


def effective_trials(m: int, avg_corr: float) -> float:
    """Appendix A.3 approximation N = rho + (1 - rho) * M."""
    avg_corr = min(max(avg_corr, 0.0), 1.0)
    return avg_corr + (1 - avg_corr) * m


def deflated(sr: float, t: int, skew: float, kurt: float, trial_srs: list[float], avg_corr: float | None = None) -> dict:
    trial_srs = [x for x in trial_srs if x is not None and np.isfinite(x)]
    m = len(trial_srs)
    n_eff = effective_trials(m, avg_corr) if avg_corr is not None else m
    var = float(np.var(trial_srs, ddof=1)) if m > 1 else 0.0
    sr0 = expected_max_sr(var, n_eff)
    return {"sr_daily": sr, "sr0_daily": sr0, "n_trials": m, "n_effective": n_eff, "var_trial_sr": var,
            "psr_vs_0": psr(sr, 0.0, t, skew, kurt), "dsr": psr(sr, sr0, t, skew, kurt), "t_days": t}
