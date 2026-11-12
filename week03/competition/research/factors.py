"""Small factor DSL (arXiv:2604.26747 style: explicit, auditable factor expressions).

A factor is a boolean or numeric expression over feature names and named
parameters, e.g. ``ema9 > ema21 and vol_q >= vol_min``. Only arithmetic,
comparisons, boolean operators and abs/min/max are allowed; no attribute access,
calls to anything else, subscripts or names that are not supplied. A missing
(None) input makes the whole factor evaluate to None ("unknown"), never True.
"""
import ast

ALLOWED_CALLS = {'abs': abs, 'min': min, 'max': max}
_BIN = {ast.Add: lambda a, b: a + b, ast.Sub: lambda a, b: a - b, ast.Mult: lambda a, b: a * b,
        ast.Div: lambda a, b: a / b}
_CMP = {ast.Gt: lambda a, b: a > b, ast.GtE: lambda a, b: a >= b, ast.Lt: lambda a, b: a < b,
        ast.LtE: lambda a, b: a <= b, ast.Eq: lambda a, b: a == b, ast.NotEq: lambda a, b: a != b}


class FactorError(ValueError):
    pass


class Unknown(Exception):
    pass


class Factor:
    def __init__(self, text):
        self.text = text
        try:
            self.tree = ast.parse(text, mode='eval').body
        except SyntaxError as exc:
            raise FactorError('FACTOR_SYNTAX') from exc
        self.names = set()
        self._check(self.tree)

    def _check(self, node):
        if isinstance(node, ast.BoolOp) and isinstance(node.op, (ast.And, ast.Or)):
            for v in node.values:
                self._check(v)
        elif isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.Not, ast.USub)):
            self._check(node.operand)
        elif isinstance(node, ast.BinOp) and type(node.op) in _BIN:
            self._check(node.left)
            self._check(node.right)
        elif isinstance(node, ast.Compare) and all(type(o) in _CMP for o in node.ops):
            self._check(node.left)
            for c in node.comparators:
                self._check(c)
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in ALLOWED_CALLS \
                and not node.keywords:
            for a in node.args:
                self._check(a)
        elif isinstance(node, ast.Name):
            self.names.add(node.id)
        elif isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) \
                and not isinstance(node.value, bool):
            pass
        else:
            raise FactorError('FACTOR_NODE_NOT_ALLOWED:' + type(node).__name__)

    def _eval(self, node, env):
        if isinstance(node, ast.Constant):
            return node.value
        if isinstance(node, ast.Name):
            if node.id not in env:
                raise FactorError('FACTOR_NAME_UNDEFINED:' + node.id)
            value = env[node.id]
            if value is None:
                raise Unknown()
            return value
        if isinstance(node, ast.BoolOp):
            if isinstance(node.op, ast.And):
                return all(self._eval(v, env) for v in node.values)
            return any(self._eval(v, env) for v in node.values)
        if isinstance(node, ast.UnaryOp):
            value = self._eval(node.operand, env)
            return (not value) if isinstance(node.op, ast.Not) else -value
        if isinstance(node, ast.BinOp):
            return _BIN[type(node.op)](self._eval(node.left, env), self._eval(node.right, env))
        if isinstance(node, ast.Compare):
            left = self._eval(node.left, env)
            for op, comparator in zip(node.ops, node.comparators):
                right = self._eval(comparator, env)
                if not _CMP[type(op)](left, right):
                    return False
                left = right
            return True
        return ALLOWED_CALLS[node.func.id](*(self._eval(a, env) for a in node.args))

    def __call__(self, features, params=None):
        env = {**features, **(params or {})}
        try:
            return self._eval(self.tree, env)
        except Unknown:
            return None
        except ZeroDivisionError:
            return None
