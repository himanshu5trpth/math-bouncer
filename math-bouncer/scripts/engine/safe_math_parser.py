"""Allowlisted recursive-descent parser and safe AST evaluator for ASCII & LaTeX math.

Security contract: NEVER invokes eval(), exec(), compile(), or __import__().
Rejects code-injection tokens, attribute chains, subscripts, quotes, and unknown commands.
"""

from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .models import StepInput

ALLOWED_FUNCTIONS = {
    "sqrt",
    "log",
    "ln",
    "exp",
    "sin",
    "cos",
    "tan",
    "abs",
    "arcsin",
    "arccos",
    "arctan",
    "sinh",
    "cosh",
    "tanh",
    "floor",
    "ceil",
}

ALLOWED_CONSTANTS = {
    "pi": math.pi,
    "e": math.e,
}

GREEK_MAP = {
    "alpha": "alpha",
    "beta": "beta",
    "gamma": "gamma",
    "delta": "delta",
    "Delta": "Delta",
    "epsilon": "epsilon",
    "varepsilon": "epsilon",
    "theta": "theta",
    "lambda": "lambda_var",
    "mu": "mu",
    "nu": "nu",
    "rho": "rho",
    "sigma": "sigma",
    "tau": "tau",
    "phi": "phi",
    "omega": "omega",
    "Omega": "Omega",
    "pi": "pi",
}

FORBIDDEN_KEYWORDS = {
    "import",
    "lambda",
    "eval",
    "exec",
    "compile",
    "open",
    "globals",
    "locals",
    "getattr",
    "setattr",
    "delattr",
    "class",
    "def",
    "return",
    "yield",
    "raise",
    "os",
    "sys",
    "subprocess",
    "builtins",
}

FORBIDDEN_CHARS_RE = re.compile(r"""[;'"`\[\]@#$~?!&]""")
DUNDER_RE = re.compile(r"__")
ATTR_CALL_RE = re.compile(r"[A-Za-z_]\s*\.\s*[A-Za-z_]")


class UnsafeExpressionError(ValueError):
    """Raised when input contains disallowed syntax or code-injection tokens."""


class MathSyntaxError(ValueError):
    """Raised when mathematical syntax cannot be parsed."""


class DomainError(ValueError):
    """Raised when an expression is undefined at a numeric assignment (e.g. 1/0, log(-1))."""


class ExprNode:
    """Base AST node."""

    def to_str(self) -> str:
        raise NotImplementedError


@dataclass(frozen=True)
class NumberNode(ExprNode):
    value: float
    raw: str = ""

    def to_str(self) -> str:
        if self.raw:
            return self.raw
        if float(self.value).is_integer():
            return str(int(self.value))
        return repr(self.value)


@dataclass(frozen=True)
class SymbolNode(ExprNode):
    name: str

    def to_str(self) -> str:
        return self.name


@dataclass(frozen=True)
class UnaryOpNode(ExprNode):
    op: str  # '+' | '-'
    operand: ExprNode

    def to_str(self) -> str:
        if isinstance(self.operand, (BinaryOpNode, UnaryOpNode)):
            return f"{self.op}({self.operand.to_str()})"
        return f"{self.op}{self.operand.to_str()}"


@dataclass(frozen=True)
class BinaryOpNode(ExprNode):
    op: str  # '+' | '-' | '*' | '/' | '^'
    left: ExprNode
    right: ExprNode

    def to_str(self) -> str:
        l_str = self.left.to_str()
        r_str = self.right.to_str()
        if isinstance(self.left, BinaryOpNode) and _prec(self.left.op) < _prec(self.op):
            l_str = f"({l_str})"
        if isinstance(self.right, BinaryOpNode) and (
            _prec(self.right.op) < _prec(self.op)
            or (self.op in ("-", "/", "^") and _prec(self.right.op) == _prec(self.op))
        ):
            r_str = f"({r_str})"
        return f"{l_str} {self.op} {r_str}"


@dataclass(frozen=True)
class CallNode(ExprNode):
    func: str
    arg: ExprNode

    def to_str(self) -> str:
        return f"{self.func}({self.arg.to_str()})"


