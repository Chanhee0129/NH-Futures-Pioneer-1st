"""Constrained factor DSL for spread factors.

An LLM proposes a formula as text. This module is the only path from that text to
numbers: the text is parsed into a small typed AST (never ``eval``/``exec``), checked
for causality, dimension, lookback and cost, and evaluated with trailing-only
operations, one trading session at a time.

Guarantees enforced here
- only whitelisted functions and input columns;
- every lag / window is a positive integer constant, so no node can read the future;
- the result is dimensionless, so a factor fitted on one contract month transfers;
- division by ~0, log of non-positive values and ~0 variance yield NaN, never Inf;
- rolling statistics need a full window by default (``min_periods == window``); with
  ``coverage < 1`` (gap-aware panels on the full minute grid) they need that share of
  the window's minutes to be present, so a data gap can never pass as consecutive
  bars; either way they restart every
  session, so overnight gaps and the previous day never leak into a value.
"""
from __future__ import annotations

import ast
from dataclasses import dataclass
import hashlib
import math

import numpy as np
import pandas as pd

from . import DSL_VERSION

EPS = 1e-12
MAX_TEXT = 400
MAX_WINDOW = 240
MAX_DEPTH = 8
MAX_NODES = 40
MAX_LOOKBACK = 300
MAX_COST = 4000

# column -> dimension
COLUMNS = {
    "a_open": "price", "a_high": "price", "a_low": "price", "a_close": "price",
    "b_open": "price", "b_high": "price", "b_low": "price", "b_close": "price",
    "a_volume": "volume", "b_volume": "volume",
    "spread": "ratio",   # beta-hedged cumulative return spread since the session's first bar
    "tod": "ratio",      # fraction of the regular session elapsed, known at bar close
}


class DSLError(ValueError):
    """The expression is not a valid, causal, dimensionless factor."""


@dataclass(frozen=True)
class Num:
    value: float


@dataclass(frozen=True)
class Col:
    name: str


@dataclass(frozen=True)
class Call:
    fn: str
    args: tuple


# name -> argument kinds. S: series, X: series or number, W: window, L: lag, N: number
SIGNATURES = {
    "lag": "SL", "delta": "SL", "log_return": "SL",
    "rolling_mean": "SW", "rolling_std": "SW", "rolling_sum": "SW", "rolling_zscore": "SW",
    "rolling_min": "SW", "rolling_max": "SW", "ema": "SW",
    "rolling_corr": "SSW", "rolling_beta": "SSW",
    "abs": "S", "log": "S", "sign": "S", "neg": "S", "since_open": "S",
    "min": "XX", "max": "XX", "clip": "SNN",
    "add": "XX", "sub": "XX", "mul": "XX", "div": "XX",
}
COMMUTATIVE = {"add", "mul", "min", "max", "rolling_corr"}
_BINARY = {ast.Add: "add", ast.Sub: "sub", ast.Mult: "mul", ast.Div: "div"}
_LOG_DIMS = {"logprice", "logvolume"}


# ---------------------------------------------------------------- parsing

def _convert(node, depth):
    if depth > MAX_DEPTH:
        raise DSLError("수식 중첩이 허용 깊이를 넘습니다.")
    if isinstance(node, ast.Constant):
        if isinstance(node.value, bool) or not isinstance(node.value, (int, float)):
            raise DSLError("숫자 상수만 허용합니다.")
        if not math.isfinite(node.value):
            raise DSLError("유한한 숫자만 허용합니다.")
        return Num(float(node.value))
    if isinstance(node, ast.Name):
        if node.id not in COLUMNS:
            raise DSLError(f"허용되지 않은 입력 열입니다: {node.id}")
        return Col(node.id)
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.USub, ast.UAdd)):
        inner = _convert(node.operand, depth + 1)
        if isinstance(node.op, ast.UAdd):
            return inner
        return Num(-inner.value) if isinstance(inner, Num) else Call("neg", (inner,))
    if isinstance(node, ast.BinOp) and type(node.op) in _BINARY:
        return Call(_BINARY[type(node.op)], (_convert(node.left, depth + 1), _convert(node.right, depth + 1)))
    if isinstance(node, ast.Call):
        if not isinstance(node.func, ast.Name) or node.keywords:
            raise DSLError("함수는 이름으로만, 위치 인자로만 호출합니다.")
        if node.func.id not in SIGNATURES or node.func.id in {"add", "sub", "mul", "div", "neg"}:
            raise DSLError(f"허용되지 않은 함수입니다: {node.func.id}")
        if any(isinstance(arg, ast.Starred) for arg in node.args):
            raise DSLError("가변 인자는 허용하지 않습니다.")
        return Call(node.func.id, tuple(_convert(arg, depth + 1) for arg in node.args))
    raise DSLError(f"허용되지 않은 구문입니다: {type(node).__name__}")


