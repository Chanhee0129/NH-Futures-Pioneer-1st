"""LLM Quant Researcher: asks Claude for spread-factor hypotheses in the constrained
DSL. The model sees TRAIN-window statistics only and returns text; nothing it
returns is executed. Every proposal goes through factor_dsl + factor_validator.

Reuses the existing Claude transport (week04/llm_decision/anthropic_provider.py).
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
import sys

import numpy as np

from . import DSL_VERSION, factor_dsl as dsl
from .factor_validator import CATEGORIES, HORIZONS, forward_change

WEEK04 = Path(__file__).resolve().parents[1]
KST = timezone(timedelta(hours=9))

# Human-written reference factors, one per required category. They are NOT LLM output:
# generation_model is "seed_library". They anchor the comparison and the duplicate check.
SEED_LIBRARY = (
    ("seed_spread_z60", "spread_zscore", "rolling_zscore(spread, 60)", -1, 30,
     "60분 평균 대비 벌어진 스프레드는 되돌아온다.", "추세장·구조적 재평가 구간에서는 되돌림 없이 확대된다."),
    ("seed_relmom_10", "relative_momentum", "rolling_zscore(delta(spread, 10), 60)", 1, 10,
     "최근 10분 상대 강세는 단기적으로 이어진다.", "호가단위 왕복(bid-ask bounce)이 지배하면 반전된다."),
    ("seed_relvol_shock", "relative_volume_shock",
     "rolling_zscore(log(rolling_sum(a_volume, 5) / rolling_sum(b_volume, 5)), 60) * sign(delta(spread, 5))", 1, 10,
     "A 레그 거래량이 상대적으로 급증한 방향의 스프레드 이동은 정보성이라 지속된다.", "프로그램 차익거래 등 양쪽 동시 거래량 급증에서는 무의미하다."),
    ("seed_vol_ratio", "volatility_ratio",
     "log(rolling_std(log_return(a_close, 1), 30) / rolling_std(log_return(b_close, 1), 30)) * sign(rolling_zscore(spread, 60))", -1, 30,
     "A의 상대 변동성이 큰 구간의 스프레드 이탈은 과잉반응이라 되돌린다.", "개별 종목 뉴스로 변동성이 커진 경우에는 이탈이 지속된다."),
    ("seed_beta_stability", "beta_stability",
     "(rolling_beta(log_return(a_close, 1), log_return(b_close, 1), 60) - rolling_beta(log_return(a_close, 1), log_return(b_close, 1), 20)) * rolling_zscore(spread, 60)", -1, 30,
     "단기 베타가 장기 베타에서 벗어나지 않은(관계가 안정적인) 구간의 이탈만 평균회귀한다.", "1분 수익률 베타는 호가단위 잡음에 민감하다."),
    ("seed_mr_speed", "mean_reversion_speed",
     "rolling_corr(delta(spread, 1), lag(spread, 1) - rolling_mean(lag(spread, 1), 30), 60) * rolling_zscore(spread, 30)", 1, 20,
     "최근 스프레드 변화가 이탈과 음의 상관(빠른 회귀)일수록 현재 이탈의 반대 방향으로 움직인다.", "회귀 속도 추정 구간이 짧아 잡음이 크다."),
    ("seed_spread_vol_expansion", "spread_volatility_expansion",
     "log(rolling_std(spread, 10) / rolling_std(spread, 60)) * sign(delta(spread, 10))", 1, 10,
     "스프레드 변동성이 확대되는 국면의 이동 방향은 이어진다.", "변동성 확대가 일시적 유동성 공백이면 즉시 반전된다."),
    ("seed_time_of_day", "time_of_day", "rolling_zscore(spread, 60) * (tod - 0.5)", -1, 30,
     "오후로 갈수록 이탈의 되돌림이 강하다(장 마감 전 포지션 정리).", "시간대 효과는 표본이 적어 우연일 수 있다."),
)


def seed_specs(data_cutoff):
    now = datetime.now(KST).isoformat()
    return [{"name": name, "category": category, "formula": formula, "expected_direction": direction,
             "holding_horizon": horizon, "hypothesis": hypothesis, "failure_conditions": failure,
             "generation_model": "seed_library", "generation_prompt_hash": None, "generated_at": now,
             "data_cutoff": data_cutoff, "round": 0}
            for name, category, formula, direction, horizon, hypothesis, failure in SEED_LIBRARY]


DSL_SPEC = {
    "version": DSL_VERSION,
    "input_columns": {name: dim for name, dim in dsl.COLUMNS.items()},
    "column_notes": {
        "a_*": "leg A (stock future) 1-minute bar", "b_*": "leg B 1-minute bar",
        "spread": "log(a_close/a_ref) - beta*log(b_close/b_ref); ref = session's first bar, beta from prior sessions only",
        "tod": "fraction of the session elapsed (0 at 09:00, 1 at 15:34)"},
    "functions": {
        "lag(x, n)": "value n bars ago, n>=1", "delta(x, n)": "x - lag(x, n)", "log_return(x, n)": "log(x/lag(x,n))",
        "rolling_mean|rolling_std|rolling_sum|rolling_min|rolling_max|rolling_zscore|ema(x, w)": "trailing window w>=2 bars including the current bar",
        "rolling_corr(x, y, w)": "trailing correlation", "rolling_beta(y, x, w)": "trailing OLS slope of y on x",
        "abs(x) | sign(x) | log(x) | since_open(x)": "since_open = x minus its first value of the session",
        "min(x, y) | max(x, y) | clip(x, lo, hi)": "", "+ - * /": "arithmetic; division by ~0 gives NaN"},
    "rules": [
        "Only the listed names. No attribute access, indexing, keyword arguments, strings, comparisons, conditionals.",
        "Windows and lags are positive integer constants <= 240. Total lookback <= 300 bars.",
        "Rolling statistics restart every session and need a full window, so large windows delay the first signal.",
        "The result must be dimensionless: never output a raw price or volume; use ratios, logs differences, returns, z-scores, correlations.",
        "prices can only be added/subtracted/compared with prices, volumes with volumes; log(price)-log(price) is allowed.",
        "At most 40 nodes, depth 8."],
}

RESPONSE_SCHEMA = {
    "type": "object", "additionalProperties": False, "required": ["factors"],
    "properties": {"factors": {"type": "array", "items": {
        "type": "object", "additionalProperties": False,
        "required": ["name", "category", "hypothesis", "formula", "expected_direction",
                     "holding_horizon", "failure_conditions"],
        "properties": {
            "name": {"type": "string"}, "category": {"type": "string", "enum": list(CATEGORIES)},
            "hypothesis": {"type": "string"}, "formula": {"type": "string"},
            "expected_direction": {"type": "integer", "enum": [-1, 1]},
            "holding_horizon": {"type": "integer", "enum": list(HORIZONS)},
            "failure_conditions": {"type": "string"}}}}},
}

SYSTEM_PROMPT = """You are a quantitative researcher proposing intraday spread factors for a two-leg futures pair.
You only propose hypotheses and formulas. You do not choose position sizes, margins, stops or order rules, and you never see validation or test data.

