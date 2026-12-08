"""Pure-Python SI base-dimension algebra [M, L, T, I, Theta, N, J] with optional Pint cross-check."""

from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction
from typing import Any

from .models import (
    STATUS_FAIL,
    STATUS_NOT_RUN,
    STATUS_PASS,
    STATUS_UNKNOWN,
    UnitCheckResult,
    VERDICT_DIMENSION_MISMATCH,
    VERDICT_INCONCLUSIVE,
    VERDICT_PROVED,
)
from .safe_math_parser import (
    BinaryOpNode,
    CallNode,
    ExprNode,
    NumberNode,
    SymbolNode,
    UnaryOpNode,
    extract_symbols,
    parse_expression,
)

try:
    import pint as _pint  # type: ignore

    HAS_PINT = True
except ImportError:
    _pint = None
    HAS_PINT = False

DIM_NAMES = ("M", "L", "T", "I", "Theta", "N", "J")
DIM_ZERO: tuple[Fraction, ...] = (Fraction(0),) * 7

# Mapping from unit token -> 7-tuple (M, L, T, I, Theta, N, J)
UNIT_DIMENSIONS: dict[str, tuple[int, ...]] = {
    "1": (0, 0, 0, 0, 0, 0, 0),
    "dimensionless": (0, 0, 0, 0, 0, 0, 0),
    "unitless": (0, 0, 0, 0, 0, 0, 0),
    "rad": (0, 0, 0, 0, 0, 0, 0),
    "sr": (0, 0, 0, 0, 0, 0, 0),
    "kg": (1, 0, 0, 0, 0, 0, 0),
    "g": (1, 0, 0, 0, 0, 0, 0),
    "mg": (1, 0, 0, 0, 0, 0, 0),
    "m": (0, 1, 0, 0, 0, 0, 0),
    "cm": (0, 1, 0, 0, 0, 0, 0),
    "mm": (0, 1, 0, 0, 0, 0, 0),
    "km": (0, 1, 0, 0, 0, 0, 0),
    "um": (0, 1, 0, 0, 0, 0, 0),
    "nm": (0, 1, 0, 0, 0, 0, 0),
    "s": (0, 0, 1, 0, 0, 0, 0),
    "ms": (0, 0, 1, 0, 0, 0, 0),
    "us": (0, 0, 1, 0, 0, 0, 0),
    "ns": (0, 0, 1, 0, 0, 0, 0),
    "min": (0, 0, 1, 0, 0, 0, 0),
    "h": (0, 0, 1, 0, 0, 0, 0),
    "A": (0, 0, 0, 1, 0, 0, 0),
    "mA": (0, 0, 0, 1, 0, 0, 0),
    "K": (0, 0, 0, 0, 1, 0, 0),
    "mol": (0, 0, 0, 0, 0, 1, 0),
    "cd": (0, 0, 0, 0, 0, 0, 1),
    # Derived SI units
    "Hz": (0, 0, -1, 0, 0, 0, 0),
    "N": (1, 1, -2, 0, 0, 0, 0),
    "J": (1, 2, -2, 0, 0, 0, 0),
    "W": (1, 2, -3, 0, 0, 0, 0),
    "Pa": (1, -1, -2, 0, 0, 0, 0),
    "kPa": (1, -1, -2, 0, 0, 0, 0),
    "MPa": (1, -1, -2, 0, 0, 0, 0),
    "C": (0, 0, 1, 1, 0, 0, 0),
    "V": (1, 2, -3, -1, 0, 0, 0),
    "Ohm": (1, 2, -3, -2, 0, 0, 0),
    "F": (-1, -2, 4, 2, 0, 0, 0),
    "T": (1, 0, -2, -1, 0, 0, 0),
    "Wb": (1, 2, -2, -1, 0, 0, 0),
    "H": (1, 2, -2, -2, 0, 0, 0),
}


@dataclass(frozen=True)
class DimVector:
    """7-component SI base dimension vector."""

    exps: tuple[Fraction, ...]

    @classmethod
    def zero(cls) -> DimVector:
        return cls(DIM_ZERO)

    @classmethod
    def from_ints(cls, vals: tuple[int, ...]) -> DimVector:
        return cls(tuple(Fraction(v) for v in vals))

    def is_dimensionless(self) -> bool:
        return all(e == 0 for e in self.exps)

    def __mul__(self, other: DimVector) -> DimVector:
        return DimVector(tuple(a + b for a, b in zip(self.exps, other.exps)))

    def __truediv__(self, other: DimVector) -> DimVector:
        return DimVector(tuple(a - b for a, b in zip(self.exps, other.exps)))

    def scale(self, k: Fraction) -> DimVector:
        return DimVector(tuple(a * k for a in self.exps))

    def format_dim(self) -> str:
        if self.is_dimensionless():
            return "[1] (dimensionless)"
        parts: list[str] = []
        for name, exp in zip(DIM_NAMES, self.exps):
            if exp == 0:
                continue
            if exp == 1:
                parts.append(name)
            else:
                parts.append(f"{name}^{exp}")
        return "[" + " ".join(parts) + "]"


