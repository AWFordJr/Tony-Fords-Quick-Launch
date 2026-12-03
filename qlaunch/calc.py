"""A small safe calculator: numbers, + - * / // % **, brackets, and a few math words. No eval of code."""
import ast
import math
import operator

_OPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv,
        ast.FloorDiv: operator.floordiv, ast.Mod: operator.mod, ast.Pow: operator.pow,
        ast.USub: operator.neg, ast.UAdd: operator.pos}
_FUNCS = {"sqrt": math.sqrt, "round": round, "abs": abs, "sin": math.sin, "cos": math.cos, "tan": math.tan,
          "log": math.log10, "ln": math.log, "floor": math.floor, "ceil": math.ceil}
_NAMES = {"pi": math.pi, "e": math.e}


def evaluate(expr: str):
    s = expr.strip().replace("^", "**").replace("×", "*").replace("÷", "/").replace(",", "")
    if s.endswith("%"):                         # "15%" -> 0.15
        s = f"({s[:-1]})/100"
    if not s:
        raise ValueError("Type a sum, like 12*4+3")
    if len(s) > 200:
        raise ValueError("That's too long.")
    try:
        tree = ast.parse(s, mode="eval")
    except SyntaxError:
        raise ValueError("I couldn't read that sum.")

    def ev(n):
        if isinstance(n, ast.Expression):
            return ev(n.body)
        if isinstance(n, ast.Constant) and isinstance(n.value, (int, float)):
            return n.value
        if isinstance(n, ast.BinOp) and type(n.op) in _OPS:
            a, b = ev(n.left), ev(n.right)
            if isinstance(n.op, ast.Pow) and abs(b) > 1000:
                raise ValueError("That power is too big.")
            return _OPS[type(n.op)](a, b)
        if isinstance(n, ast.UnaryOp) and type(n.op) in _OPS:
            return _OPS[type(n.op)](ev(n.operand))
        if isinstance(n, ast.Name) and n.id in _NAMES:
            return _NAMES[n.id]
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id in _FUNCS and not n.keywords:
            return _FUNCS[n.func.id](*[ev(a) for a in n.args])
        raise ValueError("I can only do numbers and math here.")

    try:
        v = ev(tree)
    except ZeroDivisionError:
        raise ValueError("Can't divide by zero.")
    if isinstance(v, float) and v.is_integer() and abs(v) < 1e15:
        v = int(v)
    if isinstance(v, float):
        v = round(v, 10)
    return v
