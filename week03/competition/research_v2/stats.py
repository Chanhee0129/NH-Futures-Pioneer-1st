"""Numerical building blocks written with numpy only (no scikit-learn / hmmlearn in this environment):
L2 logistic regression, classification metrics, purged day splits, trading-day bootstrap, 2-state Gaussian HMM.
"""
from math import sqrt

import numpy as np


# ---- logistic regression ---------------------------------------------------------------
class Logit:
    """L2-regularised logistic regression fitted by Newton steps. Standardisation uses the training set only."""

    def __init__(self, l2=1.0, iterations=50):
        self.l2, self.iterations = float(l2), iterations
        self.mean = self.scale = self.coef = None
        self.intercept = 0.0

    def fit(self, x, y, weight=None):
        x = np.asarray(x, dtype=float)
        y = np.asarray(y, dtype=float)
        w = np.ones(len(y)) if weight is None else np.asarray(weight, dtype=float)
        w = w / w.mean()
        self.mean = x.mean(axis=0)
        self.scale = x.std(axis=0)
        self.scale[self.scale == 0] = 1.0
        z = np.hstack([np.ones((len(x), 1)), (x - self.mean) / self.scale])
        beta = np.zeros(z.shape[1])
        penalty = np.eye(z.shape[1]) * self.l2
        penalty[0, 0] = 0.0                                   # the intercept is not penalised
        for _ in range(self.iterations):
            p = 1 / (1 + np.exp(-np.clip(z @ beta, -30, 30)))
            gradient = z.T @ (w * (p - y)) + penalty @ beta
            hessian = (z * (w * p * (1 - p))[:, None]).T @ z + penalty + np.eye(z.shape[1]) * 1e-9
            step = np.linalg.solve(hessian, gradient)
            beta = beta - step
            if np.max(np.abs(step)) < 1e-8:
                break
        self.intercept, self.coef = float(beta[0]), beta[1:]
        return self

    def predict(self, x):
        z = (np.asarray(x, dtype=float) - self.mean) / self.scale
        return 1 / (1 + np.exp(-np.clip(self.intercept + z @ self.coef, -30, 30)))


# ---- classification metrics ------------------------------------------------------------
def classification(y, p, threshold=0.5):
    y = np.asarray(y, dtype=int)
    p = np.asarray(p, dtype=float)
    n = len(y)
    if n == 0:
        return {'n': 0}
    pred = (p >= threshold).astype(int)
    tp = int(((pred == 1) & (y == 1)).sum())
    tn = int(((pred == 0) & (y == 0)).sum())
    fp = int(((pred == 1) & (y == 0)).sum())
    fn = int(((pred == 0) & (y == 1)).sum())
    tpr = tp / (tp + fn) if tp + fn else None
    tnr = tn / (tn + fp) if tn + fp else None
    base = y.mean()
    brier = float(np.mean((p - y) ** 2))
    brier_half = float(np.mean((0.5 - y) ** 2))
    return {'n': n, 'base_rate_up': round(float(base), 4), 'accuracy': round((tp + tn) / n, 4),
            'balanced_accuracy': round((tpr + tnr) / 2, 4) if tpr is not None and tnr is not None else None,
            'precision_up': round(tp / (tp + fp), 4) if tp + fp else None,
            'precision_down': round(tn / (tn + fn), 4) if tn + fn else None,
            'brier': round(brier, 5), 'brier_of_constant_0.5': round(brier_half, 5),
            'brier_skill_vs_0.5': round(1 - brier / brier_half, 5) if brier_half else None}


# ---- walk-forward splits with purge and embargo ----------------------------------------
def walk_forward_days(days, min_train, embargo_days=0):
    """[(train days, test day)] in date order; `embargo_days` days immediately before the test day are dropped."""
    days = sorted(days)
    out = []
    for k in range(min_train, len(days)):
        train = days[:max(0, k - embargo_days)]
        if train:
            out.append((train, days[k]))
    return out


def purged_kfold_days(days, folds, embargo_days=1):
    """Day-block K-fold for hyper-parameter choice inside a training set.

    Training days adjacent to the validation block (within `embargo_days` on either side) are purged,
    so overlapping labels and serially correlated features cannot leak across the fold boundary.
    """
    days = sorted(days)
    n = len(days)
    folds = min(folds, n)
    if folds < 2:
        return []
    bounds = [round(i * n / folds) for i in range(folds + 1)]
    out = []
    for f in range(folds):
        lo, hi = bounds[f], bounds[f + 1]
        if lo == hi:
            continue
        validation = days[lo:hi]
        train = [d for i, d in enumerate(days) if i < lo - embargo_days or i >= hi + embargo_days]
        if train:
            out.append((train, validation))
    return out


def purge_overlapping(samples, test_start, embargo=None):
    """Drop training samples whose label interval reaches into the test period (label_end + embargo >= test_start)."""
    kept, dropped = [], 0
    for s in samples:
        end = s['label_end'] if embargo is None else s['label_end'] + embargo
        if end >= test_start:
            dropped += 1
        else:
            kept.append(s)
    return kept, dropped


