"""Seeded numeric counterexample sampler, boundary/limit prober, and AST-safe Python code checker."""

from __future__ import annotations

import ast
import math
import random
import re
from pathlib import Path
from typing import Any

from .models import (
    CodeCheckResult,
    CounterexampleWitness,
    LimitProbe,
    STATUS_FAIL,
    STATUS_PASS,
    STATUS_UNKNOWN,
    STATUS_WARNING,
    VERDICT_COUNTEREXAMPLE,
    VERDICT_INCONCLUSIVE,
    VERDICT_NUMERICALLY_CHECKED,
)
from .safe_math_parser import (
    BinaryOpNode,
    CallNode,
    DomainError,
    ExprNode,
    NumberNode,
    SymbolNode,
    UnaryOpNode,
    UnsafeExpressionError,
    evaluate_ast,
    extract_denominators,
    extract_domain_calls,
    extract_symbols,
    parse_expression,
)
from .symbolic_verifier import AssumptionSet

_SAFE_MATH_FUNCS = {
    "sqrt": math.sqrt,
    "log": math.log,
    "exp": math.exp,
    "sin": math.sin,
    "cos": math.cos,
    "tan": math.tan,
    "asin": math.asin,
    "acos": math.acos,
    "atan": math.atan,
    "sinh": math.sinh,
    "cosh": math.cosh,
    "tanh": math.tanh,
    "fabs": abs,
    "floor": math.floor,
    "ceil": math.ceil,
    "pow": math.pow,
}

_SAFE_BUILTINS = {
    "abs": abs,
    "min": min,
    "max": max,
    "pow": pow,
}


def _env_satisfies_assumptions(env: dict[str, float], assump: AssumptionSet) -> bool:
    for item in assump.parsed:
        if item.op == "in":
            val = env.get(item.lhs)
            if val is None:
                continue
            if "Z+" in item.rhs or "N" == item.rhs:
                if val <= 0 or not float(val).is_integer():
                    return False
            continue
        try:
            l_ast = parse_expression(item.lhs)
            r_ast = parse_expression(item.rhs)
            lv = evaluate_ast(l_ast, env)
            rv = evaluate_ast(r_ast, env)
        except (ValueError, DomainError):
            return False

        if item.op == ">":
            if not (lv > rv + 1e-12):
                return False
        elif item.op == ">=":
            if not (lv >= rv - 1e-12):
                return False
        elif item.op == "<":
            if not (lv < rv - 1e-12):
                return False
        elif item.op == "<=":
            if not (lv <= rv + 1e-12):
                return False
        elif item.op == "!=":
            if abs(lv - rv) <= 1e-9:
                return False
        elif item.op in ("=", "=="):
            if abs(lv - rv) > 1e-9:
                return False
    return True


def _extract_pole_candidates(nodes: list[ExprNode], symbols: list[str]) -> dict[str, list[float]]:
    """Extract likely pole/root probes for single-variable linear/quadratic denominators."""
    probes: dict[str, list[float]] = {s: [] for s in symbols}
    for root in nodes:
        for den in extract_denominators(root):
            syms = extract_symbols(den)
            if len(syms) != 1:
                continue
            var = syms[0]
            # Solve f(var) = 0 approximately on simple linear forms: x - c, c - x, a*x + b, x^2 - c
            if isinstance(den, SymbolNode) and den.name == var:
                probes[var].append(0.0)
            elif isinstance(den, BinaryOpNode) and den.op in ("+", "-"):
                if isinstance(den.left, SymbolNode) and isinstance(den.right, NumberNode):
                    val = den.right.value if den.op == "-" else -den.right.value
                    probes[var].append(val)
                elif isinstance(den.left, NumberNode) and isinstance(den.right, SymbolNode):
                    val = den.left.value if den.op == "-" else -den.left.value
                    probes[var].append(val)
            elif isinstance(den, BinaryOpNode) and den.op == "^" and isinstance(den.left, SymbolNode):
                probes[var].append(0.0)
    return probes


