"""Cost-aware factors: copy of factors/dsl.py (unchanged semantics) with the extended Korean feature accessors.
The original module is not modified so frozen studies keep their exact behaviour.

Restricted factor expression language (Factor DSL).

LLM output is never executed as Python. A factor is a single expression string, parsed with `ast` and accepted
only if every node is in the allowlist below; it is then evaluated by our own interpreter over a pandas panel.
The evaluator has no access to the filesystem, network, NH credentials or order functions.

Data accessors (product codes are string literals, e.g. "MCL", "6E"):
  px("X")    ratio back-adjusted close (research continuous series)
  ret("X")   5-minute log return inside one contract (NaN across rolls/gaps)
  vol("X")   5-minute volume
  rng("X")   log(high/low) of the bar
  op/hi/lo/cl("X")  open/high/low/close on the same back-adjusted scale as px (cl == px)
  amt("X")   traded amount = volume x close x contract multiplier in USD (derived; daily track only); in the KRX
             track it is the exchange-reported traded value (data.go.kr trPrc, KRW)
  KRX track only (frames that carry these columns; other tracks raise DSLError):
  spot("X")  underlying (spot) price of the same day      basis("X")  spot - futures
  prem("X")  futures premium/discount (futures - spot) / spot
  oi("X")    open interest                                cl2("X")    second-contract close (extended schema)
Operators (all strictly causal: windows end at the current bar, lags must be >= 1):
  lag(x,n) diff(x,n) ts_mean(x,n) ts_std(x,n) ts_sum(x,n) zscore(x,n) ts_max(x,n) ts_min(x,n) ewm(x,n)
  ts_corr(x,y,n) ts_beta(y,x,n) resid(y,x,n) cumret("X",n) ts_rank(x,n)
  log(x) abs(x) sign(x) sqrt(x) tanh(x) clip(x,lo,hi) where(cond,a,b) gt(x,y) lt(x,y) max2(x,y) min2(x,y)
  + - * / and unary minus, numeric constants.
"""
from __future__ import annotations

import ast
import re
from dataclasses import dataclass

import numpy as np
import pandas as pd

ACCESSORS = {"px": "adj_close", "ret": "ret", "vol": "volume", "rng": "rng", "cl": "adj_close", "op": "adj_open",
             "hi": "adj_high", "lo": "adj_low", "amt": "amount",
             "spot": "spot", "basis": "basis", "prem": "prem", "oi": "open_interest", "cl2": "close2"}
EXTENDED = ["dte", "term", "carry", "yld", "kospi", "vkospi", "usdkrw", "us3m", "us2y", "us10y", "vix", "dxy", "bok",
            "ktb3y", "ktb10y", "krwrate"]
ACCESSORS.update({a: a for a in EXTENDED})
OPTIONAL_COLUMNS = {"spot", "basis", "prem", "oi", "cl2", *EXTENDED}
WINDOW_FUNCS = {"lag", "diff", "ts_mean", "ts_std", "ts_sum", "zscore", "ts_max", "ts_min", "ewm", "ts_rank"}
PAIR_WINDOW_FUNCS = {"ts_corr", "ts_beta", "resid"}
UNARY = {"log", "abs", "sign", "sqrt", "tanh"}
OTHER = {"clip", "where", "gt", "lt", "max2", "min2", "cumret"}
ALL_FUNCS = set(ACCESSORS) | WINDOW_FUNCS | PAIR_WINDOW_FUNCS | UNARY | OTHER
MAX_NODES, MAX_DEPTH, MAX_WINDOW = 80, 10, 2016
FIELDS_AVAILABLE = {"adj_close", "close", "open", "high", "low", "volume", "ret", "rng"}


class DSLError(ValueError):
    pass