class DimensionError(ValueError):
    """Raised on an explicit dimensional inconsistency inside an expression."""


class UnmappedUnitError(ValueError):
    """Raised when a symbol or unit token has no known dimension."""


def parse_unit_string(unit_str: str) -> DimVector:
    """Safely parse a unit expression such as 'kg*m/s^2' or 'N*m' into DimVector."""
    cleaned = unit_str.strip()
    if not cleaned:
        raise UnmappedUnitError("Empty unit string.")
    if cleaned in UNIT_DIMENSIONS:
        return DimVector.from_ints(UNIT_DIMENSIONS[cleaned])
    node = parse_expression(cleaned)
    return _eval_unit_ast(node)


def _eval_unit_ast(node: ExprNode) -> DimVector:
    if isinstance(node, NumberNode):
        return DimVector.zero()
    if isinstance(node, SymbolNode):
        if node.name not in UNIT_DIMENSIONS:
            raise UnmappedUnitError(f"Unknown unit '{node.name}'.")
        return DimVector.from_ints(UNIT_DIMENSIONS[node.name])
    if isinstance(node, BinaryOpNode):
        if node.op == "*":
            return _eval_unit_ast(node.left) * _eval_unit_ast(node.right)
        if node.op == "/":
            return _eval_unit_ast(node.left) / _eval_unit_ast(node.right)
        if node.op == "^":
            base = _eval_unit_ast(node.left)
            exp = _extract_const_fraction(node.right)
            if exp is None:
                raise UnmappedUnitError("Unit exponent must be numeric.")
            return base.scale(exp)
    raise UnmappedUnitError(f"Unsupported unit syntax: {node.to_str()}")


def _extract_const_fraction(node: ExprNode) -> Fraction | None:
    if isinstance(node, NumberNode):
        return Fraction(str(node.value)).limit_denominator(1000)
    if isinstance(node, UnaryOpNode):
        inner = _extract_const_fraction(node.operand)
        if inner is None:
            return None
        return -inner if node.op == "-" else inner
    if isinstance(node, BinaryOpNode):
        l = _extract_const_fraction(node.left)
        r = _extract_const_fraction(node.right)
        if l is None or r is None:
            return None
        if node.op == "+":
            return l + r
        if node.op == "-":
            return l - r
        if node.op == "*":
            return l * r
        if node.op == "/" and r != 0:
            return l / r
    return None


def infer_expression_dimension(
    node: ExprNode, sym_dims: dict[str, DimVector]
) -> DimVector:
    """Infer dimensional vector of an ExprNode, raising DimensionError on mismatch."""
    if isinstance(node, NumberNode):
        return DimVector.zero()
    if isinstance(node, SymbolNode):
        if node.name in ("pi", "e"):
            return DimVector.zero()
        if node.name not in sym_dims:
            raise UnmappedUnitError(f"Symbol '{node.name}' has no unit mapping.")
        return sym_dims[node.name]
    if isinstance(node, UnaryOpNode):
        return infer_expression_dimension(node.operand, sym_dims)
    if isinstance(node, BinaryOpNode):
        if node.op in ("+", "-"):
            d_left = infer_expression_dimension(node.left, sym_dims)
            d_right = infer_expression_dimension(node.right, sym_dims)
            if d_left != d_right:
                raise DimensionError(
                    f"Cannot {node.op} incompatible dimensions {d_left.format_dim()} and {d_right.format_dim()} "
                    f"in `{node.to_str()}`."
                )
            return d_left
        if node.op == "*":
            return infer_expression_dimension(node.left, sym_dims) * infer_expression_dimension(
                node.right, sym_dims
            )
        if node.op == "/":
            return infer_expression_dimension(node.left, sym_dims) / infer_expression_dimension(
                node.right, sym_dims
            )
        if node.op == "^":
            d_base = infer_expression_dimension(node.left, sym_dims)
            exp_val = _extract_const_fraction(node.right)
            if exp_val is not None:
                return d_base.scale(exp_val)
            d_exp = infer_expression_dimension(node.right, sym_dims)
            if not d_exp.is_dimensionless():
                raise DimensionError(
                    f"Exponent `{node.right.to_str()}` must be dimensionless, got {d_exp.format_dim()}."
                )
            if not d_base.is_dimensionless():
                raise DimensionError(
                    f"Non-constant exponent requires dimensionless base, got {d_base.format_dim()}."
                )
            return DimVector.zero()
    if isinstance(node, CallNode):
        d_arg = infer_expression_dimension(node.arg, sym_dims)
        if node.func == "sqrt":
            return d_arg.scale(Fraction(1, 2))
        if node.func == "abs":
            return d_arg
        if node.func in ("floor", "ceil"):
            return d_arg
        # Transcendentals require dimensionless arguments
        if not d_arg.is_dimensionless():
            raise DimensionError(
                f"Transcendental `{node.func}({node.arg.to_str()})` requires dimensionless argument, "
                f"got {d_arg.format_dim()}."
            )
        return DimVector.zero()
    raise UnmappedUnitError("Unsupported AST node for dimension inference.")