def _infer_symbol_bias(symbols: list[str], assump: AssumptionSet) -> dict[str, str]:
    """Infer positivity/negativity bias per variable to guide sampling."""
    bias: dict[str, str] = {}
    for s in symbols:
        for item in assump.parsed:
            if item.lhs.strip() == s and item.rhs.strip() == "0":
                if item.op in (">", ">="):
                    bias[s] = "pos"
                elif item.op in ("<", "<="):
                    bias[s] = "neg"
            elif item.lhs.strip() == s and item.op in (">", ">="):
                try:
                    v = float(item.rhs)
                    if v >= 0:
                        bias[s] = f"ge:{v}"
                except ValueError:
                    pass
    return bias


def _generate_candidate_envs(
    symbols: list[str],
    assump: AssumptionSet,
    extra_nodes: list[ExprNode],
    *,
    seed: int,
    samples: int,
) -> list[dict[str, float]]:
    if not symbols:
        return [{}]

    rng = random.Random(seed)
    pole_map = _extract_pole_candidates(extra_nodes, symbols)
    bias = _infer_symbol_bias(symbols, assump)

    candidates: list[dict[str, float]] = []

    # 1. Boundary & singularity grid
    base_scalars = [0.0, 1.0, -1.0, 0.5, -0.5, 2.0, -2.0, 1e-6, -1e-6, 1e6, -1e6, math.pi, math.e]
    for val in base_scalars:
        env = {}
        for idx, sym in enumerate(symbols):
            env[sym] = val if idx == 0 else (val + 0.37 * idx if val != 0 else 1.0 + idx)
        if _env_satisfies_assumptions(env, assump):
            candidates.append(env)

    # Diagonal identical assignments (e.g. a = b = 1 catches a - b = 0!)
    for val in (0.0, 1.0, -1.0, 2.0, -2.0, 0.5):
        env = {sym: val for sym in symbols}
        if _env_satisfies_assumptions(env, assump):
            candidates.append(env)

    # Specific pole probes
    for sym, pvals in pole_map.items():
        for pv in pvals:
            for delta in (0.0, 1e-7, -1e-7):
                env = {s: (pv + delta if s == sym else 1.5) for s in symbols}
                if _env_satisfies_assumptions(env, assump):
                    candidates.append(env)

    # 2. Seeded random draws across multiple magnitudes
    attempts = 0
    max_attempts = max(250, samples * 12)
    while len(candidates) < samples + 16 and attempts < max_attempts:
        attempts += 1
        env = {}
        regime = attempts % 4
        for sym in symbols:
            if regime == 0:
                v = rng.uniform(-3.0, 3.0)
            elif regime == 1:
                v = rng.uniform(-25.0, 25.0)
            elif regime == 2:
                v = math.exp(rng.uniform(-6.0, 6.0)) * (1.0 if rng.random() > 0.4 else -1.0)
            else:
                v = rng.choice([-2.0, -1.0, -0.5, 0.5, 1.0, 2.0, 3.0])

            b = bias.get(sym)
            if b == "pos":
                v = abs(v) + 1e-3
            elif b == "neg":
                v = -(abs(v) + 1e-3)
            elif b and b.startswith("ge:"):
                floor_v = float(b.split(":", 1)[1])
                v = floor_v + abs(v) + 0.1
            env[sym] = round(v, 8) if abs(v) > 1e-4 else v
        if _env_satisfies_assumptions(env, assump):
            candidates.append(env)

    return candidates