@dataclass
class Parsed:
    expr: str
    tree: ast.Expression
    products: list[str]
    accessors: list[str]
    n_nodes: int
    depth: int
    n_params: int
    max_window: int

    @property
    def complexity(self) -> float:
        # AlphaAgent-style ingredients: symbolic length, free parameters, distinct raw features (log)
        return float(self.n_nodes + 2 * self.n_params + 3 * np.log1p(len(set(self.accessors)) * len(set(self.products))))


def parse(expr: str, *, allowed_products: set[str] | None = None, max_nodes: int = MAX_NODES, max_depth: int = MAX_DEPTH,
          max_chars: int = 600) -> Parsed:
    """Limits default to the LLM-safe values; human-written paper reconstructions pass larger limits explicitly."""
    if not isinstance(expr, str) or not expr.strip() or len(expr) > max_chars:
        raise DSLError(f"expression must be a non-empty string under {max_chars} characters")
    try:
        tree = ast.parse(expr.strip(), mode="eval")
    except SyntaxError as e:
        raise DSLError(f"syntax error: {e.msg}") from None
    products, accessors, params, windows = [], [], [], []
    n_nodes = 0

    def visit(node, depth):
        nonlocal n_nodes
        n_nodes += 1
        if n_nodes > max_nodes or depth > max_depth:
            raise DSLError("expression too large or too deep")
        if isinstance(node, ast.Expression):
            return visit(node.body, depth)
        if isinstance(node, ast.BinOp):
            if not isinstance(node.op, (ast.Add, ast.Sub, ast.Mult, ast.Div)):
                raise DSLError(f"operator {type(node.op).__name__} not allowed")
            return max(visit(node.left, depth + 1), visit(node.right, depth + 1))
        if isinstance(node, ast.UnaryOp):
            if not isinstance(node.op, (ast.USub, ast.UAdd)):
                raise DSLError("only unary +/- allowed")
            return visit(node.operand, depth + 1)
        if isinstance(node, ast.Constant):
            if isinstance(node.value, bool) or not isinstance(node.value, (int, float, str)):
                raise DSLError("only numeric or product-code constants allowed")
            if isinstance(node.value, (int, float)):
                params.append(node.value)
            return depth
        if isinstance(node, ast.Call):
            if not isinstance(node.func, ast.Name) or node.func.id not in ALL_FUNCS:
                raise DSLError(f"function not allowed: {ast.dump(node.func)[:40]}")
            if node.keywords:
                raise DSLError("keyword arguments not allowed")
            f = node.func.id
            args = node.args
            if f in ACCESSORS or f == "cumret":
                if not args or not isinstance(args[0], ast.Constant) or not isinstance(args[0].value, str):
                    raise DSLError(f"{f}() needs a product code string")
                code = args[0].value
                if not re.fullmatch(r"[A-Z0-9]{1,10}(_M2)?", code):
                    raise DSLError(f"bad product code {code!r}")
                if allowed_products is not None and code not in allowed_products:
                    raise DSLError(f"product {code} not in research universe")
                products.append(code)
                accessors.append("ret" if f == "cumret" else f)
                if f in ACCESSORS and len(args) != 1:
                    raise DSLError(f"{f}() takes one argument")
                if f == "cumret":
                    if len(args) != 2:
                        raise DSLError("cumret() takes a product code and a window")
                    _window_arg(args, 1, windows)
                n_nodes += len(args)
                return depth + 1
            arity = {"lag": 2, "diff": 2, "ts_mean": 2, "ts_std": 2, "ts_sum": 2, "zscore": 2, "ts_max": 2,
                     "ts_min": 2, "ewm": 2, "ts_rank": 2, "ts_corr": 3, "ts_beta": 3, "resid": 3, "log": 1,
                     "abs": 1, "sign": 1, "sqrt": 1, "tanh": 1, "clip": 3, "where": 3, "gt": 2, "lt": 2,
                     "max2": 2, "min2": 2}[f]
            if len(args) != arity:
                raise DSLError(f"{f}() takes {arity} arguments")
            if f in WINDOW_FUNCS:
                _window_arg(args, 1, windows)
                return visit(args[0], depth + 1)
            if f in PAIR_WINDOW_FUNCS:
                _window_arg(args, 2, windows)
                return max(visit(args[0], depth + 1), visit(args[1], depth + 1))
            return max(visit(a, depth + 1) for a in args)
        raise DSLError(f"syntax element not allowed: {type(node).__name__}")

    depth = visit(tree, 0)
    if not products:
        raise DSLError("expression references no product data")
    return Parsed(expr.strip(), tree, products, accessors, n_nodes, depth, len(params), max(windows or [0]))


