# Copyright (C) 2026 Laurent Millet-Lacombe
# SPDX-License-Identifier: AGPL-3.0-or-later
#
# This file is part of testsuit.
# testsuit is free software: you can redistribute it and/or modify it under the terms of the GNU Affero
# General Public License as published by the Free Software Foundation, either version 3 of the License,
# or (at your option) any later version.
# testsuit is distributed in the hope that it will be useful, but WITHOUT ANY WARRANTY; without even the
# implied warranty of MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the GNU Affero General
# Public License for more details.
# You should have received a copy of the GNU Affero General Public License along with testsuit. If not,
# see <https://www.gnu.org/licenses/>.

"""Arithmetic expressions on arrays typed by a user of a server (the derived parameters of the Extract tool), safe to
evaluate there: never given to eval() or exec(), but parsed with ast and walked by evaluate() itself, which knows
only what is listed here::

    sqrt(p("ax")**2 + p("ay")**2)          p("Speed") * 3.6          where(p("T") > 80, nan, p("T"))
    diff(p("Position"))                     integral(p("Current")) / 3600

- numbers (read as floats: no exponentiation of huge integers), the operators + - * / // % ** and the comparisons,
  & | ~ on what comparisons give;
- the names of NAMES (pi, e, nan, inf, t: the times in seconds) and the functions of FUNCTIONS, called by their
  name with positional arguments only;
- p("<parameter>"): a parameter, with a string, the only place where a string is allowed.

No attribute (no obj.anything), no subscript, no keyword, no lambda, comprehension, assignment or import: what is
not one of the nodes above is refused before anything is evaluated, as is an expression longer than MAX_LENGTH
characters or of more than MAX_NODES nodes. The mexploit criteria are Python run as they are written (a computed
param is a function body): they are trusted code of a workspace, not this.
"""
from __future__ import annotations

import ast
import contextvars
import operator

import numpy as np

MAX_LENGTH = 2000
MAX_NODES = 400


class ExprError(ValueError):
    """An expression that is not allowed, or that cannot be evaluated."""


def _integral(x, t=None):
    """The cumulative integral (trapezoids), 0 at the first time: integral(x) over the times t."""
    from scipy.integrate import cumulative_trapezoid
    return cumulative_trapezoid(x, t if t is not None else _CURRENT_T.get(), initial=0)


def _diff(x, t=None):
    """The derivative over the times (numpy.gradient: centered differences)."""
    tt = t if t is not None else _CURRENT_T.get()
    return np.gradient(np.asarray(x, dtype="float64"), np.asarray(tt, dtype="float64")) if len(tt) > 1 else np.zeros(len(tt))


# the times of the expression evaluated, for diff and integral without t
_CURRENT_T: contextvars.ContextVar = contextvars.ContextVar("safeexpr_t")

FUNCTIONS = {
    "abs": np.abs, "sqrt": np.sqrt, "exp": np.exp, "log": np.log, "log10": np.log10, "log2": np.log2,
    "sin": np.sin, "cos": np.cos, "tan": np.tan, "arcsin": np.arcsin, "arccos": np.arccos, "arctan": np.arctan,
    "arctan2": np.arctan2, "sinh": np.sinh, "cosh": np.cosh, "tanh": np.tanh, "hypot": np.hypot,
    "degrees": np.degrees, "radians": np.radians,
    "floor": np.floor, "ceil": np.ceil, "round": np.round, "sign": np.sign,
    "minimum": np.fmin, "maximum": np.fmax, "clip": np.clip, "where": np.where,
    "isnan": np.isnan, "isfinite": np.isfinite,
    "mean": np.nanmean, "median": np.nanmedian, "std": np.nanstd, "min": np.nanmin, "max": np.nanmax,
    "diff": _diff, "integral": _integral,
}
NAMES = {"pi": np.pi, "e": np.e, "nan": np.nan, "inf": np.inf}
_BINARY = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv,
           ast.FloorDiv: operator.floordiv, ast.Mod: operator.mod, ast.Pow: operator.pow,
           ast.BitAnd: operator.and_, ast.BitOr: operator.or_}
_UNARY = {ast.UAdd: operator.pos, ast.USub: operator.neg, ast.Invert: operator.invert}
_COMPARE = {ast.Lt: operator.lt, ast.LtE: operator.le, ast.Gt: operator.gt, ast.GtE: operator.ge,
            ast.Eq: operator.eq, ast.NotEq: operator.ne}
_ALLOWED = (ast.Expression, ast.BinOp, ast.UnaryOp, ast.Compare, ast.Call, ast.Name, ast.Constant, ast.Load,
            *_BINARY, *_UNARY, *_COMPARE)