Target: the factor at bar t should predict the FUTURE change of `spread` over the next `holding_horizon` bars.
expected_direction = +1 means a high factor value predicts the spread rises; -1 means it predicts the spread falls.

Write each formula in the constrained DSL described in the payload. A formula that is not valid DSL is discarded.
Prefer simple, interpretable formulas with an economic mechanism. Do not stack operators to chase train fit.
Trading costs in the payload are large relative to 1-minute moves: prefer factors whose signal is rare and large, or that filter when a spread excursion is worth trading, over factors that flip every few bars.
Cover different mechanisms across your proposals and avoid restating the existing library factors.
State for each factor the market condition in which it should fail."""


def _safe(value, digits=6):
    return None if value is None or not np.isfinite(value) else round(float(value), digits)


def train_summary(panel, train_days, description, cost_note):
    """Statistics of the TRAIN window only. Nothing from validation/test is included."""
    train = panel[panel["date"].isin(train_days) & panel["beta"].notna()]
    change = train.groupby("date", sort=False)["spread"].diff()
    out = {"pair": description, "train_window": [train_days[0], train_days[-1]], "train_sessions": len(train_days),
           "bars": int(len(train)), "bar": "1 minute", "costs": cost_note,
           "spread_change_std_bps": {}, "spread_change_autocorr": {}, "forward_reversal_corr": {}}
    for h in (1, 5, 10, 30, 60):
        moves = train.groupby("date", sort=False)["spread"].diff(h)
        out["spread_change_std_bps"][f"{h}bar"] = _safe(moves.std() * 1e4, 2)
    for lag in (1, 5, 10):
        out["spread_change_autocorr"][f"lag{lag}"] = _safe(change.corr(change.groupby(train["date"]).shift(lag)), 4)
    z = dsl.evaluate(dsl.parse("rolling_zscore(spread, 60)"), train)
    for h in (10, 30, 60):
        out["forward_reversal_corr"][f"corr(z60, fwd_{h}bar_change)"] = _safe(z.corr(forward_change(train, h)), 4)
    ra = train.groupby("date", sort=False)["a_close"].transform(lambda s: np.log(s).diff())
    rb = train.groupby("date", sort=False)["b_close"].transform(lambda s: np.log(s).diff())
    out["leg_return_corr_1bar"] = _safe(ra.corr(rb), 4)
    out["leg_vol_ratio_a_over_b"] = _safe(ra.std() / rb.std(), 4)
    out["prior_session_betas"] = [_safe(v, 4) for v in train.groupby("date", sort=False)["beta"].first()]
    bucket = (train["tod"] * 4).clip(upper=3.999).astype(int)
    out["abs_spread_change_bps_by_session_quarter"] = [
        _safe(change[bucket == q].abs().mean() * 1e4, 3) for q in range(4)]
    out["a_volume_share_by_session_quarter"] = [
        _safe(train.loc[bucket == q, "a_volume"].sum() / max(1.0, train["a_volume"].sum()), 4) for q in range(4)]
    out["zero_volume_bar_share"] = {"a": _safe((train["a_volume"] <= 0).mean(), 4),
                                    "b": _safe((train["b_volume"] <= 0).mean(), 4)}
    return out


def build_payload(summary, known, feedback, count, round_number):
    payload = {"task": f"Propose {count} distinct spread factors.", "round": round_number,
               "dsl": DSL_SPEC, "train_statistics": summary,
               "existing_factors_do_not_duplicate": known,
               "output_fields": {"holding_horizon": list(HORIZONS), "category": list(CATEGORIES)}}
    if feedback:
        payload["train_only_feedback_from_previous_round"] = feedback
        payload["task"] += (" Use the TRAIN-window diagnostics of earlier proposals: fix invalid formulas, drop"
                            " mechanisms with no train signal, and propose refinements or new mechanisms."
                            " Validation and test results are withheld on purpose.")
    return payload


def prompt_hash(payload):
    text = SYSTEM_PROMPT + "\n" + json.dumps(payload, ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def call_claude(payload, env_file, *, timeout=110.0, max_output_tokens=8000):
    """One request, no retry. Returns (factors, meta). Raises on transport/credential errors."""
    if str(WEEK04.parent) not in sys.path:
        sys.path.insert(0, str(WEEK04.parent))
    from week04.llm_decision.anthropic_provider import DEFAULT_MODEL, complete_messages
    from week04.llm_decision.environment import llm_settings
    settings = llm_settings(env_file)
    model = settings.get("ANTHROPIC_MODEL") or DEFAULT_MODEL
    result = complete_messages(api_key=settings.get("ANTHROPIC_API_KEY", ""), system=SYSTEM_PROMPT,
                               payload=payload, schema=RESPONSE_SCHEMA, model=model, timeout=timeout,
                               max_output_tokens=max_output_tokens, effort="medium")
    factors = result.output.get("factors") if isinstance(result.output, dict) else None
    if not isinstance(factors, list):
        raise ValueError("invalid_llm_output")
    return factors, {"model": result.model, "usage": result.usage, "latency_seconds": result.latency_seconds,
                     "estimated_cost_usd": result.estimated_cost_usd}


def to_specs(factors, *, model, payload, data_cutoff, round_number):
    digest, now = prompt_hash(payload), datetime.now(KST).isoformat()
    specs = []
    for item in factors[:30]:
        spec = dict(item) if isinstance(item, dict) else {"formula": None}
        spec.update(generation_model=model, generation_prompt_hash=digest, generated_at=now,
                    data_cutoff=data_cutoff, round=round_number)
        specs.append(spec)
    return specs


def feedback_rows(evaluations):
    """TRAIN-only diagnostics that may be shown to the model for the next round."""
    rows = []
    for item in evaluations:
        row = {"name": item.spec.get("name"), "formula": item.spec.get("formula"), "status": item.status}
        if item.status != "valid":
            row["reason"] = item.reason
        else:
            train = item.splits["train"]
            row.update(horizon=item.spec["holding_horizon"], expected_direction=item.spec["expected_direction"],
                       train_rank_ic=_safe(train["rank_ic"], 4), train_t_stat=_safe(train["t_stat"], 2),
                       train_daily_ic_agree_share=_safe(train["daily_rank_ic_positive_share"], 2),
                       coverage=_safe(item.static["coverage"], 2))
        rows.append(row)
    return rows
