"""Deterministic factor validation: computability, look-ahead test, information
coefficient per split, duplicate detection. No LLM, no network.

The forward label ``spread[t+h] - spread[t]`` is the only place future data is
touched, and it is used for scoring only, never as a factor input.
"""
from __future__ import annotations

from dataclasses import dataclass
import math

import numpy as np
import pandas as pd

from . import DSL_VERSION, factor_dsl as dsl

MIN_COVERAGE = 0.30          # share of bars (in sessions with beta) where the factor is defined
MIN_IC_SAMPLES = 200         # bars; below this IC is reported as unavailable
DUPLICATE_CORRELATION = 0.95
CATEGORIES = ("spread_zscore", "relative_momentum", "relative_volume_shock", "volatility_ratio",
              "beta_stability", "mean_reversion_speed", "spread_volatility_expansion",
              "time_of_day", "composite")
HORIZONS = (5, 10, 20, 30, 60)


def forward_change(panel, horizon):
    """Label only. Stays inside each session; the last `horizon` bars are NaN."""
    return panel.groupby("date", sort=False)["spread"].transform(lambda s: s.shift(-horizon) - s)


def information_coefficient(factor, label, horizon):
    frame = pd.concat([factor, label], axis=1, keys=["f", "y"]).dropna()
    n = len(frame)
    if n < MIN_IC_SAMPLES or frame["f"].std() <= dsl.EPS or frame["y"].std() <= dsl.EPS:
        return {"n": int(n), "ic": None, "rank_ic": None, "t_stat": None, "n_effective": int(n // horizon)}
    ic = float(frame["f"].corr(frame["y"]))
    rank_ic = float(frame["f"].rank().corr(frame["y"].rank()))
    effective = max(3, n // horizon)   # overlapping labels: one independent sample per horizon
    t_stat = rank_ic * math.sqrt((effective - 2) / max(1e-12, 1 - rank_ic ** 2))
    return {"n": int(n), "ic": ic, "rank_ic": rank_ic, "t_stat": float(t_stat), "n_effective": int(effective)}


def daily_ic(factor, label, dates, minimum=60):
    values = []
    frame = pd.concat([factor, label, dates], axis=1, keys=["f", "y", "d"]).dropna()
    for _, part in frame.groupby("d", sort=False):
        if len(part) >= minimum and part["f"].std() > dsl.EPS and part["y"].std() > dsl.EPS:
            values.append(float(part["f"].rank().corr(part["y"].rank())))
    return values


@dataclass
class Evaluation:
    spec: dict
    status: str                 # valid | invalid | duplicate
    reason: str | None = None
    node: object = None
    values: pd.Series | None = None
    static: dict | None = None
    splits: dict | None = None
    train: dict | None = None
    duplicate_of: str | None = None

    def record(self):
        out = {key: self.spec.get(key) for key in (
            "factor_id", "name", "category", "hypothesis", "formula", "expected_direction",
            "holding_horizon", "failure_conditions", "generation_model", "generation_prompt_hash",
            "generated_at", "data_cutoff", "round")}
        out.update(dsl_version=DSL_VERSION, status=self.status, rejection_reason=self.reason,
                   duplicate_of=self.duplicate_of)
        if self.static:
            out.update(canonical=self.static["canonical"], factor_hash=self.static["factor_hash"],
                       input_columns=self.static["input_columns"], lookback=self.static["lookback"],
                       nodes=self.static["nodes"], operation_cost=self.static["cost"],
                       coverage=self.static.get("coverage"),
                       causality_violations=self.static.get("causality_violations"))
        if self.train:
            out["train_fit"] = self.train
        if self.splits:
            out["ic"] = self.splits
        return out


def check_spec(spec):
    """Schema-level checks on an LLM (or seed) factor record."""
    if not isinstance(spec, dict):
        return "명세가 객체가 아닙니다."
    for key in ("hypothesis", "formula", "failure_conditions"):
        if not isinstance(spec.get(key), str) or not spec[key].strip():
            return f"{key}가 비어 있습니다."
    if spec.get("expected_direction") not in (1, -1):
        return "expected_direction은 +1 또는 -1이어야 합니다."
    if spec.get("holding_horizon") not in HORIZONS:
        return f"holding_horizon은 {HORIZONS} 중 하나여야 합니다."
    if spec.get("category") not in CATEGORIES:
        return "알 수 없는 category입니다."
    return None


def evaluate_factor(spec, panel, splits, accepted=()):
    """splits: {'train': [days], 'validation': [...], 'test': [...]}.

    `accepted` holds earlier valid Evaluations for duplicate detection (train window only).
    """
    problem = check_spec(spec)
    if problem:
        return Evaluation(spec, "invalid", problem)
    try:
        node = dsl.parse(spec["formula"])
        static = dsl.validate(node)
    except dsl.DSLError as exc:
        return Evaluation(spec, "invalid", f"DSL 거부: {exc}")
    static.update(canonical=dsl.canonical(node), factor_hash=dsl.factor_hash(node))
    spec = {**spec, "factor_id": spec.get("factor_id") or f"F{static['factor_hash'][:10]}"}
    for other in accepted:
        if other.static["factor_hash"] == static["factor_hash"]:
            return Evaluation(spec, "duplicate", "동일한 정규형 수식", node=node, static=static,
                              duplicate_of=other.spec["factor_id"])
    usable = panel[panel["beta"].notna()]
    values = dsl.evaluate(node, usable).reindex(panel.index)
    coverage = float(values[usable.index].notna().mean()) if len(usable) else 0.0
    static["coverage"] = coverage
    violations = 0
    for _, frame in list(usable.groupby("date", sort=False))[:3]:
        violations += dsl.causality_violations(node, frame)
    static["causality_violations"] = int(violations)
    if violations:
        return Evaluation(spec, "invalid", "미래정보 검사 실패(절단 재계산 불일치)", node=node, static=static)
    if coverage < MIN_COVERAGE:
        return Evaluation(spec, "invalid", f"계산 가능 구간 부족(coverage={coverage:.2f})", node=node, static=static)
    train_mask = panel["date"].isin(splits["train"])
    train_values = values[train_mask].dropna()
    if len(train_values) < MIN_IC_SAMPLES or train_values.std() <= dsl.EPS:
        return Evaluation(spec, "invalid", "학습 구간 표본 부족 또는 분산 0", node=node, static=static)
    for other in accepted:
        pair = pd.concat([values[train_mask], other.values[train_mask]], axis=1).dropna()
        if len(pair) >= MIN_IC_SAMPLES:
            # Pearson catches rescaled copies; rank correlation catches monotone transforms
            # (e.g. sign(x)*x*x), which carry the same ordering and therefore the same signal.
            corr = pair.iloc[:, 0].corr(pair.iloc[:, 1])
            rank = pair.iloc[:, 0].rank().corr(pair.iloc[:, 1].rank())
            for label, value in (("상관", corr), ("순위상관", rank)):
                if np.isfinite(value) and abs(value) >= DUPLICATE_CORRELATION:
                    return Evaluation(spec, "duplicate", f"학습 구간 {label} {value:+.3f}", node=node,
                                      static=static, values=values, duplicate_of=other.spec["factor_id"])
    horizon, direction = spec["holding_horizon"], spec["expected_direction"]
    label = forward_change(panel, horizon)
    result = {}
    for name, days in splits.items():
        mask = panel["date"].isin(days)
        ic = information_coefficient(values[mask], label[mask], horizon)
        per_day = daily_ic(values[mask], label[mask], panel.loc[mask, "date"])
        ic.update(days=len(days), daily_rank_ic_mean=float(np.mean(per_day)) if per_day else None,
                  daily_rank_ic_positive_share=float(np.mean([v * direction > 0 for v in per_day])) if per_day else None,
                  direction_consistent=None if ic["rank_ic"] is None else bool(ic["rank_ic"] * direction > 0))
        result[name] = ic
    mean, std = float(train_values.mean()), float(train_values.std())
    score = direction * (values[train_mask] - mean) / std
    fit = pd.concat([score, label[train_mask]], axis=1, keys=["s", "y"]).dropna()
    gamma = float(np.polyfit(fit["s"], fit["y"], 1)[0]) if len(fit) >= MIN_IC_SAMPLES else 0.0
    train = {"mean": mean, "std": std, "gamma": gamma, "samples": int(len(train_values)),
             "window": [splits["train"][0], splits["train"][-1]]}
    return Evaluation(spec, "valid", None, node=node, values=values, static=static, splits=result, train=train)