class SafeExpr:
    """A checked expression: refs, the parameters it reads (p("...")), in their order."""

    def __init__(self, text: str, variables: tuple[str, ...] = ("t",)):
        self.text = str(text or "").strip()
        self.variables = variables
        if not self.text:
            raise ExprError("the expression is empty")
        if len(self.text) > MAX_LENGTH:
            raise ExprError(f"the expression is longer than {MAX_LENGTH} characters")
        try:
            self.tree = ast.parse(self.text, mode="eval")
        except SyntaxError as e:
            raise ExprError(f"syntax error at column {e.offset}: {e.msg}") from None
        self.refs: list[str] = []
        nodes = list(ast.walk(self.tree))
        if len(nodes) > MAX_NODES:
            raise ExprError(f"the expression has more than {MAX_NODES} parts")
        self._called = {id(n.func) for n in nodes if isinstance(n, ast.Call)}
        self._names = {id(n.args[0]) for n in nodes if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)
                       and n.func.id == "p" and len(n.args) == 1}
        for node in nodes:
            self._check(node)

    def _check(self, node: ast.AST) -> None:
        if not isinstance(node, _ALLOWED):
            raise ExprError(f"'{_snippet(self.text, node)}' is not allowed: only numbers, operators, comparisons, "
                            "the functions listed and p(\"<parameter>\")")
        if isinstance(node, ast.Constant):
            if id(node) in self._names and isinstance(node.value, str):
                if node.value not in self.refs:
                    self.refs.append(node.value)
                return
            if isinstance(node.value, str):
                raise ExprError("a text is allowed only as the name of a parameter: p(\"<parameter>\")")
            if isinstance(node.value, bool) or not isinstance(node.value, (int, float)):
                raise ExprError(f"'{node.value!r}' is not a number")
        elif isinstance(node, ast.Name):
            if node.id in FUNCTIONS or node.id == "p":
                if id(node) not in self._called:
                    raise ExprError(f"'{node.id}' is a function: call it, {node.id}(...)")
            elif node.id not in NAMES and node.id not in self.variables:
                raise ExprError(f"unknown name '{node.id}' (known: {', '.join([*self.variables, *NAMES])}, the "
                                f"functions {', '.join(FUNCTIONS)}, and p(\"<parameter>\"))")
        elif isinstance(node, ast.Call):
            if not isinstance(node.func, ast.Name) or (node.func.id not in FUNCTIONS and node.func.id != "p"):
                raise ExprError(f"'{_snippet(self.text, node.func)}' is not a function: use one of "
                                f"{', '.join(FUNCTIONS)}, or p(\"<parameter>\")")
            if node.keywords:
                raise ExprError(f"{node.func.id}(): keywords are not allowed, give the arguments in order")
            if node.func.id == "p" and (len(node.args) != 1 or not isinstance(node.args[0], ast.Constant)
                                        or not isinstance(node.args[0].value, str)):
                raise ExprError('p() takes the name of a parameter, as a text: p("Speed")')

    def evaluate(self, params: dict[str, np.ndarray], variables: dict[str, np.ndarray]):
        """The value, with params: the arrays of the refs, variables: those of self.variables (t: the times)."""
        token = _CURRENT_T.set(variables.get("t"))
        try:
            with np.errstate(all="ignore"):
                return self._eval(self.tree.body, params, variables)
        except ExprError:
            raise
        except Exception as e:      # numpy: shapes, types
            raise ExprError(str(e)) from e
        finally:
            _CURRENT_T.reset(token)

    def _eval(self, node, params, variables):
        if isinstance(node, ast.Constant):
            return np.float64(node.value)
        if isinstance(node, ast.Name):
            return variables[node.id] if node.id in variables else NAMES[node.id]
        if isinstance(node, ast.BinOp):
            return _BINARY[type(node.op)](self._eval(node.left, params, variables), self._eval(node.right, params, variables))
        if isinstance(node, ast.UnaryOp):
            return _UNARY[type(node.op)](self._eval(node.operand, params, variables))
        if isinstance(node, ast.Compare):
            left, out = self._eval(node.left, params, variables), None
            for op, comp in zip(node.ops, node.comparators):
                right = self._eval(comp, params, variables)
                r = _COMPARE[type(op)](left, right)
                out = r if out is None else out & r
                left = right
            return out
        if isinstance(node, ast.Call):
            if node.func.id == "p":
                return params[node.args[0].value]
            return FUNCTIONS[node.func.id](*[self._eval(a, params, variables) for a in node.args])
        raise ExprError("not allowed")      # never: _check refused it


def _snippet(text: str, node: ast.AST) -> str:
    try:
        return ast.get_source_segment(text, node) or type(node).__name__
    except Exception:
        return type(node).__name__