@dataclass(frozen=True)
class EquationNode(ExprNode):
    lhs: ExprNode
    rhs: ExprNode

    def to_str(self) -> str:
        return f"{self.lhs.to_str()} = {self.rhs.to_str()}"


def _prec(op: str) -> int:
    if op in ("+", "-"):
        return 1
    if op in ("*", "/"):
        return 2
    if op == "^":
        return 3
    return 0


@dataclass(frozen=True)
class Token:
    kind: str  # NUM, IDENT, CMD, OP, LPAREN, RPAREN, LBRACE, RBRACE, LABS, RABS, BAR, EQ, COMMA, EOF
    value: str
    pos: int


def _validate_raw_safety(text: str) -> None:
    if not text or not text.strip():
        raise MathSyntaxError("Empty mathematical expression.")
    if len(text) > 4096:
        raise UnsafeExpressionError("Expression exceeds maximum allowed length (4096 chars).")
    if DUNDER_RE.search(text):
        raise UnsafeExpressionError("Rejected dunder identifier ('__') in expression.")
    if FORBIDDEN_CHARS_RE.search(text):
        raise UnsafeExpressionError("Rejected forbidden punctuation or injection character in expression.")
    if ATTR_CALL_RE.search(text):
        raise UnsafeExpressionError("Rejected attribute access ('obj.attr') in expression.")
    if "=>" in text or ":=" in text:
        raise UnsafeExpressionError("Rejected assignment operator.")


def _preprocess_latex(text: str) -> str:
    s = text.strip()
    # Strip surrounding $...$ or $$...$$ or \[...\]
    if s.startswith("$$") and s.endswith("$$") and len(s) >= 4:
        s = s[2:-2].strip()
    elif s.startswith("$") and s.endswith("$") and len(s) >= 2:
        s = s[1:-1].strip()
    elif s.startswith(r"\[") and s.endswith(r"\]") and len(s) >= 4:
        s = s[2:-2].strip()

    # Strip trailing TeX punctuation
    s = s.rstrip(".,;")

    # Remove display/spacing macros
    for noise in (r"\displaystyle", r"\,", r"\;", r"\:", r"\!", r"\quad", r"\qquad"):
        s = s.replace(noise, " ")

    # Replace \left and \right pairs
    s = s.replace(r"\left(", "(").replace(r"\right)", ")")
    s = s.replace(r"\left[", "(").replace(r"\right]", ")")
    s = s.replace(r"\left\{", "{").replace(r"\right\}", "}")
    s = s.replace(r"\left|", "<<LABS>>").replace(r"\right|", "<<RABS>>")

    # Replace binary LaTeX operators
    s = s.replace(r"\cdot", " * ").replace(r"\times", " * ").replace(r"\div", " / ")
    s = s.replace(r"\equiv", "=").replace(r"\approx", "=")
    s = s.replace("**", "^")
    # Normalize trig/log powers such as \sin^2(x) or sin^{2}(x) -> (sin(x))^2
    s = re.sub(
        r"\\?(sin|cos|tan|sinh|cosh|tanh)\s*\^\s*\{?([0-9]+)\}?\s*\(([^()]+)\)",
        r"(\1(\3))^\2",
        s,
    )
    return s