def parse(text):
    """Text -> validated AST. Raises DSLError for anything outside the DSL."""
    if not isinstance(text, str) or not text.strip() or len(text) > MAX_TEXT:
        raise DSLError("수식은 1~400자의 문자열이어야 합니다.")
    try:
        tree = ast.parse(text.strip(), mode="eval")
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        raise DSLError("수식을 해석할 수 없습니다.") from None
    node = _convert(tree.body, 0)
    validate(node)
    return node


# ---------------------------------------------------------------- validation

def _integer(node, name, upper):
    if not isinstance(node, Num) or node.value != int(node.value):
        raise DSLError(f"{name}는 정수 상수여야 합니다.")
    value = int(node.value)
    if value < 1:
        raise DSLError(f"{name}는 1 이상이어야 합니다(미래 참조·음수 lag 금지).")
    if value > upper:
        raise DSLError(f"{name}는 {upper} 이하여야 합니다.")
    return value


def _delog(dim):
    return "ratio" if dim in _LOG_DIMS else dim


def dimension(node):
    """Dimension of a node; ``None`` for a bare number."""
    if isinstance(node, Num):
        return None
    if isinstance(node, Col):
        return COLUMNS[node.name]
    fn, args = node.fn, node.args
    dims = [dimension(arg) for arg in args]
    first = dims[0]
    if fn in {"lag", "rolling_mean", "rolling_sum", "rolling_min", "rolling_max", "ema", "abs", "neg"}:
        return first
    if fn in {"delta", "since_open", "rolling_std"}:
        return _delog(first)
    if fn == "log_return":
        if first in _LOG_DIMS:
            raise DSLError("log_return은 로그값이 아닌 양수 시계열에 적용합니다.")
        return "ratio"
    if fn in {"rolling_zscore", "rolling_corr", "sign"}:
        return "ratio"
    if fn == "rolling_beta":
        if _delog(dims[0]) != _delog(dims[1]):
            raise DSLError("rolling_beta의 두 시계열은 같은 차원이어야 합니다.")
        return "ratio"
    if fn == "log":
        if first in _LOG_DIMS:
            raise DSLError("로그의 로그는 허용하지 않습니다.")
        return {"price": "logprice", "volume": "logvolume"}.get(first, "ratio")
    if fn == "clip":
        if first != "ratio":
            raise DSLError("clip은 무차원 시계열에만 적용합니다.")
        return "ratio"
    left, right = dims
    if fn in {"add", "sub", "min", "max"}:
        if left is None and right is None:
            raise DSLError("상수끼리의 연산은 팩터가 아닙니다.")
        if left is None or right is None:
            if (left or right) != "ratio":
                raise DSLError("상수는 무차원 시계열과만 더하거나 비교합니다.")
            return "ratio"
        if left != right:
            raise DSLError(f"차원이 다른 시계열을 더하거나 비교할 수 없습니다: {left} vs {right}")
        return "ratio" if fn == "sub" and left in _LOG_DIMS else left
    if fn == "mul":
        if left is None:
            return right
        if right is None or right == "ratio":
            return left
        if left == "ratio":
            return right
        raise DSLError(f"차원이 있는 시계열끼리의 곱은 허용하지 않습니다: {left}*{right}")
    if fn == "div":
        if right is None or right == "ratio":
            return left if left is not None else "ratio"
        if left == right and left not in _LOG_DIMS:
            return "ratio"
        raise DSLError(f"차원이 맞지 않는 나눗셈입니다: {left}/{right}")
    raise DSLError(f"알 수 없는 함수입니다: {fn}")


