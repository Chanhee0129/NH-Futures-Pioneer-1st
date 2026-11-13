"""미래 관측값을 포함하지 않는 회귀·스프레드 계산."""
from __future__ import annotations

from statistics import mean, stdev
from .models import PairSnapshot


def beta_fit(history: list[PairSnapshot], window: int, bar_seconds: int) -> dict:
    pairs = []
    for before, after in zip(history, history[1:]):
        a, b = before.naver.bar_end, after.naver.bar_end
        # 야간·누락 구간을 1분 수익률로 취급하지 않는다.
        if a.date() != b.date() or (b - a).total_seconds() != bar_seconds:
            continue
        if min(before.naver.volume, before.index.volume, after.naver.volume, after.index.volume) <= 0:
            continue
        pairs.append((after.index.close / before.index.close - 1,
                      after.naver.close / before.naver.close - 1, b))
    if len(pairs) < window:
        return {"ready": False, "reason": "insufficient_beta_samples", "samples": len(pairs), "required": window}
    chosen = pairs[-window:]
    xs, ys = [p[0] for p in chosen], [p[1] for p in chosen]
    mx, my = mean(xs), mean(ys)
    xx = sum((x - mx) ** 2 for x in xs)
    yy = sum((y - my) ** 2 for y in ys)
    if xx <= 1e-16 or yy <= 1e-16:
        return {"ready": False, "reason": "zero_return_variance", "samples": len(chosen)}
    xy = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
    beta = xy / xx
    return {"ready": True, "beta": beta, "intercept": my - beta * mx,
            "r_squared": min(1.0, max(0.0, xy * xy / (xx * yy))),
            "samples": len(chosen), "first_return_end": chosen[0][2].isoformat(),
            "last_return_end": chosen[-1][2].isoformat()}


def spread_value(naver_price: float, index_price: float, beta: float,
                 ref_naver: float, ref_index: float) -> float:
    # 소수 수익률 단위. 0.008 = 0.8%포인트.
    return naver_price / ref_naver - 1 - beta * (index_price / ref_index - 1)


def describe(values: list[float]) -> tuple[float, float]:
    if len(values) < 2:
        raise ValueError("평균·표본 표준편차에는 2개 이상의 값이 필요합니다.")
    return mean(values), stdev(values)