def tokenize(text: str) -> list[Token]:
    _validate_raw_safety(text)
    s = _preprocess_latex(text)
    tokens: list[Token] = []
    i = 0
    n = len(s)

    while i < n:
        ch = s[i]
        if ch.isspace():
            i += 1
            continue

        if s.startswith("<<LABS>>", i):
            tokens.append(Token("LABS", "|", i))
            i += 8
            continue
        if s.startswith("<<RABS>>", i):
            tokens.append(Token("RABS", "|", i))
            i += 8
            continue

        if ch == "\\":
            j = i + 1
            while j < n and s[j].isalpha():
                j += 1
            cmd = s[i + 1 : j]
            if not cmd:
                raise MathSyntaxError(f"Stray backslash at position {i}.")
            if cmd in ("frac", "dfrac", "tfrac"):
                tokens.append(Token("CMD", "frac", i))
            elif cmd == "sqrt":
                tokens.append(Token("CMD", "sqrt", i))
            elif cmd in ALLOWED_FUNCTIONS:
                tokens.append(Token("IDENT", cmd, i))
            elif cmd in GREEK_MAP:
                tokens.append(Token("IDENT", GREEK_MAP[cmd], i))
            elif cmd in ("mathrm", "text", "operatorname"):
                # Skip wrapper command name and let braced text parse or reject
                i = j
                continue
            else:
                raise UnsafeExpressionError(f"Unsupported or disallowed LaTeX command: \\{cmd}")
            i = j
            continue

        if ch.isdigit() or (ch == "." and i + 1 < n and s[i + 1].isdigit()):
            j = i
            saw_dot = False
            while j < n and (s[j].isdigit() or (s[j] == "." and not saw_dot)):
                if s[j] == ".":
                    saw_dot = True
                j += 1
            # Scientific notation e.g. 1e-6 or 2.5E+3
            if j < n and s[j] in ("e", "E"):
                k = j + 1
                if k < n and s[k] in ("+", "-"):
                    k += 1
                if k < n and s[k].isdigit():
                    while k < n and s[k].isdigit():
                        k += 1
                    j = k
            num_str = s[i:j]
            tokens.append(Token("NUM", num_str, i))
            i = j
            continue

        if ch.isalpha():
            j = i
            while j < n and (s[j].isalnum() or s[j] == "_"):
                j += 1
            ident = s[i:j]
            # Handle LaTeX braced subscript like x_{max}
            if ident.endswith("_") and j < n and s[j] == "{":
                close = s.find("}", j + 1)
                if close == -1:
                    raise MathSyntaxError(f"Unclosed subscript brace at position {j}.")
                sub = s[j + 1 : close].strip()
                if not re.fullmatch(r"[A-Za-z0-9_]+", sub):
                    raise UnsafeExpressionError(f"Invalid subscript '{sub}'.")
                ident = ident + sub
                j = close + 1
            if ident.lower() in FORBIDDEN_KEYWORDS:
                raise UnsafeExpressionError(f"Rejected forbidden keyword '{ident}' in expression.")
            if "__" in ident:
                raise UnsafeExpressionError(f"Rejected dunder identifier '{ident}'.")
            tokens.append(Token("IDENT", ident, i))
            i = j
            continue

        if ch in "+-*/^":
            tokens.append(Token("OP", ch, i))
            i += 1
            continue
        if ch == "(":
            tokens.append(Token("LPAREN", ch, i))
            i += 1
            continue
        if ch == ")":
            tokens.append(Token("RPAREN", ch, i))
            i += 1
            continue
        if ch == "{":
            tokens.append(Token("LBRACE", ch, i))
            i += 1
            continue
        if ch == "}":
            tokens.append(Token("RBRACE", ch, i))
            i += 1
            continue
        if ch == "|":
            tokens.append(Token("BAR", ch, i))
            i += 1
            continue
        if ch == "=":
            tokens.append(Token("EQ", ch, i))
            i += 1
            continue
        if ch == ",":
            tokens.append(Token("COMMA", ch, i))
            i += 1
            continue

        raise UnsafeExpressionError(f"Unsupported character '{ch}' at position {i}.")

    tokens.append(Token("EOF", "", n))
    return tokens


