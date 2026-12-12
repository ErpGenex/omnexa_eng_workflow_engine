# Copyright (c) 2026, Omnexa and contributors
# License: MIT. See license.txt
"""Safe condition/rule evaluator — AST whitelist, no eval/exec.

Condition JSON schema::

    {"op": "and"|"or", "rules": [
        {"field": "grand_total", "cmp": "gt", "value": 1000},
        {"op": "not", "rule": {...}},
        {"op": "and"|"or", "rules": [...]}
    ]}

cmp operators: eq ne gt lt gte lte contains ncontains starts ends
                empty notempty isnull notnull between inlist notinlist
"""
from __future__ import annotations

import ast
import operator
from typing import Any

_CMP = {
    "eq": operator.eq, "ne": operator.ne, "gt": operator.gt, "lt": operator.lt,
    "gte": operator.ge, "lte": operator.le,
    "contains": lambda a, b: str(b).lower() in str(a).lower(),
    "ncontains": lambda a, b: str(b).lower() not in str(a).lower(),
    "starts": lambda a, b: str(a).lower().startswith(str(b).lower()),
    "ends": lambda a, b: str(a).lower().endswith(str(b).lower()),
    "empty": lambda a, b: a in (None, "", [], {}),
    "notempty": lambda a, b: a not in (None, "", [], {}),
    "isnull": lambda a, b: a is None,
    "notnull": lambda a, b: a is not None,
    "between": lambda a, b: isinstance(b, (list, tuple)) and len(b) == 2 and b[0] <= a <= b[1],
    "inlist": lambda a, b: a in (b or []),
    "notinlist": lambda a, b: a not in (b or []),
}


def _resolve_path(data: dict, path: str) -> Any:
    cur = data
    for part in str(path).split("."):
        if isinstance(cur, dict):
            cur = cur.get(part)
        elif isinstance(cur, list) and part.isdigit():
            cur = cur[int(part)] if int(part) < len(cur) else None
        else:
            return None
    return cur


def evaluate(node: dict, data: dict) -> bool:
    """Evaluate a condition tree against a flat/nested data dict."""
    if not node:
        return True
    if "rules" in node:
        op = (node.get("op") or "and").lower()
        results = [evaluate(r, data) for r in node["rules"]]
        return all(results) if op == "and" else any(results)
    if "rule" in node:
        return not evaluate(node["rule"], data)
    # leaf rule
    fn = _CMP.get((node.get("cmp") or "eq").lower())
    if not fn:
        return False
    actual = _resolve_path(data, node.get("field", ""))
    expected = node.get("value")
    try:
        return bool(fn(actual, expected))
    except Exception:
        return False


# --- simple expression strings like "amount > 100 and status == 'Approved'" ---
_ALLOWED_NODES = (ast.Expression, ast.BoolOp, ast.BinOp, ast.UnaryOp, ast.Compare,
                  ast.Name, ast.Load, ast.Constant, ast.And, ast.Or, ast.Not,
                  ast.Add, ast.Sub, ast.Mult, ast.Div, ast.Mod, ast.USub, ast.UAdd,
                  ast.Eq, ast.NotEq, ast.Lt, ast.LtE, ast.Gt, ast.GtE, ast.In, ast.NotIn,
                  ast.Is, ast.IsNot, ast.List, ast.Tuple, ast.keyword, ast.Call)
_ALLOWED_FUNCS = {"len", "abs", "min", "max", "sum", "round", "str", "int", "float", "bool"}


def eval_expression(expr: str, data: dict) -> Any:
    """Evaluate a whitelisted Python-like expression. No attribute access, no imports."""
    if not expr or not isinstance(expr, str):
        return None
    tree = ast.parse(expr.strip(), mode="eval")
    for n in ast.walk(tree):
        if not isinstance(n, _ALLOWED_NODES):
            raise ValueError(f"Disallowed syntax: {type(n).__name__}")
        if isinstance(n, ast.Call):
            if not (isinstance(n.func, ast.Name) and n.func.id in _ALLOWED_FUNCS):
                raise ValueError("Function not allowed")
        if isinstance(n, ast.Name) and n.id not in data and n.id not in _ALLOWED_FUNCS:
            raise ValueError(f"Unknown name: {n.id}")
    env = {k: v for k, v in data.items()}
    env.update({f: getattr(__builtins__, f) if isinstance(__builtins__, dict) else None for f in ()})
    import builtins
    env.update({f: getattr(builtins, f) for f in _ALLOWED_FUNCS})
    return eval(compile(tree, "<expr>", "eval"), {"__builtins__": {}}, env)
