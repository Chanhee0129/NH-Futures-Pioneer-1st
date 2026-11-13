"""최소 명목금액의 정수 계약 조합. 증거금·계좌 위험 검사는 집행 모듈의 책임."""
from __future__ import annotations

from math import ceil, floor
from .models import EngineConfig


def choose_quantities(config: EngineConfig, beta: float, ref_naver: float,
                      ref_index: float, naver_price: float, index_price: float) -> dict:
    a, b = config.naver, config.index
    if any(i.multiplier is None or (i.fee_per_contract is None and i.fee_rate is None) or
           (i.tick_size is None and i.tick_rule is None) for i in (a, b)):
        return {"ready": False, "reason": "unverified_instrument_metadata"}
    if beta <= 0:
        return {"ready": False, "reason": "nonpositive_beta"}
    # 기준가격으로 산출한 누적수익률 스프레드와 동일한 계수를 근사한다.
    ratio = beta * a.multiplier * ref_naver / (b.multiplier * ref_index)
    best = None
    for na in range(1, a.max_contracts + 1):
        desired = na * ratio
        lower = max(1, ceil(desired * (1 - config.max_hedge_error) - 1e-12))
        upper = min(b.max_contracts, floor(desired * (1 + config.max_hedge_error) + 1e-12))
        # 같은 주식선물 수량이면 허용 구간의 최소 지수 수량이 최소 명목금액이다.
        for nb in ([lower] if lower <= upper else []):
            effective_beta = nb * b.multiplier * ref_index / (na * a.multiplier * ref_naver)
            hedge_error = abs(effective_beta / beta - 1)
            gross = na * a.multiplier * naver_price + nb * b.multiplier * index_price
            if hedge_error > config.max_hedge_error + 1e-12 or gross > config.max_gross_notional:
                continue
            rank = (gross, hedge_error, na, nb)
            if best is None or rank < best[0]:
                best = (rank, {"ready": True, "naver_quantity": na, "index_quantity": nb,
                    "effective_beta": effective_beta, "hedge_error": hedge_error,
                    "gross_notional": gross, "ideal_quantity_ratio": ratio})
    return best[1] if best else {"ready": False, "reason": "no_feasible_integer_hedge"}