def find_counterexample(
    lhs_str: str,
    rhs_str: str,
    assump: AssumptionSet,
    *,
    seed: int = 42,
    samples: int = 64,
    rtol: float = 1e-6,
    atol: float = 1e-9,
) -> tuple[str, CounterexampleWitness | None, int, str]:
    """Probe `lhs = rhs` over boundary points and seeded domain samples.

    Returns (verdict, witness, tested_count, summary_note).
    """
    lhs_ast = parse_expression(lhs_str)
    rhs_ast = parse_expression(rhs_str)
    symbols = sorted(set(extract_symbols(lhs_ast) + extract_symbols(rhs_ast)))
    envs = _generate_candidate_envs(symbols, assump, [lhs_ast, rhs_ast], seed=seed, samples=samples)

    tested = 0
    for env in envs:
        l_err: str | None = None
        r_err: str | None = None
        l_val: float | None = None
        r_val: float | None = None
        try:
            l_val = evaluate_ast(lhs_ast, env)
        except DomainError as err:
            l_err = str(err)
        try:
            r_val = evaluate_ast(rhs_ast, env)
        except DomainError as err:
            r_err = str(err)

        if l_err and r_err:
            # Both undefined at this point (e.g. shared pole) -> skip
            continue

        tested += 1
        if l_err and r_val is not None:
            return (
                VERDICT_COUNTEREXAMPLE,
                CounterexampleWitness(
                    assignment=env,
                    lhs_value=f"UNDEFINED ({l_err})",
                    rhs_value=r_val,
                    abs_diff=None,
                    note="LHS is undefined while RHS is finite inside declared scope.",
                ),
                tested,
                f"Falsified on sample #{tested}: LHS undefined, RHS={r_val:g}.",
            )
        if r_err and l_val is not None:
            return (
                VERDICT_COUNTEREXAMPLE,
                CounterexampleWitness(
                    assignment=env,
                    lhs_value=l_val,
                    rhs_value=f"UNDEFINED ({r_err})",
                    abs_diff=None,
                    note="RHS is undefined while LHS is finite inside declared scope.",
                ),
                tested,
                f"Falsified on sample #{tested}: LHS={l_val:g}, RHS undefined.",
            )

        assert l_val is not None and r_val is not None
        diff = abs(l_val - r_val)
        tol = atol + rtol * max(abs(l_val), abs(r_val))
        if diff > tol:
            return (
                VERDICT_COUNTEREXAMPLE,
                CounterexampleWitness(
                    assignment=env,
                    lhs_value=l_val,
                    rhs_value=r_val,
                    abs_diff=diff,
                    note=f"|LHS - RHS| = {diff:.6g} exceeds tolerance {tol:.6g}.",
                ),
                tested,
                f"Falsified on sample #{tested}: |LHS - RHS| = {diff:.6g}.",
            )

    if tested == 0:
        return (
            VERDICT_INCONCLUSIVE,
            None,
            0,
            "No valid in-scope points satisfied domain assumptions and real-valued evaluation.",
        )

    return (
        VERDICT_NUMERICALLY_CHECKED,
        None,
        tested,
        f"Checked {tested} seeded/boundary samples (rtol={rtol:g}, atol={atol:g}); passing samples is NOT a formal proof.",
    )


# ---------------------------------------------------------------------------
# AST-safe Python Reference Function Evaluator (zero exec / import)
# ---------------------------------------------------------------------------