class _Parser:
    def __init__(self, tokens: list[Token]) -> None:
        self.tokens = tokens
        self.pos = 0

    def peek(self, offset: int = 0) -> Token:
        idx = self.pos + offset
        if idx >= len(self.tokens):
            return self.tokens[-1]
        return self.tokens[idx]

    def consume(self, expected_kind: str | None = None) -> Token:
        tok = self.peek()
        if expected_kind is not None and tok.kind != expected_kind:
            raise MathSyntaxError(f"Expected {expected_kind} at position {tok.pos}, got {tok.kind} ('{tok.value}').")
        self.pos += 1
        return tok

    def parse_top(self) -> ExprNode:
        lhs = self.parse_expr()
        if self.peek().kind == "EQ":
            self.consume("EQ")
            rhs = self.parse_expr()
            if self.peek().kind == "EQ":
                raise MathSyntaxError("Multiple '=' signs in a single equation are not supported.")
            if self.peek().kind != "EOF":
                raise MathSyntaxError(f"Unexpected trailing token '{self.peek().value}' at position {self.peek().pos}.")
            return EquationNode(lhs=lhs, rhs=rhs)
        if self.peek().kind != "EOF":
            raise MathSyntaxError(f"Unexpected trailing token '{self.peek().value}' at position {self.peek().pos}.")
        return lhs

    def parse_expr(self) -> ExprNode:
        node = self.parse_term()
        while self.peek().kind == "OP" and self.peek().value in ("+", "-"):
            op = self.consume().value
            right = self.parse_term()
            node = BinaryOpNode(op=op, left=node, right=right)
        return node

    def _starts_implicit_factor(self) -> bool:
        tok = self.peek()
        return tok.kind in ("NUM", "IDENT", "CMD", "LPAREN", "LBRACE", "LABS")

    def parse_term(self) -> ExprNode:
        node = self.parse_unary()
        while True:
            tok = self.peek()
            if tok.kind == "OP" and tok.value in ("*", "/"):
                op = self.consume().value
                right = self.parse_unary()
                node = BinaryOpNode(op=op, left=node, right=right)
            elif self._starts_implicit_factor():
                # Implicit multiplication: 2x, 2(x+1), (a+b)(a-b), m v
                right = self.parse_unary()
                node = BinaryOpNode(op="*", left=node, right=right)
            else:
                break
        return node

    def parse_unary(self) -> ExprNode:
        if self.peek().kind == "OP" and self.peek().value in ("+", "-"):
            op = self.consume().value
            operand = self.parse_unary()
            if op == "+":
                return operand
            if isinstance(operand, NumberNode):
                return NumberNode(value=-operand.value, raw=f"-{operand.raw}" if operand.raw else "")
            return UnaryOpNode(op="-", operand=operand)
        return self.parse_power()

    def parse_power(self) -> ExprNode:
        base = self.parse_primary()
        if self.peek().kind == "OP" and self.peek().value == "^":
            self.consume("OP")
            # Power is right-associative and allows unary sign like x^-2 or e^{-x}
            exp = self.parse_unary()
            return BinaryOpNode(op="^", left=base, right=exp)
        return base

    def _parse_braced_or_primary(self) -> ExprNode:
        if self.peek().kind == "LBRACE":
            self.consume("LBRACE")
            inner = self.parse_expr()
            self.consume("RBRACE")
            return inner
        if self.peek().kind == "LPAREN":
            self.consume("LPAREN")
            inner = self.parse_expr()
            self.consume("RPAREN")
            return inner
        return self.parse_primary()

    def parse_primary(self) -> ExprNode:
        tok = self.peek()

        if tok.kind == "NUM":
            self.consume()
            return NumberNode(value=float(tok.value), raw=tok.value)

        if tok.kind == "LPAREN":
            self.consume("LPAREN")
            inner = self.parse_expr()
            self.consume("RPAREN")
            return inner

        if tok.kind == "LBRACE":
            self.consume("LBRACE")
            inner = self.parse_expr()
            self.consume("RBRACE")
            return inner

        if tok.kind == "LABS":
            self.consume("LABS")
            inner = self.parse_expr()
            self.consume("RABS")
            return CallNode(func="abs", arg=inner)

        if tok.kind == "BAR":
            self.consume("BAR")
            inner = self.parse_expr()
            self.consume("BAR")
            return CallNode(func="abs", arg=inner)

        if tok.kind == "CMD":
            cmd = self.consume("CMD").value
            if cmd == "frac":
                num = self._parse_braced_or_primary()
                den = self._parse_braced_or_primary()
                return BinaryOpNode(op="/", left=num, right=den)
            if cmd == "sqrt":
                arg = self._parse_braced_or_primary()
                return CallNode(func="sqrt", arg=arg)
            raise MathSyntaxError(f"Unhandled LaTeX command '{cmd}'.")

        if tok.kind == "IDENT":
            name = self.consume("IDENT").value
            if name in ALLOWED_FUNCTIONS:
                if self.peek().kind in ("LPAREN", "LBRACE"):
                    arg = self._parse_braced_or_primary()
                    return CallNode(func=name, arg=arg)
                # LaTeX style without parens e.g. \sin x or \ln x
                if self.peek().kind in ("NUM", "IDENT", "CMD"):
                    arg = self.parse_primary()
                    return CallNode(func=name, arg=arg)
                raise MathSyntaxError(f"Function '{name}' requires an argument.")
            if self.peek().kind == "LPAREN":
                raise UnsafeExpressionError(
                    f"Call to unknown or disallowed function '{name}(...)'."
                )
            return SymbolNode(name=name)

        raise MathSyntaxError(f"Unexpected token {tok.kind} ('{tok.value}') at position {tok.pos}.")


