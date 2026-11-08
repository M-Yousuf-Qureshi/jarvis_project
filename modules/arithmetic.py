"""Small arithmetic expressions, evaluated locally without executing Python code."""
import ast
import operator
import re

_OPERATORS = {ast.Add: operator.add, ast.Sub: operator.sub,
              ast.Mult: operator.mul, ast.Div: operator.truediv}


def calculate(text):
    expression = text.lower().strip().rstrip('?.!')
    expression = re.sub(r"\s*=\s*$", "", expression)
    small_numbers = dict(zip("zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen twenty".split(), range(21)))
    expression = re.sub(r"\b[a-z]+\b", lambda m: str(small_numbers.get(m.group(), m.group())), expression)
    expression = re.sub(r"^(?:calculate|compute|what is|what's)\s+", "", expression)
    expression = re.sub(r"^add\s+(.+?)\s+and\s+(.+)$", r"\1 + \2", expression)
    for word, symbol in (("multiplied by", "*"), ("divided by", "/"),
                         ("plus", "+"), ("minus", "-"), ("times", "*")):
        expression = re.sub(r"\b" + word + r"\b", symbol, expression)
    if len(expression) > 160 or not re.fullmatch(r"[0-9.()+*/\s-]+", expression):
        raise ValueError("Use numbers and plus, minus, times, or divided by.")
    tree = ast.parse(expression, mode="eval")

    def evaluate(node):
        if isinstance(node, ast.Constant) and type(node.value) in (int, float):
            return node.value
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
            return evaluate(node.operand) * (-1 if isinstance(node.op, ast.USub) else 1)
        if isinstance(node, ast.BinOp) and type(node.op) in _OPERATORS:
            return _OPERATORS[type(node.op)](evaluate(node.left), evaluate(node.right))
        raise ValueError("Unsupported arithmetic expression.")

    return f"The answer is {evaluate(tree.body):g}."