def _eval_py_expr(node: ast.AST, env: dict[str, Any]) -> Any:
    if isinstance(node, ast.Constant):
        if isinstance(node.value, (int, float)):
            return float(node.value)
        raise UnsafeExpressionError(f"Unsupported constant type in Python function: {type(node.value).__name__}")
    if isinstance(node, ast.Name):
        if node.id in env:
            return env[node.id]
        if node.id in ("True", "False"):
            return node.id == "True"
        raise UnsafeExpressionError(f"Unknown variable '{node.id}' in Python function.")
    if isinstance(node, ast.Attribute):
        if isinstance(node.value, ast.Name) and node.value.id == "math":
            if node.attr == "pi":
                return math.pi
            if node.attr == "e":
                return math.e
            if node.attr in _SAFE_MATH_FUNCS:
                return _SAFE_MATH_FUNCS[node.attr]
        raise UnsafeExpressionError(f"Disallowed attribute access '{ast.dump(node)}'.")
    if isinstance(node, ast.UnaryOp):
        v = _eval_py_expr(node.operand, env)
        if isinstance(node.op, ast.UAdd):
            return +v
        if isinstance(node.op, ast.USub):
            return -v
        if isinstance(node.op, ast.Not):
            return not v
        raise UnsafeExpressionError("Unsupported unary op in Python function.")
    if isinstance(node, ast.BinOp):
        l = _eval_py_expr(node.left, env)
        r = _eval_py_expr(node.right, env)
        if isinstance(node.op, ast.Add):
            return l + r
        if isinstance(node.op, ast.Sub):
            return l - r
        if isinstance(node.op, ast.Mult):
            return l * r
        if isinstance(node.op, ast.Div):
            if r == 0:
                raise DomainError("Python function divided by zero.")
            return l / r
        if isinstance(node.op, ast.FloorDiv):
            if r == 0:
                raise DomainError("Python function floor-divided by zero.")
            return l // r
        if isinstance(node.op, ast.Mod):
            if r == 0:
                raise DomainError("Python function modulo zero.")
            return l % r
        if isinstance(node.op, ast.Pow):
            return math.pow(l, r)
        raise UnsafeExpressionError("Unsupported binary operator in Python function.")
    if isinstance(node, ast.Compare):
        left = _eval_py_expr(node.left, env)
        for op, comp in zip(node.ops, node.comparators):
            right = _eval_py_expr(comp, env)
            ok = False
            if isinstance(op, ast.Lt):
                ok = left < right
            elif isinstance(op, ast.LtE):
                ok = left <= right
            elif isinstance(op, ast.Gt):
                ok = left > right
            elif isinstance(op, ast.GtE):
                ok = left >= right
            elif isinstance(op, ast.Eq):
                ok = left == right
            elif isinstance(op, ast.NotEq):
                ok = left != right
            else:
                raise UnsafeExpressionError("Unsupported comparison operator.")
            if not ok:
                return False
            left = right
        return True
    if isinstance(node, ast.BoolOp):
        if isinstance(node.op, ast.And):
            return all(_eval_py_expr(v, env) for v in node.values)
        if isinstance(node.op, ast.Or):
            return any(_eval_py_expr(v, env) for v in node.values)
        raise UnsafeExpressionError("Unsupported boolean op.")
    if isinstance(node, ast.IfExp):
        cond = _eval_py_expr(node.test, env)
        return _eval_py_expr(node.body if cond else node.orelse, env)
    if isinstance(node, ast.Call):
        if isinstance(node.func, ast.Attribute) and isinstance(node.func.value, ast.Name) and node.func.value.id == "math":
            fn = _SAFE_MATH_FUNCS.get(node.func.attr)
        elif isinstance(node.func, ast.Name):
            fn = _SAFE_BUILTINS.get(node.func.id) or _SAFE_MATH_FUNCS.get(node.func.id)
        else:
            fn = None
        if fn is None:
            raise UnsafeExpressionError("Disallowed function call in Python reference implementation.")
        args = [_eval_py_expr(a, env) for a in node.args]
        try:
            return float(fn(*args))
        except (ValueError, OverflowError, ZeroDivisionError) as err:
            raise DomainError(f"Math domain error in Python function: {err}") from err
    raise UnsafeExpressionError(f"Disallowed Python AST expression: {type(node).__name__}")


def _exec_safe_function(func_def: ast.FunctionDef, env: dict[str, float]) -> float:
    local_env: dict[str, Any] = dict(env)
    for stmt in func_def.body:
        # Skip docstring
        if isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Constant) and isinstance(stmt.value.value, str):
            continue
        if isinstance(stmt, ast.Return):
            if stmt.value is None:
                raise DomainError("Function returned None.")
            val = float(_eval_py_expr(stmt.value, local_env))
            if not math.isfinite(val):
                raise DomainError("Function returned non-finite float.")
            return val
        if isinstance(stmt, ast.Assign):
            if len(stmt.targets) != 1 or not isinstance(stmt.targets[0], ast.Name):
                raise UnsafeExpressionError("Only simple variable assignments are supported.")
            local_env[stmt.targets[0].id] = _eval_py_expr(stmt.value, local_env)
            continue
        if isinstance(stmt, ast.If):
            branch = stmt.body if _eval_py_expr(stmt.test, local_env) else stmt.orelse
            for sub in branch:
                if isinstance(sub, ast.Return):
                    if sub.value is None:
                        raise DomainError("Function returned None.")
                    return float(_eval_py_expr(sub.value, local_env))
                if isinstance(sub, ast.Assign) and len(sub.targets) == 1 and isinstance(sub.targets[0], ast.Name):
                    local_env[sub.targets[0].id] = _eval_py_expr(sub.value, local_env)
                else:
                    raise UnsafeExpressionError(f"Unsupported statement inside if-branch: {type(sub).__name__}")
            continue
        raise UnsafeExpressionError(f"Disallowed statement in Python function: {type(stmt).__name__}")
    raise DomainError("Function ended without returning a value.")


