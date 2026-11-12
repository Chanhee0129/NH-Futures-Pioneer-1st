"""헤지 베타 추정의 단일 정본. 실시간 엔진과 백테스트가 같은 함수를 쓴다.

순수 파이썬(외부 패키지 없음)이며 입력은 같은 길이의 수익률 목록이다.
xs = 헤지 레그(B) 수익률, ys = 주 레그(A) 수익률, 반환 beta는 ys = a + beta * xs의 기울기.
어떤 추정기를 쓸지는 학습 구간에서만 정하고 검증·테스트에서는 고정한다.
"""
from __future__ import annotations

import math
from statistics import mean, median

MIN_SAMPLES = 3
VARIANCE_FLOOR = 1e-16


def _empty(reason, method):
    return {"ready": False, "reason": reason, "beta": None, "r_squared": None,
            "correlation": None, "intercept": None, "method": method}


def _weighted(xs, ys, weights, method):
    total = math.fsum(weights)
    if total <= 0:
        return _empty("zero_weight", method)
    mx = math.fsum(w * x for w, x in zip(weights, xs)) / total
    my = math.fsum(w * y for w, y in zip(weights, ys)) / total
    xx = math.fsum(w * (x - mx) ** 2 for w, x in zip(weights, xs))
    yy = math.fsum(w * (y - my) ** 2 for w, y in zip(weights, ys))
    if min(xx, yy) <= VARIANCE_FLOOR * total:
        return _empty("zero_return_variance", method)
    xy = math.fsum(w * (x - mx) * (y - my) for w, x, y in zip(weights, xs, ys))
    beta = xy / xx
    correlation = max(-1.0, min(1.0, xy / math.sqrt(xx * yy)))
    return {"ready": True, "reason": None, "beta": beta, "r_squared": correlation ** 2,
            "correlation": correlation, "intercept": my - beta * mx, "method": method}


def ols_fit(xs, ys):
    """절편 포함 최소제곱. 기존 엔진의 일별 수익률 회귀와 수치가 같다."""
    if len(xs) != len(ys):
        raise ValueError("두 수익률 목록의 길이가 같아야 합니다.")
    if len(xs) < MIN_SAMPLES:
        return _empty("insufficient_exploratory_samples", "ols")
    mx, my = mean(xs), mean(ys)
    xx = math.fsum((x - mx) ** 2 for x in xs)
    yy = math.fsum((y - my) ** 2 for y in ys)
    if min(xx, yy) <= VARIANCE_FLOOR:
        return _empty("zero_return_variance", "ols")
    xy = math.fsum((x - mx) * (y - my) for x, y in zip(xs, ys))
    beta = xy / xx
    correlation = max(-1.0, min(1.0, xy / math.sqrt(xx * yy)))
    return {"ready": True, "reason": None, "beta": beta, "r_squared": correlation ** 2,
            "correlation": correlation, "intercept": my - beta * mx, "method": "ols"}


def huber_fit(xs, ys, *, k=1.345, iterations=50, tolerance=1e-10):
    """Huber 가중 반복 최소제곱. 잔차 척도는 MAD이며 난수를 쓰지 않아 결과가 고정된다."""
    if len(xs) != len(ys):
        raise ValueError("두 수익률 목록의 길이가 같아야 합니다.")
    start = ols_fit(xs, ys)
    if not start["ready"]:
        return {**start, "method": "huber"}
    beta, intercept, weights = start["beta"], start["intercept"], [1.0] * len(xs)
    for _ in range(iterations):
        residuals = [y - intercept - beta * x for x, y in zip(xs, ys)]
        centre = median(residuals)
        scale = 1.4826 * median(abs(r - centre) for r in residuals)
        if scale <= 1e-15:
            break
        weights = [1.0 if abs(r) <= k * scale else k * scale / abs(r) for r in residuals]
        fit = _weighted(xs, ys, weights, "huber")
        if not fit["ready"]:
            return fit
        moved = abs(fit["beta"] - beta)
        beta, intercept = fit["beta"], fit["intercept"]
        if moved <= tolerance:
            break
    fit = _weighted(xs, ys, weights, "huber")
    if fit["ready"]:
        fit["downweighted_share"] = sum(1 for w in weights if w < 1.0) / len(weights)
    return fit


def ewma_fit(xs, ys, *, halflife):
    """지수 가중 최소제곱. 목록의 마지막 표본이 가장 최근이며 가중치 1을 받는다."""
    if len(xs) != len(ys):
        raise ValueError("두 수익률 목록의 길이가 같아야 합니다.")
    if not isinstance(halflife, (int, float)) or isinstance(halflife, bool) or halflife <= 0:
        raise ValueError("halflife는 양수여야 합니다.")
    if len(xs) < MIN_SAMPLES:
        return _empty("insufficient_exploratory_samples", "ewma")
    decay = 0.5 ** (1.0 / halflife)
    n = len(xs)
    return _weighted(xs, ys, [decay ** (n - 1 - i) for i in range(n)], "ewma")


def simple_returns(prices):
    """연속한 양의 가격에서 단순수익률을 만든다. 0 이하 가격이 있으면 거부한다."""
    if any(not isinstance(p, (int, float)) or isinstance(p, bool) or not math.isfinite(p) or p <= 0 for p in prices):
        raise ValueError("양의 유한한 가격이 필요합니다.")
    return [after / before - 1 for before, after in zip(prices, prices[1:])]