def parse_expression(text: str) -> ExprNode:
    """Parse an ASCII or LaTeX scalar expression into a safe ExprNode."""
    node = parse_math(text)
    if isinstance(node, EquationNode):
        raise MathSyntaxError("Expected a scalar expression, got an equation ('=').")
    return node


def parse_equation(text: str) -> EquationNode:
    """Parse an ASCII or LaTeX equation `lhs = rhs` into an EquationNode."""
    node = parse_math(text)
    if not isinstance(node, EquationNode):
        raise MathSyntaxError("Expected an equation containing '=' (`lhs = rhs`).")
    return node


def parse_math(text: str) -> ExprNode:
    """Parse either an equation (`lhs = rhs`) or scalar expression."""
    tokens = tokenize(text)
    return _Parser(tokens).parse_top()


def extract_symbols(node: ExprNode) -> list[str]:
    """Return sorted unique variable names in an AST (excluding pi and e)."""
    found: set[str] = set()

    def _walk(cur: ExprNode) -> None:
        if isinstance(cur, SymbolNode):
            if cur.name not in ALLOWED_CONSTANTS:
                found.add(cur.name)
        elif isinstance(cur, UnaryOpNode):
            _walk(cur.operand)
        elif isinstance(cur, BinaryOpNode):
            _walk(cur.left)
            _walk(cur.right)
        elif isinstance(cur, CallNode):
            _walk(cur.arg)
        elif isinstance(cur, EquationNode):
            _walk(cur.lhs)
            _walk(cur.rhs)

    _walk(node)
    return sorted(found)


def extract_denominators(node: ExprNode) -> list[ExprNode]:
    """Return all denominator AST subexpressions occurring in divisions or negative powers."""
    dens: list[ExprNode] = []

    def _walk(cur: ExprNode) -> None:
        if isinstance(cur, BinaryOpNode):
            if cur.op == "/":
                dens.append(cur.right)
            elif cur.op == "^" and isinstance(cur.right, NumberNode) and cur.right.value < 0:
                dens.append(cur.left)
            elif cur.op == "^" and isinstance(cur.right, UnaryOpNode) and cur.right.op == "-":
                dens.append(cur.left)
            _walk(cur.left)
            _walk(cur.right)
        elif isinstance(cur, UnaryOpNode):
            _walk(cur.operand)
        elif isinstance(cur, CallNode):
            if cur.func == "tan":
                dens.append(CallNode("cos", cur.arg))
            _walk(cur.arg)
        elif isinstance(cur, EquationNode):
            _walk(cur.lhs)
            _walk(cur.rhs)

    _walk(node)
    return dens


def extract_domain_calls(node: ExprNode) -> list[CallNode]:
    """Return all calls with domain restrictions (sqrt, log, ln, tan, arcsin, arccos)."""
    calls: list[CallNode] = []

    def _walk(cur: ExprNode) -> None:
        if isinstance(cur, CallNode):
            if cur.func in ("sqrt", "log", "ln", "tan", "arcsin", "arccos"):
                calls.append(cur)
            _walk(cur.arg)
        elif isinstance(cur, UnaryOpNode):
            _walk(cur.operand)
        elif isinstance(cur, BinaryOpNode):
            _walk(cur.left)
            _walk(cur.right)
        elif isinstance(cur, EquationNode):
            _walk(cur.lhs)
            _walk(cur.rhs)

    _walk(node)
    return calls