def check_python_code(
    py_path: str | Path,
    formula: str,
    assump: AssumptionSet,
    *,
    func_name: str | None = None,
    seed: int = 42,
    samples: int = 64,
    rtol: float = 1e-6,
    atol: float = 1e-9,
) -> CodeCheckResult:
    """Compare a Python reference function (via safe AST evaluation) against a mathematical formula."""
    p = Path(py_path)
    if not p.is_file():
        return CodeCheckResult(
            target=str(py_path),
            function_name=func_name or "<unknown>",
            formula=formula,
            status=STATUS_FAIL,
            verdict=VERDICT_INCONCLUSIVE,
            message=f"Python file not found: {p}",
        )

    formula_ast = parse_expression(formula)
    formula_syms = extract_symbols(formula_ast)

    tree = ast.parse(p.read_text(encoding="utf-8"), filename=str(p))
    funcs = [n for n in tree.body if isinstance(n, ast.FunctionDef)]
    if not funcs:
        return CodeCheckResult(
            target=str(p),
            function_name=func_name or "<none>",
            formula=formula,
            status=STATUS_FAIL,
            verdict=VERDICT_INCONCLUSIVE,
            message="No top-level Python function definitions found.",
        )

    target_fn: ast.FunctionDef | None = None
    if func_name:
        for fn in funcs:
            if fn.name == func_name:
                target_fn = fn
                break
        if target_fn is None:
            return CodeCheckResult(
                target=str(p),
                function_name=func_name,
                formula=formula,
                status=STATUS_FAIL,
                verdict=VERDICT_INCONCLUSIVE,
                message=f"Function '{func_name}' not found in {p.name}.",
            )
    else:
        for fn in funcs:
            args = [a.arg for a in fn.args.args]
            if set(formula_syms).issubset(set(args)):
                target_fn = fn
                break
        if target_fn is None:
            target_fn = funcs[0]

    arg_names = [a.arg for a in target_fn.args.args]
    all_syms = sorted(set(formula_syms) | set(arg_names))
    envs = _generate_candidate_envs(all_syms, assump, [formula_ast], seed=seed, samples=samples)

    tested = 0
    max_abs = 0.0
    max_rel = 0.0
    for env in envs:
        try:
            expected = evaluate_ast(formula_ast, env)
        except DomainError:
            continue
        try:
            actual = _exec_safe_function(target_fn, {k: env[k] for k in arg_names})
        except UnsafeExpressionError as err:
            return CodeCheckResult(
                target=str(p),
                function_name=target_fn.name,
                formula=formula,
                status=STATUS_FAIL,
                verdict=VERDICT_INCONCLUSIVE,
                message=f"AST safety gate rejected Python function '{target_fn.name}': {err}",
            )
        except DomainError as err:
            return CodeCheckResult(
                target=str(p),
                function_name=target_fn.name,
                formula=formula,
                status=STATUS_FAIL,
                verdict=VERDICT_COUNTEREXAMPLE,
                samples_tested=tested + 1,
                failing_input=env,
                expected_value=expected,
                actual_value=f"ERROR ({err})",
                message=f"Python function `{target_fn.name}` failed with {err} where formula returned {expected:g}.",
                evidence=f"input={env}",
            )

        tested += 1
        abs_err = abs(actual - expected)
        rel_err = abs_err / max(abs(expected), 1e-12)
        max_abs = max(max_abs, abs_err)
        max_rel = max(max_rel, rel_err)
        tol = atol + rtol * max(abs(expected), abs(actual))
        if abs_err > tol:
            return CodeCheckResult(
                target=str(p),
                function_name=target_fn.name,
                formula=formula,
                status=STATUS_FAIL,
                verdict=VERDICT_COUNTEREXAMPLE,
                samples_tested=tested,
                max_abs_err=abs_err,
                max_rel_err=rel_err,
                failing_input=env,
                expected_value=expected,
                actual_value=actual,
                message=(
                    f"Reference implementation `{target_fn.name}` disagrees with `{formula}` at {env}: "
                    f"expected {expected:.6g}, got {actual:.6g} (abs_err={abs_err:.3g})."
                ),
                evidence=f"rtol={rtol:g}, atol={atol:g}",
            )

    if tested == 0:
        return CodeCheckResult(
            target=str(p),
            function_name=target_fn.name,
            formula=formula,
            status=STATUS_UNKNOWN,
            verdict=VERDICT_INCONCLUSIVE,
            message="No valid in-scope points could be evaluated for code comparison.",
        )

    return CodeCheckResult(
        target=str(p),
        function_name=target_fn.name,
        formula=formula,
        status=STATUS_PASS,
        verdict=VERDICT_NUMERICALLY_CHECKED,
        samples_tested=tested,
        max_abs_err=max_abs,
        max_rel_err=max_rel,
        message=(
            f"Function `{target_fn.name}` matches `{formula}` across {tested} samples "
            f"(max_abs={max_abs:.3e}, max_rel={max_rel:.3e}; sampled equivalence, not formal proof)."
        ),
        evidence=f"rtol={rtol:g}, atol={atol:g}",
    )