def _check(node):
    """Returns (nodes, lookback, cost) and validates arity / argument kinds."""
    if isinstance(node, (Num, Col)):
        return 1, 0, 1
    kinds = SIGNATURES.get(node.fn)
    if kinds is None or len(node.args) != len(kinds):
        raise DSLError(f"{node.fn}의 인자 수가 올바르지 않습니다.")
    nodes, lookback, cost, own = 1, 0, 1, 0
    for kind, arg in zip(kinds, node.args):
        if kind == "W":
            own = _integer(arg, "window", MAX_WINDOW)
            if own < 2:
                raise DSLError("window는 2 이상이어야 합니다.")
            cost += own
            own -= 1
            continue
        if kind == "L":
            own = _integer(arg, "lag", MAX_WINDOW)
            continue
        if kind == "N":
            if not isinstance(arg, Num):
                raise DSLError("이 인자는 숫자 상수여야 합니다.")
            continue
        if kind == "S" and isinstance(arg, Num):
            raise DSLError(f"{node.fn}에는 시계열 인자가 필요합니다.")
        child_nodes, child_lookback, child_cost = _check(arg)
        nodes += child_nodes
        cost += child_cost
        lookback = max(lookback, child_lookback)
    if node.fn == "clip" and not node.args[1].value < node.args[2].value:
        raise DSLError("clip의 하한은 상한보다 작아야 합니다.")
    return nodes, lookback + own, cost


def validate(node):
    """Structural, causal and dimensional validation. Returns static metadata."""
    if isinstance(node, Num):
        raise DSLError("상수는 팩터가 아닙니다.")
    nodes, lookback, cost = _check(node)
    if nodes > MAX_NODES:
        raise DSLError("수식의 노드 수가 허용 범위를 넘습니다.")
    if lookback > MAX_LOOKBACK:
        raise DSLError("필요한 과거 봉 수가 허용 범위를 넘습니다.")
    if cost > MAX_COST:
        raise DSLError("연산 비용이 허용 범위를 넘습니다.")
    dim = dimension(node)
    if dim != "ratio":
        raise DSLError(f"팩터는 무차원이어야 합니다(현재 {dim}). 가격·거래량은 비율·로그차·z-score로 바꾸세요.")
    return {"nodes": nodes, "lookback": lookback, "cost": cost, "dimension": dim,
            "input_columns": sorted(columns(node))}


def columns(node):
    if isinstance(node, Col):
        return {node.name}
    if isinstance(node, Num):
        return set()
    return set().union(*(columns(arg) for arg in node.args))


# ---------------------------------------------------------------- identity

def canonical(node):
    """Deterministic text form; commutative arguments are ordered."""
    if isinstance(node, Num):
        return format(node.value, ".10g")
    if isinstance(node, Col):
        return node.name
    parts = [canonical(arg) for arg in node.args]
    if node.fn == "neg" and isinstance(node.args[0], Call) and node.args[0].fn == "neg":
        return canonical(node.args[0].args[0])
    if node.fn in COMMUTATIVE:
        head = sorted(parts[:2])
        parts = head + parts[2:]
    return f"{node.fn}({','.join(parts)})"


def factor_hash(node):
    return hashlib.sha256(f"dsl{DSL_VERSION}:{canonical(node)}".encode()).hexdigest()[:16]


# ---------------------------------------------------------------- evaluation

def _clean(series):
    return series.replace([np.inf, -np.inf], np.nan)


def _log(series):
    """log of strictly positive finite values; everything else is NaN."""
    valid = series.where((series > EPS) & np.isfinite(series))
    return np.log(valid)


def _safe_div(left, right):
    if isinstance(right, (int, float)):
        return left / right if abs(right) > EPS else left * np.nan
    return _clean(left / right.where(right.abs() > EPS))


_COVERAGE = 1.0   # set by evaluate_session for the duration of one evaluation


def _periods(window):
    return max(2, math.ceil(_COVERAGE * window - 1e-9))