# ---- trading-day bootstrap --------------------------------------------------------------
def day_bootstrap(values_by_day, statistic, *, reps=5000, seed=20261112):
    """Percentile 95% interval of `statistic(list of per-day values)` resampling whole trading days."""
    days = sorted(values_by_day)
    if len(days) < 2:
        return None
    rng = np.random.default_rng(seed)
    data = [values_by_day[d] for d in days]
    draws = []
    for _ in range(reps):
        pick = rng.integers(0, len(days), len(days))
        value = statistic([data[i] for i in pick])
        if value is not None:
            draws.append(value)
    if not draws:
        return None
    lo, hi = np.percentile(draws, [2.5, 97.5])
    return [round(float(lo), 3), round(float(hi), 3)]


def total(day_lists):
    return float(sum(sum(v) for v in day_lists))


def per_trade(day_lists):
    flat = [x for v in day_lists for x in v]
    return float(np.mean(flat)) if flat else None


def max_drawdown(nets):
    equity = peak = drawdown = 0.0
    for x in nets:
        equity += x
        peak = max(peak, equity)
        drawdown = max(drawdown, peak - equity)
    return round(drawdown, 2)


# ---- 2-state Gaussian HMM (diagonal covariance) -----------------------------------------
class GaussianHMM:
    """Baum-Welch on several sequences (one per trading day); `filter` gives causal state probabilities."""

    def __init__(self, states=2, iterations=30, seed=7):
        self.k, self.iterations, self.seed = states, iterations, seed

    def _emission(self, x):
        diff = x[:, None, :] - self.mu[None, :, :]
        log_p = -0.5 * (np.log(2 * np.pi * self.var)[None, :, :] + diff ** 2 / self.var[None, :, :]).sum(axis=2)
        return log_p

    def fit(self, sequences):
        x_all = np.vstack(sequences)
        d = x_all.shape[1]
        order = np.argsort(x_all[:, 0])                       # initialise by the first feature's quantiles
        chunks = np.array_split(order, self.k)
        self.mu = np.array([x_all[c].mean(axis=0) for c in chunks])
        self.var = np.array([x_all[c].var(axis=0) + 1e-6 for c in chunks])
        self.start = np.full(self.k, 1 / self.k)
        self.trans = np.full((self.k, self.k), 0.1 / max(self.k - 1, 1))
        np.fill_diagonal(self.trans, 0.9)
        self.loglik = None
        for _ in range(self.iterations):
            gamma_sum = np.zeros(self.k)
            xi_sum = np.zeros((self.k, self.k))
            start_sum = np.zeros(self.k)
            mean_sum = np.zeros((self.k, d))
            square_sum = np.zeros((self.k, d))
            loglik = 0.0
            for x in sequences:
                b = np.exp(self._emission(x))
                n = len(x)
                alpha = np.zeros((n, self.k))
                scale = np.zeros(n)
                alpha[0] = self.start * b[0]
                scale[0] = alpha[0].sum() or 1e-300
                alpha[0] /= scale[0]
                for t in range(1, n):
                    alpha[t] = (alpha[t - 1] @ self.trans) * b[t]
                    scale[t] = alpha[t].sum() or 1e-300
                    alpha[t] /= scale[t]
                beta = np.ones((n, self.k))
                for t in range(n - 2, -1, -1):
                    beta[t] = (self.trans @ (b[t + 1] * beta[t + 1])) / scale[t + 1]
                gamma = alpha * beta
                gamma /= gamma.sum(axis=1, keepdims=True)
                for t in range(n - 1):
                    xi = alpha[t][:, None] * self.trans * (b[t + 1] * beta[t + 1])[None, :] / scale[t + 1]
                    xi_sum += xi
                gamma_sum += gamma.sum(axis=0)
                start_sum += gamma[0]
                mean_sum += gamma.T @ x
                square_sum += gamma.T @ (x ** 2)
                loglik += np.log(scale).sum()
            self.start = start_sum / start_sum.sum()
            self.trans = xi_sum / xi_sum.sum(axis=1, keepdims=True)
            self.mu = mean_sum / gamma_sum[:, None]
            self.var = np.maximum(square_sum / gamma_sum[:, None] - self.mu ** 2, 1e-6)
            if self.loglik is not None and abs(loglik - self.loglik) < 1e-4 * abs(self.loglik):
                self.loglik = loglik
                break
            self.loglik = loglik
        return self

    def filter(self, x):
        """P(state_t | x_1..x_t): forward recursion only, so row t never uses observations after t."""
        b = np.exp(self._emission(x))
        out = np.zeros((len(x), self.k))
        alpha = self.start * b[0]
        alpha /= alpha.sum() or 1e-300
        out[0] = alpha
        for t in range(1, len(x)):
            alpha = (alpha @ self.trans) * b[t]
            alpha /= alpha.sum() or 1e-300
            out[t] = alpha
        return out


def mean_ci(values):
    n = len(values)
    if n == 0:
        return None, None
    mean = float(np.mean(values))
    if n < 2:
        return round(mean, 3), None
    se = float(np.std(values, ddof=1)) / sqrt(n)
    return round(mean, 3), [round(mean - 1.96 * se, 3), round(mean + 1.96 * se, 3)]