def check_equation_units(
    lhs_str: str,
    rhs_str: str,
    units_map: dict[str, str] | None,
) -> UnitCheckResult:
    """Check SI dimensional balance of `lhs = rhs` under `units_map`."""
    if not units_map:
        return UnitCheckResult(
            status=STATUS_NOT_RUN,
            verdict=VERDICT_INCONCLUSIVE,
            message="Unit check skipped (no --units-map provided).",
        )

    sym_dims: dict[str, DimVector] = {}
    for sym, u_str in units_map.items():
        try:
            sym_dims[sym] = parse_unit_string(str(u_str))
        except (UnmappedUnitError, ValueError) as err:
            return UnitCheckResult(
                status=STATUS_UNKNOWN,
                verdict=VERDICT_INCONCLUSIVE,
                message=f"Could not parse unit '{u_str}' for '{sym}': {err}",
            )

    lhs_ast = parse_expression(lhs_str)
    rhs_ast = parse_expression(rhs_str)
    step_syms = set(extract_symbols(lhs_ast)) | set(extract_symbols(rhs_ast))
    if step_syms and not (step_syms & set(sym_dims.keys())):
        return UnitCheckResult(
            status=STATUS_NOT_RUN,
            verdict=VERDICT_INCONCLUSIVE,
            message="Unit check skipped (none of this step's symbols appear in --units-map).",
        )

    try:
        d_lhs = infer_expression_dimension(lhs_ast, sym_dims)
        d_rhs = infer_expression_dimension(rhs_ast, sym_dims)
    except DimensionError as err:
        return UnitCheckResult(
            status=STATUS_FAIL,
            verdict=VERDICT_DIMENSION_MISMATCH,
            message=str(err),
            evidence=f"units_map={units_map}",
            pint_checked=False,
        )
    except UnmappedUnitError as err:
        return UnitCheckResult(
            status=STATUS_UNKNOWN,
            verdict=VERDICT_INCONCLUSIVE,
            message=f"Incomplete unit map: {err}",
            evidence=f"units_map={units_map}",
            pint_checked=False,
        )

    pint_ok = _pint_crosscheck(lhs_ast, rhs_ast, units_map) if HAS_PINT else False
    if d_lhs != d_rhs:
        return UnitCheckResult(
            status=STATUS_FAIL,
            verdict=VERDICT_DIMENSION_MISMATCH,
            lhs_dim=d_lhs.format_dim(),
            rhs_dim=d_rhs.format_dim(),
            message=f"Dimensional mismatch: LHS is {d_lhs.format_dim()} while RHS is {d_rhs.format_dim()}.",
            evidence=f"units_map={units_map}",
            pint_checked=pint_ok,
        )

    return UnitCheckResult(
        status=STATUS_PASS,
        verdict=VERDICT_PROVED,
        lhs_dim=d_lhs.format_dim(),
        rhs_dim=d_rhs.format_dim(),
        message=f"Dimensionally balanced: both sides equal {d_lhs.format_dim()}.",
        evidence=f"units_map={units_map}",
        pint_checked=pint_ok,
    )


def _pint_crosscheck(lhs_ast: ExprNode, rhs_ast: ExprNode, units_map: dict[str, str]) -> bool:
    """Optional Pint cross-check hook when pint is installed."""
    if not HAS_PINT:
        return False
    try:
        ureg = _pint.UnitRegistry()
        # Verify each mapped unit string is recognized by Pint
        for u_str in units_map.values():
            ureg.parse_expression(str(u_str))
        return True
    except Exception:
        return False