def _evaluate(node, frame):
    if isinstance(node, Num):
        return node.value
    if isinstance(node, Col):
        return frame[node.name].astype("float64")
    fn = node.fn
    args = node.args
    if fn in {"add", "sub", "mul", "div", "min", "max"}:
        left, right = _evaluate(args[0], frame), _evaluate(args[1], frame)
        if fn == "add":
            return left + right
        if fn == "sub":
            return left - right
        if fn == "mul":
            return left * right
        if fn == "div":
            if isinstance(left, float):
                left = pd.Series(left, index=frame.index)
            return _safe_div(left, right)
        series = left if isinstance(left, pd.Series) else right
        other = right if series is left else left
        mask = series.isna() | (other.isna() if isinstance(other, pd.Series) else False)
        result = np.minimum(series, other) if fn == "min" else np.maximum(series, other)
        return result.where(~mask)
    x = _evaluate(args[0], frame)
    if fn == "neg":
        return -x
    if fn == "abs":
        return x.abs()
    if fn == "sign":
        return np.sign(x)
    if fn == "log":
        return _log(x)
    if fn == "since_open":
        valid = x.dropna()
        return x - valid.iloc[0] if len(valid) else x
    if fn == "clip":
        return x.clip(args[1].value, args[2].value)
    if fn == "lag":
        return x.shift(int(args[1].value))
    if fn == "delta":
        return x - x.shift(int(args[1].value))
    if fn == "log_return":
        past = x.shift(int(args[1].value))
        return _log(_safe_div(x.where(x > EPS), past.where(past > EPS)))
    if fn in {"rolling_corr", "rolling_beta"}:
        y, window = _evaluate(args[1], frame), int(args[2].value)
        cov = x.rolling(window, min_periods=_periods(window)).cov(y)
        var_x = x.rolling(window, min_periods=_periods(window)).var()
        var_y = y.rolling(window, min_periods=_periods(window)).var()
        if fn == "rolling_beta":  # slope of the first series on the second
            return _clean(cov / var_y.where(var_y > EPS))
        denominator = np.sqrt(var_x.where(var_x > EPS) * var_y.where(var_y > EPS))
        return _clean(cov / denominator).clip(-1.0, 1.0)
    window = int(args[1].value)
    if fn == "ema":
        smoothed = x.ewm(span=window, adjust=False, min_periods=_periods(window)).mean()
        return smoothed
    rolling = x.rolling(window, min_periods=_periods(window))
    if fn == "rolling_mean":
        return rolling.mean()
    if fn == "rolling_sum":
        return rolling.sum()
    if fn == "rolling_min":
        return rolling.min()
    if fn == "rolling_max":
        return rolling.max()
    std = rolling.std()
    if fn == "rolling_std":
        return std
    if fn == "rolling_zscore":
        return _clean((x - rolling.mean()) / std.where(std > EPS))
    raise DSLError(f"알 수 없는 함수입니다: {fn}")


def evaluate_session(node, frame, *, coverage=1.0):
    """Evaluate on one session (rows in time order). NaN where not computable."""
    missing = columns(node) - set(frame.columns)
    if missing:
        raise DSLError(f"입력 열이 없습니다: {sorted(missing)}")
    global _COVERAGE
    if not 0.5 <= coverage <= 1.0:
        raise DSLError("coverage는 0.5~1.0 사이여야 합니다.")
    previous, _COVERAGE = _COVERAGE, coverage
    try:
        result = _evaluate(node, frame)
    finally:
        _COVERAGE = previous
    if not isinstance(result, pd.Series):
        raise DSLError("팩터가 시계열을 만들지 않았습니다.")
    return _clean(result.astype("float64"))


def evaluate(node, panel, *, session_column="date", coverage=1.0):
    """Evaluate session by session so no value depends on another day or on later bars."""
    if panel.empty:
        return pd.Series(dtype="float64", index=panel.index)
    pieces = [evaluate_session(node, frame, coverage=coverage)
              for _, frame in panel.groupby(session_column, sort=False)]
    return pd.concat(pieces).reindex(panel.index)


def causality_violations(node, frame, *, checks=12, seed=7, coverage=1.0):
    """Recompute on truncated prefixes: a causal factor gives identical values.

    Returns the number of prefix checks whose last value differs from the full-sample
    value at the same bar. Must be 0 for any expression this DSL accepts; it is run on
    every candidate as an independent look-ahead test of the implementation itself.
    """
    full = evaluate_session(node, frame, coverage=coverage)
    if len(frame) < 3:
        return 0
    rng = np.random.default_rng(seed)
    cuts = sorted(set(int(v) for v in rng.integers(2, len(frame) + 1, size=checks)))
    violations = 0
    for cut in cuts:
        part = evaluate_session(node, frame.iloc[:cut], coverage=coverage)
        a, b = part.iloc[-1], full.iloc[cut - 1]
        if (pd.isna(a) != pd.isna(b)) or (not pd.isna(a) and abs(a - b) > 1e-9 * max(1.0, abs(b))):
            violations += 1
    return violations
