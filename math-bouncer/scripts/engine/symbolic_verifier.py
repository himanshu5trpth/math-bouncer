"""Pure-Python canonical multivariate rational normalizer, rewriter, and assumption tracker.

Supports optional `sympy` delegation via safe AST-to-SymPy translation (never sympify/eval).
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from fractions import Fraction
from typing import Any

from .models import (
    Assumption,
    StepInput,
    VERDICT_COUNTEREXAMPLE,
    VERDICT_INCONCLUSIVE,
    VERDICT_MISSING_ASSUMPTION,
    VERDICT_PROVED,
)
from .safe_math_parser import (
    BinaryOpNode,
    CallNode,
    DomainError,
    ExprNode,
    NumberNode,
    SymbolNode,
    UnaryOpNode,
    extract_denominators,
    extract_domain_calls,
    parse_expression,
)

try:
    import sympy as _sympy  # type: ignore

    HAS_SYMPY = True
except ImportError:
    _sympy = None
    HAS_SYMPY = False


Monomial = tuple[tuple[str, int], ...]
ONE_MONOMIAL: Monomial = ()


def _mul_monomial(a: Monomial, b: Monomial) -> Monomial:
    counts: dict[str, int] = dict(a)
    for var, exp in b:
        counts[var] = counts.get(var, 0) + exp
    return tuple(sorted((k, v) for k, v in counts.items() if v != 0))


class _Poly:
    """Exact multivariate polynomial over Q (Fraction)."""

    __slots__ = ("terms",)

    def __init__(self, terms: dict[Monomial, Fraction] | None = None) -> None:
        cleaned: dict[Monomial, Fraction] = {}
        if terms:
            for mon, coeff in terms.items():
                if coeff != 0:
                    cleaned[mon] = coeff
        self.terms = cleaned

    @classmethod
    def zero(cls) -> _Poly:
        return cls({})

    @classmethod
    def const(cls, value: Fraction | int | float) -> _Poly:
        frac = Fraction(value) if isinstance(value, (int, Fraction)) else Fraction(str(value))
        return cls({ONE_MONOMIAL: frac}) if frac != 0 else cls.zero()

    @classmethod
    def var(cls, name: str) -> _Poly:
        return cls({((name, 1),): Fraction(1)})

    def is_zero(self) -> bool:
        return len(self.terms) == 0

    def is_constant(self) -> Fraction | None:
        if not self.terms:
            return Fraction(0)
        if len(self.terms) == 1 and ONE_MONOMIAL in self.terms:
            return self.terms[ONE_MONOMIAL]
        return None

    def is_always_nonneg(self) -> bool:
        """True if every monomial has all even exponents and positive coefficient."""
        if not self.terms:
            return True
        for mon, coeff in self.terms.items():
            if coeff < 0:
                return False
            if any(exp % 2 != 0 for _, exp in mon):
                return False
        return True

    def is_always_positive(self) -> bool:
        """True if always nonneg and constant term > 0."""
        if not self.is_always_nonneg():
            return False
        return self.terms.get(ONE_MONOMIAL, Fraction(0)) > 0

    def __add__(self, other: _Poly) -> _Poly:
        out = dict(self.terms)
        for mon, coeff in other.terms.items():
            out[mon] = out.get(mon, Fraction(0)) + coeff
        return _Poly(out)

    def __sub__(self, other: _Poly) -> _Poly:
        out = dict(self.terms)
        for mon, coeff in other.terms.items():
            out[mon] = out.get(mon, Fraction(0)) - coeff
        return _Poly(out)

    def __neg__(self) -> _Poly:
        return _Poly({m: -c for m, c in self.terms.items()})

    def __mul__(self, other: _Poly) -> _Poly:
        if self.is_zero() or other.is_zero():
            return _Poly.zero()
        out: dict[Monomial, Fraction] = {}
        for m1, c1 in self.terms.items():
            for m2, c2 in other.terms.items():
                m = _mul_monomial(m1, m2)
                out[m] = out.get(m, Fraction(0)) + c1 * c2
        return _Poly(out)

    def pow_int(self, exp: int) -> _Poly:
        if exp < 0:
            raise ValueError("Negative exponent for polynomial")
        result = _Poly.const(1)
        base = self
        e = exp
        while e > 0:
            if e & 1:
                result = result * base
            base = base * base
            e >>= 1
        return result

    def proportional_ratio(self, other: _Poly) -> Fraction | None:
        """If self == k * other for non-zero rational k, return k; else None."""
        if self.is_zero() or other.is_zero():
            return None
        if set(self.terms.keys()) != set(other.terms.keys()):
            return None
        ratio: Fraction | None = None
        for mon, c1 in self.terms.items():
            c2 = other.terms[mon]
            cur = c1 / c2
            if ratio is None:
                ratio = cur
            elif cur != ratio:
                return None
        return ratio

    def __eq__(self, other: object) -> bool:
        return isinstance(other, _Poly) and self.terms == other.terms


class _Rat:
    """Exact multivariate rational expression num / den."""

    __slots__ = ("num", "den")

    def __init__(self, num: _Poly, den: _Poly | None = None) -> None:
        if den is None:
            den = _Poly.const(1)
        if den.is_zero():
            raise DomainError("Symbolic division by identically zero denominator.")
        if num.is_zero():
            self.num = _Poly.zero()
            self.den = _Poly.const(1)
            return
        # Normalize constant denominator or proportional numerator/denominator
        c_den = den.is_constant()
        if c_den is not None:
            self.num = _Poly({m: c / c_den for m, c in num.terms.items()})
            self.den = _Poly.const(1)
            return
        ratio = num.proportional_ratio(den)
        if ratio is not None:
            self.num = _Poly.const(ratio)
            self.den = _Poly.const(1)
            return
        # Factor out common monomial and leading-term rational scaling
        common_vars: dict[str, int] = {}
        all_mons = list(num.terms.keys()) + list(den.terms.keys())
        if all_mons:
            first = dict(all_mons[0])
            for var, exp in first.items():
                min_e = min(dict(m).get(var, 0) for m in all_mons)
                if min_e > 0:
                    common_vars[var] = min_e
        if common_vars:
            num = _strip_monomial(num, common_vars)
            den = _strip_monomial(den, common_vars)
        quot = _poly_exact_div(num, den)
        if quot is not None:
            self.num = quot
            self.den = _Poly.const(1)
            return
        self.num = num
        self.den = den

    def __add__(self, other: _Rat) -> _Rat:
        if self.den == other.den:
            return _Rat(self.num + other.num, self.den)
        return _Rat(self.num * other.den + other.num * self.den, self.den * other.den)

    def __sub__(self, other: _Rat) -> _Rat:
        if self.den == other.den:
            return _Rat(self.num - other.num, self.den)
        return _Rat(self.num * other.den - other.num * self.den, self.den * other.den)

    def __neg__(self) -> _Rat:
        return _Rat(-self.num, self.den)

    def __mul__(self, other: _Rat) -> _Rat:
        return _Rat(self.num * other.num, self.den * other.den)

    def __truediv__(self, other: _Rat) -> _Rat:
        return _Rat(self.num * other.den, self.den * other.num)

    def pow_int(self, exp: int) -> _Rat:
        if exp == 0:
            return _Rat(_Poly.const(1))
        if exp > 0:
            return _Rat(self.num.pow_int(exp), self.den.pow_int(exp))
        return _Rat(self.den.pow_int(-exp), self.num.pow_int(-exp))


def _poly_exact_div(num: _Poly, den: _Poly) -> _Poly | None:
    """Return exact quotient num / den in Q[vars] if den divides num cleanly, else None."""
    if den.is_zero():
        return None
    if num.is_zero():
        return _Poly.zero()
    all_vars = sorted({v for m in list(num.terms) + list(den.terms) for v, _ in m})

    def _order_key(mon: Monomial) -> tuple[int, ...]:
        d = dict(mon)
        deg = sum(d.values())
        return (deg, *(d.get(v, 0) for v in all_vars))

    lm_d = max(den.terms.keys(), key=_order_key)
    lc_d = den.terms[lm_d]
    lm_d_dict = dict(lm_d)

    rem = num
    quot_terms: dict[Monomial, Fraction] = {}
    for _ in range(64):
        if rem.is_zero():
            return _Poly(quot_terms)
        lm_r = max(rem.terms.keys(), key=_order_key)
        lc_r = rem.terms[lm_r]
        lm_r_dict = dict(lm_r)
        if any(lm_r_dict.get(v, 0) < e for v, e in lm_d_dict.items()):
            return None
        q_dict = {v: lm_r_dict[v] - lm_d_dict.get(v, 0) for v in lm_r_dict}
        q_mon = tuple(sorted((v, e) for v, e in q_dict.items() if e > 0))
        q_coeff = lc_r / lc_d
        quot_terms[q_mon] = quot_terms.get(q_mon, Fraction(0)) + q_coeff
        rem = rem - (_Poly({q_mon: q_coeff}) * den)
    return None


def _strip_monomial(poly: _Poly, common: dict[str, int]) -> _Poly:
    out: dict[Monomial, Fraction] = {}
    for mon, coeff in poly.terms.items():
        d = dict(mon)
        for v, e in common.items():
            d[v] = d[v] - e
        new_mon = tuple(sorted((k, v) for k, v in d.items() if v != 0))
        out[new_mon] = coeff
    return _Poly(out)


class _NonRationalTerm(Exception):
    """Raised when an expression contains non-integer powers or unhandled algebraic structure."""


def _ast_to_poly_or_none(node: ExprNode) -> _Poly | None:
    try:
        rat = _ast_to_rat(node)
    except (_NonRationalTerm, DomainError):
        return None
    if rat.den.is_constant() == Fraction(1):
        return rat.num
    return None


def _ast_to_rat(node: ExprNode) -> _Rat:
    if isinstance(node, NumberNode):
        return _Rat(_Poly.const(node.value))
    if isinstance(node, SymbolNode):
        if node.name in ("pi", "e"):
            return _Rat(_Poly.var(f"__const_{node.name}"))
        return _Rat(_Poly.var(node.name))
    if isinstance(node, UnaryOpNode):
        val = _ast_to_rat(node.operand)
        return -val if node.op == "-" else val
    if isinstance(node, BinaryOpNode):
        left = _ast_to_rat(node.left)
        if node.op == "+":
            return left + _ast_to_rat(node.right)
        if node.op == "-":
            return left - _ast_to_rat(node.right)
        if node.op == "*":
            return left * _ast_to_rat(node.right)
        if node.op == "/":
            return left / _ast_to_rat(node.right)
        if node.op == "^":
            right = _ast_to_rat(node.right)
            c = right.num.is_constant() if right.den.is_constant() == Fraction(1) else None
            if c is not None and c.denominator == 1 and abs(int(c)) <= 24:
                return left.pow_int(int(c))
            # Treat symbolic power as canonical opaque atom if needed
            atom = f"__pow_{_canonical_key(node.left)}__{_canonical_key(node.right)}"
            return _Rat(_Poly.var(atom))
        raise _NonRationalTerm(node.op)
    if isinstance(node, CallNode):
        # Canonicalize inner argument first when possible so equivalent inner expressions unify
        inner_canon = _canonical_key(node.arg)
        fn = "log" if node.func == "ln" else node.func
        return _Rat(_Poly.var(f"__call_{fn}__{inner_canon}"))
    raise _NonRationalTerm(type(node).__name__)


def _canonical_key(node: ExprNode) -> str:
    try:
        rat = _ast_to_rat(node)
        num_s = ";".join(f"{m}:{c}" for m, c in sorted(rat.num.terms.items()))
        den_s = ";".join(f"{m}:{c}" for m, c in sorted(rat.den.terms.items()))
        return f"R({num_s})/({den_s})"
    except (_NonRationalTerm, DomainError):
        return re.sub(r"\s+", "", node.to_str())


_ASSUMP_SPLIT_RE = re.compile(r"(<=|>=|!=|<|>|=)")
_SET_ASSUMP_RE = re.compile(r"^([A-Za-z][A-Za-z0-9_]*)\s+in\s+(.+)$")


class AssumptionSet:
    """Tracks parsed domain assumptions and checks implication queries."""

    def __init__(self, raw_items: list[str] | None = None) -> None:
        self.raw_items: list[str] = []
        self.parsed: list[Assumption] = []
        self._positive_polys: list[_Poly] = []
        self._nonneg_polys: list[_Poly] = []
        self._nonzero_polys: list[_Poly] = []
        if raw_items:
            for item in raw_items:
                self.add(item)

    def add(self, text: str) -> None:
        for chunk in re.split(r"[;,]", text):
            raw = chunk.strip()
            if not raw:
                continue
            self.raw_items.append(raw)
            self._parse_one(raw)

    def _parse_one(self, raw: str) -> None:
        # Handle set membership shorthands like "x in R_{>0}", "x in R+", "n in Z+"
        m_set = _SET_ASSUMP_RE.match(raw)
        if m_set:
            var, domain = m_set.group(1), m_set.group(2).replace(" ", "")
            if domain in ("R_{>0}", "R_+", "R+", "Z+", "Z_{>0}", "N"):
                raw_norm = f"{var} > 0"
            elif domain in ("R_{>=0}", "R0+", "Z_{>=0}", "N0"):
                raw_norm = f"{var} >= 0"
            elif domain in ("R\\{0}", "R-{0}", "R*"):
                raw_norm = f"{var} != 0"
            elif domain in ("R_{<0}", "R-"):
                raw_norm = f"{var} < 0"
            else:
                self.parsed.append(Assumption(raw=raw, lhs=var, op="in", rhs=domain, symbols=[var]))
                return
            raw = raw_norm

        parts = _ASSUMP_SPLIT_RE.split(raw, maxsplit=1)
        if len(parts) != 3:
            return
        lhs_s, op, rhs_s = parts[0].strip(), parts[1].strip(), parts[2].strip()
        try:
            lhs_ast = parse_expression(lhs_s)
            rhs_ast = parse_expression(rhs_s)
        except ValueError:
            return

        diff_poly = _ast_to_poly_or_none(BinaryOpNode("-", lhs_ast, rhs_ast))
        syms = sorted(set(re.findall(r"[A-Za-z][A-Za-z0-9_]*", lhs_s + " " + rhs_s)) - {"pi", "e"})
        self.parsed.append(Assumption(raw=raw, lhs=lhs_s, op=op, rhs=rhs_s, symbols=syms))
        if diff_poly is None:
            return
        if op == ">":
            self._positive_polys.append(diff_poly)
            self._nonneg_polys.append(diff_poly)
            self._nonzero_polys.append(diff_poly)
        elif op == ">=":
            self._nonneg_polys.append(diff_poly)
        elif op == "<":
            neg_p = -diff_poly
            self._positive_polys.append(neg_p)
            self._nonneg_polys.append(neg_p)
            self._nonzero_polys.append(neg_p)
        elif op == "<=":
            self._nonneg_polys.append(-diff_poly)
        elif op == "!=":
            self._nonzero_polys.append(diff_poly)

    def implies_positive(self, node: ExprNode) -> bool:
        if isinstance(node, NumberNode):
            return node.value > 0
        if isinstance(node, CallNode) and node.func == "exp":
            return True
        if isinstance(node, BinaryOpNode):
            if node.op == "*" and self.implies_positive(node.left) and self.implies_positive(node.right):
                return True
            if node.op == "/" and self.implies_positive(node.left) and self.implies_positive(node.right):
                return True
            if node.op == "+" and (
                (self.implies_positive(node.left) and self.implies_nonneg(node.right))
                or (self.implies_nonneg(node.left) and self.implies_positive(node.right))
            ):
                return True
        poly = _ast_to_poly_or_none(node)
        if poly is None:
            return False
        if poly.is_always_positive():
            return True
        for p in self._positive_polys:
            ratio = poly.proportional_ratio(p)
            if ratio is not None and ratio > 0:
                return True
            # Check if poly = p + c with c > 0 (e.g. x >= 1 implies x > 0)
            diff = poly - p
            dc = diff.is_constant()
            if dc is not None and dc > 0:
                return True
        for p in self._nonneg_polys:
            diff = poly - p
            dc = diff.is_constant()
            if dc is not None and dc > 0:
                return True
        return False

    def implies_nonneg(self, node: ExprNode) -> bool:
        if isinstance(node, NumberNode):
            return node.value >= 0
        if isinstance(node, CallNode) and node.func in ("exp", "abs", "sqrt"):
            return True
        if isinstance(node, BinaryOpNode):
            if node.op == "*" and self.implies_nonneg(node.left) and self.implies_nonneg(node.right):
                return True
            if node.op == "+" and self.implies_nonneg(node.left) and self.implies_nonneg(node.right):
                return True
        if self.implies_positive(node):
            return True
        poly = _ast_to_poly_or_none(node)
        if poly is None:
            return False
        if poly.is_always_nonneg():
            return True
        for p in self._nonneg_polys:
            ratio = poly.proportional_ratio(p)
            if ratio is not None and ratio > 0:
                return True
            diff = poly - p
            dc = diff.is_constant()
            if dc is not None and dc >= 0:
                return True
        return False

    def implies_nonpos(self, node: ExprNode) -> bool:
        return self.implies_nonneg(UnaryOpNode("-", node))

    def implies_nonzero(self, node: ExprNode) -> bool:
        if isinstance(node, NumberNode):
            return node.value != 0
        if isinstance(node, CallNode) and node.func == "exp":
            return True
        if isinstance(node, CallNode) and node.func == "sqrt":
            return self.implies_positive(node.arg)
        if isinstance(node, BinaryOpNode):
            if node.op == "*" and self.implies_nonzero(node.left) and self.implies_nonzero(node.right):
                return True
            if node.op == "/" and self.implies_nonzero(node.left) and self.implies_nonzero(node.right):
                return True
            if node.op == "^":
                return self.implies_nonzero(node.left)
        if self.implies_positive(node) or self.implies_positive(UnaryOpNode("-", node)):
            return True
        poly = _ast_to_poly_or_none(node)
        if poly is None:
            return False
        if poly.is_always_positive() or (-poly).is_always_positive():
            return True
        # Check factored form e.g. x*(x-1) if it splits? Handle basic single-poly matches:
        for p in self._nonzero_polys:
            if poly.proportional_ratio(p) is not None:
                return True
        return False


def _rewrite_with_assumptions(
    node: ExprNode,
    assump: AssumptionSet,
    missing: list[str],
    assume_all_domain: bool = False,
) -> ExprNode:
    """Targeted identity rewriter tracking domain obligations for roots, logs, and trig."""
    if isinstance(node, (NumberNode, SymbolNode)):
        return node
    if isinstance(node, UnaryOpNode):
        return UnaryOpNode(node.op, _rewrite_with_assumptions(node.operand, assump, missing, assume_all_domain))
    if isinstance(node, BinaryOpNode):
        l = _rewrite_with_assumptions(node.left, assump, missing, assume_all_domain)
        r = _rewrite_with_assumptions(node.right, assump, missing, assume_all_domain)
        # (u^a)^b -> u^(a*b) for positive base or integer exponents
        if node.op == "^" and isinstance(l, BinaryOpNode) and l.op == "^":
            inner_base, inner_exp = l.left, l.right
            if isinstance(inner_exp, NumberNode) and isinstance(r, NumberNode):
                if float(inner_exp.value).is_integer() and float(r.value).is_integer():
                    return BinaryOpNode("^", inner_base, NumberNode(inner_exp.value * r.value))
                if assume_all_domain or assump.implies_positive(inner_base):
                    return BinaryOpNode("^", inner_base, BinaryOpNode("*", inner_exp, r))
                missing.append(f"{inner_base.to_str()} > 0")
        # exp(a) * exp(b) -> exp(a + b)
        if node.op == "*" and isinstance(l, CallNode) and l.func == "exp" and isinstance(r, CallNode) and r.func == "exp":
            return CallNode("exp", BinaryOpNode("+", l.arg, r.arg))
        # exp(a) / exp(b) -> exp(a - b)
        if node.op == "/" and isinstance(l, CallNode) and l.func == "exp" and isinstance(r, CallNode) and r.func == "exp":
            return CallNode("exp", BinaryOpNode("-", l.arg, r.arg))
        # sin(u)^2 + cos(u)^2 -> 1
        if node.op == "+":
            s1 = _match_trig_sq(l)
            s2 = _match_trig_sq(r)
            if s1 and s2 and {s1[0], s2[0]} == {"sin", "cos"} and _canonical_key(s1[1]) == _canonical_key(s2[1]):
                return NumberNode(1.0, "1")
        return BinaryOpNode(node.op, l, r)

    if isinstance(node, CallNode):
        arg = _rewrite_with_assumptions(node.arg, assump, missing, assume_all_domain)
        fn = "log" if node.func == "ln" else node.func

        # sqrt(u^2) -> abs(u) -> u if u >= 0 else -u if u <= 0
        if fn == "sqrt":
            sq_inner = _extract_square_base(arg)
            if sq_inner is not None:
                if assume_all_domain or assump.implies_nonneg(sq_inner):
                    return sq_inner
                if assump.implies_nonpos(sq_inner):
                    return UnaryOpNode("-", sq_inner)
                missing.append(f"{sq_inner.to_str()} >= 0")
                return CallNode("abs", sq_inner)
            if isinstance(arg, BinaryOpNode) and arg.op == "*":
                if assume_all_domain or (assump.implies_nonneg(arg.left) and assump.implies_nonneg(arg.right)):
                    return BinaryOpNode("*", CallNode("sqrt", arg.left), CallNode("sqrt", arg.right))
            return CallNode("sqrt", arg)

        if fn == "abs":
            if assume_all_domain or assump.implies_nonneg(arg):
                return arg
            if assump.implies_nonpos(arg):
                return UnaryOpNode("-", arg)
            return CallNode("abs", arg)

        if fn == "log":
            # log(exp(u)) -> u
            if isinstance(arg, CallNode) and arg.func == "exp":
                return arg.arg
            # log(a * b) -> log(a) + log(b) iff a > 0 and b > 0
            if isinstance(arg, BinaryOpNode) and arg.op == "*":
                ok_l = assume_all_domain or assump.implies_positive(arg.left)
                ok_r = assume_all_domain or assump.implies_positive(arg.right)
                if ok_l and ok_r:
                    return BinaryOpNode("+", CallNode("log", arg.left), CallNode("log", arg.right))
                if not ok_l:
                    missing.append(f"{arg.left.to_str()} > 0")
                if not ok_r:
                    missing.append(f"{arg.right.to_str()} > 0")
            # log(a / b) -> log(a) - log(b) iff a > 0 and b > 0
            if isinstance(arg, BinaryOpNode) and arg.op == "/":
                ok_l = assume_all_domain or assump.implies_positive(arg.left)
                ok_r = assume_all_domain or assump.implies_positive(arg.right)
                if ok_l and ok_r:
                    return BinaryOpNode("-", CallNode("log", arg.left), CallNode("log", arg.right))
                if not ok_l:
                    missing.append(f"{arg.left.to_str()} > 0")
                if not ok_r:
                    missing.append(f"{arg.right.to_str()} > 0")
            # log(a^k) -> k * log(a) iff a > 0
            if isinstance(arg, BinaryOpNode) and arg.op == "^":
                if assume_all_domain or assump.implies_positive(arg.left):
                    return BinaryOpNode("*", arg.right, CallNode("log", arg.left))
                missing.append(f"{arg.left.to_str()} > 0")
            return CallNode("log", arg)

        if fn == "exp":
            if isinstance(arg, CallNode) and arg.func in ("log", "ln"):
                if assume_all_domain or assump.implies_positive(arg.arg):
                    return arg.arg
                missing.append(f"{arg.arg.to_str()} > 0")
            return CallNode("exp", arg)

        if fn == "tan":
            return BinaryOpNode("/", CallNode("sin", arg), CallNode("cos", arg))

        return CallNode(fn, arg)

    return node


def _extract_square_base(node: ExprNode) -> ExprNode | None:
    if isinstance(node, BinaryOpNode) and node.op == "^" and isinstance(node.right, NumberNode) and node.right.value == 2.0:
        return node.left
    if isinstance(node, BinaryOpNode) and node.op == "*" and _canonical_key(node.left) == _canonical_key(node.right):
        return node.left
    return None


def _match_trig_sq(node: ExprNode) -> tuple[str, ExprNode] | None:
    if isinstance(node, BinaryOpNode) and node.op == "^" and isinstance(node.right, NumberNode) and node.right.value == 2.0:
        if isinstance(node.left, CallNode) and node.left.func in ("sin", "cos"):
            return node.left.func, node.left.arg
    return None


def _to_sympy(node: ExprNode) -> Any:
    """Safely convert our AST into SymPy expressions without eval/sympify."""
    if not HAS_SYMPY:
        return None
    if isinstance(node, NumberNode):
        if float(node.value).is_integer():
            return _sympy.Integer(int(node.value))
        return _sympy.Float(node.value)
    if isinstance(node, SymbolNode):
        if node.name == "pi":
            return _sympy.pi
        if node.name == "e":
            return _sympy.E
        return _sympy.Symbol(node.name, real=True)
    if isinstance(node, UnaryOpNode):
        val = _to_sympy(node.operand)
        return -val if node.op == "-" else val
    if isinstance(node, BinaryOpNode):
        l = _to_sympy(node.left)
        r = _to_sympy(node.right)
        if node.op == "+":
            return l + r
        if node.op == "-":
            return l - r
        if node.op == "*":
            return l * r
        if node.op == "/":
            return l / r
        if node.op == "^":
            return l**r
    if isinstance(node, CallNode):
        a = _to_sympy(node.arg)
        mapping = {
            "sqrt": _sympy.sqrt,
            "log": _sympy.log,
            "ln": _sympy.log,
            "exp": _sympy.exp,
            "sin": _sympy.sin,
            "cos": _sympy.cos,
            "tan": _sympy.tan,
            "abs": _sympy.Abs,
            "arcsin": _sympy.asin,
            "arccos": _sympy.acos,
            "arctan": _sympy.atan,
            "sinh": _sympy.sinh,
            "cosh": _sympy.cosh,
            "tanh": _sympy.tanh,
            "floor": _sympy.floor,
            "ceil": _sympy.ceiling,
        }
        return mapping[node.func](a)
    return None


@dataclass
class SymbolicCheckOutput:
    verdict: str
    missing_assumptions: list[str]
    message: str
    fix: str = ""
    sympy_used: bool = False


def _collect_denominator_obligations(
    lhs_ast: ExprNode, rhs_ast: ExprNode, assump: AssumptionSet
) -> list[str]:
    missing: list[str] = []
    seen: set[str] = set()
    for den in extract_denominators(lhs_ast) + extract_denominators(rhs_ast):
        if assump.implies_nonzero(den):
            continue
        key = den.to_str()
        if key not in seen:
            seen.add(key)
            missing.append(f"{key} != 0")
    return missing


def _collect_domain_call_obligations(
    lhs_ast: ExprNode, rhs_ast: ExprNode, assump: AssumptionSet
) -> list[str]:
    missing: list[str] = []
    seen: set[str] = set()
    for call in extract_domain_calls(lhs_ast) + extract_domain_calls(rhs_ast):
        if call.func == "sqrt" and not assump.implies_nonneg(call.arg):
            cond = f"{call.arg.to_str()} >= 0"
            if cond not in seen:
                seen.add(cond)
                missing.append(cond)
        elif call.func in ("log", "ln") and not assump.implies_positive(call.arg):
            cond = f"{call.arg.to_str()} > 0"
            if cond not in seen:
                seen.add(cond)
                missing.append(cond)
    return missing


def _check_expressions_equal(lhs_ast: ExprNode, rhs_ast: ExprNode) -> tuple[bool, bool]:
    """Return (is_equal, sympy_used)."""
    try:
        r_lhs = _ast_to_rat(lhs_ast)
        r_rhs = _ast_to_rat(rhs_ast)
        diff = r_lhs - r_rhs
        if diff.num.is_zero():
            return True, False
    except (_NonRationalTerm, DomainError):
        pass

    if HAS_SYMPY:
        try:
            sp_diff = _sympy.simplify(_to_sympy(lhs_ast) - _to_sympy(rhs_ast))
            if sp_diff == 0:
                return True, True
        except Exception:
            pass

    return False, False


def verify_step_symbolic(
    step: StepInput,
    assumptions: AssumptionSet,
    prev_step: StepInput | None = None,
) -> SymbolicCheckOutput:
    """Verify a mathematical equality or transition step under explicit assumptions."""
    lhs_ast = parse_expression(step.lhs)
    rhs_ast = parse_expression(step.rhs)

    # 1. Sequential transition check: e.g. a*(x-1) = b*(x-1) -> a = b
    if step.kind == "transition" and prev_step is not None:
        prev_l = parse_expression(prev_step.lhs)
        prev_r = parse_expression(prev_step.rhs)
        try:
            p_diff = _ast_to_rat(BinaryOpNode("-", prev_l, prev_r))
            c_diff = _ast_to_rat(BinaryOpNode("-", lhs_ast, rhs_ast))
            if not c_diff.num.is_zero():
                factor = p_diff / c_diff
                c_val = factor.num.is_constant() if factor.den.is_constant() == Fraction(1) else None
                if c_val is None:
                    # Non-constant cancellation factor between previous and current equation
                    factor_str = _rat_to_human(factor)
                    if factor_str and not _rat_implied_nonzero(factor, assumptions):
                        return SymbolicCheckOutput(
                            verdict=VERDICT_MISSING_ASSUMPTION,
                            missing_assumptions=[f"{factor_str} != 0"],
                            message=(
                                f"Step cancels factor ({factor_str}) from previous equation without proving it is non-zero."
                            ),
                            fix=f"Guard the step with assumption `{factor_str} != 0` or handle the `{factor_str} = 0` branch explicitly.",
                        )
                    return SymbolicCheckOutput(
                        verdict=VERDICT_PROVED,
                        missing_assumptions=[],
                        message=f"Transition verified under declared guard `{factor_str} != 0`.",
                    )
        except (_NonRationalTerm, DomainError):
            pass

    # 2. Rewrite under declared assumptions
    missing_rw: list[str] = []
    rw_lhs = _rewrite_with_assumptions(lhs_ast, assumptions, missing_rw, assume_all_domain=False)
    rw_rhs = _rewrite_with_assumptions(rhs_ast, assumptions, missing_rw, assume_all_domain=False)

    eq_strict, used_sympy = _check_expressions_equal(rw_lhs, rw_rhs)

    # Check explicit denominators (always required even if algebra cancels them!)
    missing_dens = _collect_denominator_obligations(lhs_ast, rhs_ast, assumptions)
    # Check domain calls (only flag if equality actually depends on non-trivial branch or division)
    # Note: log(x) = log(x) with no extra split is an identity on its domain, whereas
    # sqrt(x^2) = x changes sign on x < 0, and (x^2-1)/(x-1) = x+1 drops a pole at x=1!
    if eq_strict:
        if missing_dens:
            return SymbolicCheckOutput(
                verdict=VERDICT_MISSING_ASSUMPTION,
                missing_assumptions=missing_dens,
                message=(
                    "Algebraic identity holds away from poles, but denominator(s) can vanish: "
                    + ", ".join(missing_dens)
                ),
                fix="Add explicit assumption(s): " + "; ".join(missing_dens),
                sympy_used=used_sympy,
            )
        return SymbolicCheckOutput(
            verdict=VERDICT_PROVED,
            missing_assumptions=[],
            message="Symbolically proved equivalent within declared domain assumptions.",
            sympy_used=used_sympy,
        )

    # 3. Retry with permissive domain rewrite to detect MISSING_ASSUMPTION vs real mismatch
    perm_missing: list[str] = []
    perm_lhs = _rewrite_with_assumptions(lhs_ast, assumptions, perm_missing, assume_all_domain=True)
    perm_rhs = _rewrite_with_assumptions(rhs_ast, assumptions, perm_missing, assume_all_domain=True)
    eq_perm, used_sympy_perm = _check_expressions_equal(perm_lhs, perm_rhs)

    if eq_perm:
        all_missing = _dedupe(missing_rw + missing_dens + _collect_domain_call_obligations(lhs_ast, rhs_ast, assumptions))
        if not all_missing:
            all_missing = ["Domain sign/branch constraint required"]
        return SymbolicCheckOutput(
            verdict=VERDICT_MISSING_ASSUMPTION,
            missing_assumptions=all_missing,
            message="Identity only holds on a restricted branch; missing domain assumption(s): " + ", ".join(all_missing),
            fix="Add explicit assumption(s): " + "; ".join(all_missing),
            sympy_used=used_sympy_perm,
        )

    return SymbolicCheckOutput(
        verdict=VERDICT_INCONCLUSIVE,
        missing_assumptions=missing_dens,
        message="Canonical rational normalizer did not prove equivalence; delegating to numeric counterexample probe.",
        sympy_used=used_sympy,
    )


def _rat_to_human(rat: _Rat) -> str:
    if rat.den.is_constant() == Fraction(1):
        return _poly_to_human(rat.num)
    return f"({_poly_to_human(rat.num)}) / ({_poly_to_human(rat.den)})"


def _poly_to_human(poly: _Poly) -> str:
    if poly.is_zero():
        return "0"
    parts: list[str] = []
    for mon, coeff in sorted(poly.terms.items()):
        var_part = "*".join(v if e == 1 else f"{v}^{e}" for v, e in mon)
        if not var_part:
            parts.append(str(coeff))
        elif coeff == 1:
            parts.append(var_part)
        elif coeff == -1:
            parts.append(f"-{var_part}")
        else:
            parts.append(f"{coeff}*{var_part}")
    out = " + ".join(parts).replace("+ -", "- ")
    return out


def _rat_implied_nonzero(rat: _Rat, assump: AssumptionSet) -> bool:
    if rat.num.is_always_positive() or (-rat.num).is_always_positive():
        return True
    for p in assump._nonzero_polys:
        if rat.num.proportional_ratio(p) is not None:
            return True
    return False


def _dedupe(items: list[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for it in items:
        if it not in seen:
            seen.add(it)
            out.append(it)
    return out