def _window_arg(args, i, windows):
    a = args[i]
    if not isinstance(a, ast.Constant) or not isinstance(a.value, int) or isinstance(a.value, bool):
        raise DSLError("window/lag must be an integer literal")
    if not 1 <= a.value <= MAX_WINDOW:
        raise DSLError(f"window/lag must be within 1..{MAX_WINDOW} (no negative lags = no look-ahead)")
    windows.append(a.value)


# ----------------------------------------------------------------------------------------------- evaluation
class Evaluator:
    """Evaluates parsed expressions over a dict {code: continuous frame} aligned to a common UTC index."""

    def __init__(self, frames: dict[str, pd.DataFrame], index: pd.DatetimeIndex):
        self.index = index
        self.cache: dict[tuple, pd.Series] = {}
        self.frames = frames

    def field(self, code: str, acc: str) -> pd.Series:
        key = (code, acc)
        if key not in self.cache:
            f = self.frames.get(code)
            if f is None or f.empty:
                raise DSLError(f"no data for {code}")
            s = f.set_index("start_utc")
            if acc == "rng":
                col = np.log(s["high"] / s["low"])
            elif acc in ("op", "hi", "lo"):
                raw = {"op": "open", "hi": "high", "lo": "low"}[acc]
                col = s[raw] * (s["adj_close"] / s["close"])
            elif acc == "amt":
                if "amount" not in s:
                    raise DSLError("amt() is only available in the daily track")
                col = s["amount"]
            elif acc in OPTIONAL_COLUMNS:
                if ACCESSORS[acc] not in s:
                    raise DSLError(f"{acc}() is only available in the KRX track")
                col = s[ACCESSORS[acc]]
            else:
                col = s[ACCESSORS.get(acc, acc)]
            col = col[~col.index.duplicated()].reindex(self.index)
            if acc in ("px", "cl", "op", "hi", "lo"):
                col = col.ffill(limit=2)
            self.cache[key] = col.astype(float)
        return self.cache[key]

    def eval(self, parsed: Parsed) -> pd.Series:
        out = self._ev(parsed.tree.body)
        if not isinstance(out, pd.Series):
            out = pd.Series(float(out), index=self.index)
        return out.replace([np.inf, -np.inf], np.nan)

    def _ev(self, node):
        if isinstance(node, ast.Constant):
            return node.value
        if isinstance(node, ast.UnaryOp):
            v = self._ev(node.operand)
            return -v if isinstance(node.op, ast.USub) else v
        if isinstance(node, ast.BinOp):
            a, b = self._ev(node.left), self._ev(node.right)
            if isinstance(node.op, ast.Add):
                return a + b
            if isinstance(node.op, ast.Sub):
                return a - b
            if isinstance(node.op, ast.Mult):
                return a * b
            if isinstance(b, pd.Series):
                b = b.where(b.abs() > 1e-12)
            elif b == 0:
                return np.nan
            return a / b
        f, args = node.func.id, node.args
        if f in ACCESSORS:
            return self.field(args[0].value, f)
        if f == "cumret":
            return self.field(args[0].value, "ret").fillna(0).rolling(args[1].value, min_periods=args[1].value).sum()
        if f in WINDOW_FUNCS:
            x, n = self._ev(args[0]), args[1].value
            x = _ser(x, self.index)
            if f == "lag":
                return x.shift(n)
            if f == "diff":
                return x - x.shift(n)
            r = x.rolling(n, min_periods=max(2, n // 2))
            if f == "ts_mean":
                return r.mean()
            if f == "ts_std":
                return r.std()
            if f == "ts_sum":
                return x.fillna(0).rolling(n, min_periods=max(1, n // 2)).sum()
            if f == "zscore":
                return (x - r.mean()) / r.std().where(lambda s: s > 1e-12)
            if f == "ts_max":
                return r.max()
            if f == "ts_min":
                return r.min()
            if f == "ewm":
                return x.ewm(span=n, min_periods=max(2, n // 2), ignore_na=True).mean()
            if f == "ts_rank":
                return r.rank(pct=True)
        if f in PAIR_WINDOW_FUNCS:
            y, x, n = _ser(self._ev(args[0]), self.index), _ser(self._ev(args[1]), self.index), args[2].value
            mp = max(5, n // 2)
            if f == "ts_corr":
                return y.rolling(n, min_periods=mp).corr(x)
            cov = (x * y).rolling(n, min_periods=mp).mean() - x.rolling(n, min_periods=mp).mean() * y.rolling(n, min_periods=mp).mean()
            var = (x * x).rolling(n, min_periods=mp).mean() - x.rolling(n, min_periods=mp).mean() ** 2
            beta = cov / var.where(var > 1e-18)
            if f == "ts_beta":
                return beta
            alpha = y.rolling(n, min_periods=mp).mean() - beta * x.rolling(n, min_periods=mp).mean()
            return y - (alpha + beta * x)
        vals = [self._ev(a) for a in args]
        if f == "log":
            return np.log(_ser(vals[0], self.index).where(lambda s: s > 0))
        if f == "abs":
            return np.abs(vals[0])
        if f == "sign":
            return np.sign(vals[0])
        if f == "sqrt":
            return np.sqrt(_ser(vals[0], self.index).where(lambda s: s >= 0))
        if f == "tanh":
            return np.tanh(vals[0])
        if f == "clip":
            return _ser(vals[0], self.index).clip(vals[1], vals[2])
        if f == "gt":
            return (_ser(vals[0], self.index) > vals[1]).astype(float)
        if f == "lt":
            return (_ser(vals[0], self.index) < vals[1]).astype(float)
        if f == "max2":
            return np.maximum(_ser(vals[0], self.index), vals[1])
        if f == "min2":
            return np.minimum(_ser(vals[0], self.index), vals[1])
        if f == "where":
            c = _ser(vals[0], self.index)
            return pd.Series(np.where(c > 0, _ser(vals[1], self.index), _ser(vals[2], self.index)), index=self.index)
        raise DSLError(f"unhandled function {f}")


def _ser(x, index):
    return x if isinstance(x, pd.Series) else pd.Series(float(x), index=index)


# ----------------------------------------------------------------------------------------------- similarity
def canonical(parsed: Parsed) -> str:
    """Structure string with numeric constants replaced, used for exact-duplicate detection."""
    s = ast.dump(parsed.tree, annotate_fields=False)
    return re.sub(r"Constant\((-?\d+(?:\.\d+)?)\)", "Constant(N)", s)


def _subtrees(node) -> dict[str, int]:
    out = {}

    def rec(n):
        size = 1
        for ch in ast.iter_child_nodes(n):
            size += rec(ch)
        if isinstance(n, (ast.Call, ast.BinOp)):
            key = re.sub(r"Constant\((-?\d+(?:\.\d+)?)\)", "Constant(N)", ast.dump(n, annotate_fields=False))
            out[key] = max(out.get(key, 0), size)
        return size
    rec(node)
    return out


def max_common_subtree(a: Parsed, b: Parsed) -> int:
    """AlphaAgent-style originality signal: size of the largest structurally identical subtree."""
    sa, sb = _subtrees(a.tree), _subtrees(b.tree)
    common = set(sa) & set(sb)
    return max((sa[k] for k in common), default=0)