def evaluate_ast(node: ExprNode, env: dict[str, float]) -> float:
    """Safely evaluate a parsed AST under a numeric variable environment."""
    if isinstance(node, NumberNode):
        return float(node.value)
    if isinstance(node, SymbolNode):
        if node.name in ALLOWED_CONSTANTS:
            return float(ALLOWED_CONSTANTS[node.name])
        if node.name not in env:
            raise DomainError(f"Unbound symbol '{node.name}'.")
        return float(env[node.name])
    if isinstance(node, UnaryOpNode):
        val = evaluate_ast(node.operand, env)
        return -val if node.op == "-" else val
    if isinstance(node, BinaryOpNode):
        lval = evaluate_ast(node.left, env)
        rval = evaluate_ast(node.right, env)
        if node.op == "+":
            res = lval + rval
        elif node.op == "-":
            res = lval - rval
        elif node.op == "*":
            res = lval * rval
        elif node.op == "/":
            if abs(rval) == 0.0:
                raise DomainError("Division by zero.")
            res = lval / rval
        elif node.op == "^":
            if lval == 0.0 and rval <= 0.0:
                raise DomainError("Zero raised to non-positive power.")
            if lval < 0.0 and not float(rval).is_integer():
                raise DomainError("Negative base raised to non-integer exponent over reals.")
            try:
                res = math.pow(lval, rval)
            except (OverflowError, ValueError) as err:
                raise DomainError(f"Power domain/overflow error: {err}") from err
        else:
            raise DomainError(f"Unknown operator '{node.op}'.")
        if not math.isfinite(res):
            raise DomainError("Non-finite arithmetic result.")
        return float(res)
    if isinstance(node, CallNode):
        aval = evaluate_ast(node.arg, env)
        fn = node.func
        try:
            if fn == "sqrt":
                if aval < 0.0:
                    raise DomainError(f"sqrt({aval}) is undefined over reals.")
                res = math.sqrt(aval)
            elif fn in ("log", "ln"):
                if aval <= 0.0:
                    raise DomainError(f"{fn}({aval}) requires strictly positive argument.")
                res = math.log(aval)
            elif fn == "exp":
                res = math.exp(aval)
            elif fn == "sin":
                res = math.sin(aval)
            elif fn == "cos":
                res = math.cos(aval)
            elif fn == "tan":
                if abs(math.cos(aval)) < 1e-12:
                    raise DomainError("tan(pi/2 + k*pi) pole encountered.")
                res = math.tan(aval)
            elif fn == "abs":
                res = abs(aval)
            elif fn == "arcsin":
                if abs(aval) > 1.0:
                    raise DomainError(f"arcsin({aval}) outside [-1, 1].")
                res = math.asin(aval)
            elif fn == "arccos":
                if abs(aval) > 1.0:
                    raise DomainError(f"arccos({aval}) outside [-1, 1].")
                res = math.acos(aval)
            elif fn == "arctan":
                res = math.atan(aval)
            elif fn == "sinh":
                res = math.sinh(aval)
            elif fn == "cosh":
                res = math.cosh(aval)
            elif fn == "tanh":
                res = math.tanh(aval)
            elif fn == "floor":
                res = float(math.floor(aval))
            elif fn == "ceil":
                res = float(math.ceil(aval))
            else:
                raise DomainError(f"Unknown function '{fn}'.")
        except (OverflowError, ValueError) as err:
            raise DomainError(f"{fn}({aval}) domain/overflow error: {err}") from err
        if not math.isfinite(res):
            raise DomainError(f"{fn} produced non-finite result.")
        return float(res)
    raise DomainError(f"Cannot evaluate AST node {type(node).__name__}.")