def probe_limits(
    expr_str: str,
    assump: AssumptionSet,
    *,
    var_name: str | None = None,
    target_point: float | None = None,
) -> list[LimitProbe]:
    """Probe poles, domain boundaries, and +/- infinity asymptotics of an expression."""
    ast_node = parse_expression(expr_str)
    syms = extract_symbols(ast_node)
    if not syms:
        return []
    vars_to_probe = [var_name] if (var_name and var_name in syms) else syms
    probes: list[LimitProbe] = []
    pole_map = _extract_pole_candidates([ast_node], syms)

    def _fmt(val_or_err: tuple[float | None, str | None]) -> str:
        val, err = val_or_err
        if err:
            return f"undef ({err})"
        assert val is not None
        if abs(val) > 1e5:
            return f"{val:.3e}"
        return f"{val:.6g}"

    def _eval_at(v: str, x: float) -> tuple[float | None, str | None]:
        env = {s: (x if s == v else 2.0) for s in syms}
        try:
            return evaluate_ast(ast_node, env), None
        except DomainError as err:
            return None, str(err)

    for v in vars_to_probe:
        points: list[tuple[float, str]] = []
        if target_point is not None:
            points.append((target_point, "requested"))
        else:
            for pv in pole_map.get(v, []):
                points.append((pv, "pole"))
            # Add log/sqrt boundary 0 if present
            for call in extract_domain_calls(ast_node):
                if isinstance(call.arg, SymbolNode) and call.arg.name == v:
                    if (0.0, "boundary") not in points:
                        points.append((0.0, "boundary"))

        for pt, kind in points:
            l_res = _eval_at(v, pt - 1e-6)
            r_res = _eval_at(v, pt + 1e-6)
            at_res = _eval_at(v, pt)
            note = ""
            st = STATUS_WARNING
            if at_res[1] is not None and l_res[0] is not None and r_res[0] is not None:
                if abs(l_res[0] - r_res[0]) < 1e-3 and abs(l_res[0]) < 1e4:
                    note = f"Removable singularity at {v}={pt:g}: limit approaches {((l_res[0]+r_res[0])/2):.6g} but expression is undefined at point."
                elif abs(l_res[0]) > 1e4 or abs(r_res[0]) > 1e4:
                    note = f"Pole / blow-up at {v}={pt:g}."
                else:
                    note = f"Discontinuity or sign jump at {v}={pt:g}."
            elif (l_res[1] is not None) ^ (r_res[1] is not None):
                note = f"One-sided domain wall at {v}={pt:g}."
            elif at_res[0] is not None and l_res[0] is not None and r_res[0] is not None:
                st = STATUS_PASS
                note = f"Continuous near {v}={pt:g} (value={at_res[0]:.6g})."
            else:
                note = f"Undefined around {v}={pt:g}."

            probes.append(
                LimitProbe(
                    expression=expr_str,
                    variable=v,
                    target_point=f"{pt:g}",
                    kind=kind,
                    left_value=_fmt(l_res),
                    right_value=_fmt(r_res),
                    status=st,
                    note=note,
                )
            )

        if target_point is None:
            neg_inf = _eval_at(v, -1e5)
            pos_inf = _eval_at(v, 1e5)
            probes.append(
                LimitProbe(
                    expression=expr_str,
                    variable=v,
                    target_point="+/-inf",
                    kind="infinity",
                    left_value=_fmt(neg_inf),
                    right_value=_fmt(pos_inf),
                    status=STATUS_PASS if (neg_inf[0] is not None or pos_inf[0] is not None) else STATUS_WARNING,
                    note=f"Asymptotic probe at {v}=-1e5 and +1e5.",
                )
            )

    return probes
