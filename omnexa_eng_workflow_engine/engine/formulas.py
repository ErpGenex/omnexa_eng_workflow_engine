# Copyright (c) 2026, Omnexa and contributors
# License: MIT. See license.txt
"""Safe formula engine — Decimal arithmetic, AST whitelist only.

Formula JSON:: {"expr": "material_cost + labor_cost * 1.15", "vars": {"material_cost": "items.0.rate"}}
Or direct expression with {{field}} placeholders resolved from context.
"""
from __future__ import annotations

import ast
import operator
from decimal import Decimal, ROUND_HALF_UP, InvalidOperation

from omnexa_eng_workflow_engine.engine.conditions import _resolve_path

_D = Decimal
_OPS = {
    ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul,
    ast.Div: lambda a, b: a / b if b != 0 else (_ for _ in ()).throw(ZeroDivisionError("division by zero")),
    ast.Mod: operator.mod, ast.Pow: operator.pow, ast.USub: operator.neg, ast.UAdd: operator.pos,
    ast.FloorDiv: operator.floordiv,
}
_FUNCS = {
    "round": lambda a, n=0: a.quantize(_D(1).scaleb(-int(n)), rounding=ROUND_HALF_UP),
    "min": min, "max": max, "abs": abs,
    "sum": lambda *a: sum(a, _D(0)),
    "avg": lambda *a: (sum(a, _D(0)) / len(a)) if a else _D(0),
    "ceil": lambda a: -((-a).to_integral_value(rounding="ROUND_FLOOR")),
    "floor": lambda a: a.to_integral_value(rounding="ROUND_FLOOR"),
}
_ALLOWED = (ast.Expression, ast.BinOp, ast.UnaryOp, ast.Call, ast.Name, ast.Load,
            ast.Constant, ast.keyword, ast.List, ast.Tuple,
            ast.Add, ast.Sub, ast.Mult, ast.Div, ast.Mod, ast.Pow, ast.FloorDiv,
            ast.USub, ast.UAdd)


def _to_decimal(v) -> Decimal:
    if v is None:
        return _D(0)
    if isinstance(v, Decimal):
        return v
    try:
        return _D(str(v))
    except (InvalidOperation, ValueError):
        return _D(0)


def _eval(node, env):
    if isinstance(node, ast.Expression):
        return _eval(node.body, env)
    if isinstance(node, ast.Constant):
        return _to_decimal(node.value) if isinstance(node.value, (int, float)) else node.value
    if isinstance(node, ast.Name):
        return env.get(node.id, _D(0))
    if isinstance(node, ast.BinOp):
        op = _OPS.get(type(node.op))
        if not op:
            raise ValueError(f"Operator not allowed: {type(node.op).__name__}")
        return op(_eval(node.left, env), _eval(node.right, env))
    if isinstance(node, ast.UnaryOp):
        op = _OPS.get(type(node.op))
        return op(_eval(node.operand, env)) if op else None
    if isinstance(node, ast.Call):
        if not (isinstance(node.func, ast.Name) and node.func.id in _FUNCS):
            raise ValueError("Function not allowed")
        args = [_eval(a, env) for a in node.args]
        kwargs = {kw.arg: _eval(kw.value, env) for kw in node.keywords}
        return _FUNCS[node.func.id](*args, **kwargs)
    if isinstance(node, (ast.List, ast.Tuple)):
        return [_eval(e, env) for e in node.elts]
    raise ValueError(f"Disallowed syntax: {type(node).__name__}")


def evaluate_formula(expr: str, context: dict) -> Decimal:
    """Evaluate formula against context dict; {{path}} placeholders pre-resolved."""
    import re
    def _sub(m):
        v = _resolve_path(context, m.group(1).strip())
        d = _to_decimal(v)
        return format(d, "f")
    expr = re.sub(r"\{\{\s*([^}]+?)\s*\}\}", _sub, expr or "")
    tree = ast.parse(expr.strip(), mode="eval")
    for n in ast.walk(tree):
        if not isinstance(n, _ALLOWED):
            raise ValueError(f"Disallowed syntax: {type(n).__name__}")
        if isinstance(n, ast.Call) and not (isinstance(n.func, ast.Name) and n.func.id in _FUNCS):
            raise ValueError("Function not allowed")
    env = {}
    for n in ast.walk(tree):
        if isinstance(n, ast.Name) and n.id not in _FUNCS:
            env[n.id] = _to_decimal(context.get(n.id))
    return _eval(tree, env)