def load_steps_from_target(target: str | Path) -> tuple[list[StepInput], list[str], dict[str, str], dict[str, Any]]:
    """Load steps, global assumptions, units map, and metadata from JSON, .tex, or inline equation."""
    p = Path(str(target))
    if p.is_file():
        suffix = p.suffix.lower()
        if suffix == ".json":
            raw = json.loads(p.read_text(encoding="utf-8"))
            global_assump = list(raw.get("assumptions", []))
            global_units = dict(raw.get("units_map", raw.get("units", {})))
            steps: list[StepInput] = []
            for idx, item in enumerate(raw.get("steps", []), start=1):
                sid = str(item.get("id", item.get("step_id", f"S{idx:02d}")))
                title = str(item.get("title", f"Step {idx}"))
                if "lhs" in item and "rhs" in item:
                    lhs = str(item["lhs"])
                    rhs = str(item["rhs"])
                elif "equation" in item or "expr" in item:
                    eq = parse_equation(str(item.get("equation", item.get("expr"))))
                    lhs, rhs = eq.lhs.to_str(), eq.rhs.to_str()
                else:
                    raise MathSyntaxError(f"Step {sid} missing 'lhs'/'rhs' or 'equation'.")
                steps.append(
                    StepInput(
                        step_id=sid,
                        title=title,
                        lhs=lhs,
                        rhs=rhs,
                        assumptions=list(item.get("assumptions", [])),
                        units=dict(item.get("units", {})),
                        kind=str(item.get("kind", "identity")),
                    )
                )
            return steps, global_assump, global_units, raw

        if suffix == ".tex":
            return _extract_steps_from_tex(p), [], {}, {"source": str(p)}

        raise MathSyntaxError(f"Unsupported file extension '{suffix}'. Expected .json, .tex, or inline equation.")

    # Inline equation string
    eq = parse_equation(str(target))
    return (
        [StepInput(step_id="S01", title="Inline Check", lhs=eq.lhs.to_str(), rhs=eq.rhs.to_str())],
        [],
        {},
        {"source": "inline"},
    )


def _extract_steps_from_tex(path: Path) -> list[StepInput]:
    """Extract equations and optional `% mathcheck: assume ...` annotations from a .tex file."""
    text = path.read_text(encoding="utf-8")
    lines = text.splitlines()
    steps: list[StepInput] = []
    pending_assumptions: list[str] = []
    pending_units: dict[str, str] = {}
    pending_title: str | None = None
    step_idx = 0

    for lineno, raw_line in enumerate(lines, start=1):
        line = raw_line.strip()
        if not line:
            continue
        if line.startswith("%"):
            comment = line[1:].strip()
            if comment.lower().startswith("mathcheck:"):
                directive = comment.split(":", 1)[1].strip()
                if directive.lower().startswith("assume "):
                    pending_assumptions.extend(
                        [a.strip() for a in directive[7:].split(";") if a.strip()]
                    )
                elif directive.lower().startswith("title "):
                    pending_title = directive[6:].strip()
                elif directive.lower().startswith("units "):
                    try:
                        pending_units.update(json.loads(directive[6:].strip()))
                    except json.JSONDecodeError:
                        pass
            continue

        # Strip LaTeX alignment &, line breaks \\, labels, and inline comments
        if "%" in line:
            line = line.split("%", 1)[0].strip()
        for env_tok in (
            r"\begin{equation}",
            r"\end{equation}",
            r"\begin{equation*}",
            r"\end{equation*}",
            r"\begin{align}",
            r"\end{align}",
            r"\begin{align*}",
            r"\end{align*}",
            r"\[",
            r"\]",
        ):
            line = line.replace(env_tok, " ")
        line = re.sub(r"\\label\{[^}]*\}", "", line)
        line = line.replace("&", " ").replace(r"\\", " ").strip().rstrip(".,;")
        if "=" not in line:
            continue
        # Handle $...$ wrappers
        if line.startswith("$") and line.endswith("$"):
            line = line.strip("$").strip()
        try:
            eq = parse_equation(line)
        except ValueError:
            continue
        step_idx += 1
        steps.append(
            StepInput(
                step_id=f"T{step_idx:02d}",
                title=pending_title or f"Manuscript Line {lineno}",
                lhs=eq.lhs.to_str(),
                rhs=eq.rhs.to_str(),
                assumptions=list(pending_assumptions),
                units=dict(pending_units),
                line=lineno,
            )
        )
        pending_assumptions.clear()
        pending_units.clear()
        pending_title = None

    if not steps:
        raise MathSyntaxError(f"No valid equations found in {path}.")
    return steps
