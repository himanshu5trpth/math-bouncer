#!/usr/bin/env python3
"""Math Bouncer (`mathcheck`) — Velvet-rope symbolic, dimensional, and code verifier."""

from __future__ import annotations

import argparse
import json
import platform
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from engine.counterexample_and_code import check_python_code, find_counterexample, probe_limits
from engine.models import (
    ALIAS,
    AuditReport,
    CodeCheckResult,
    CounterexampleWitness,
    PROJECT_NAME,
    STATUS_FAIL,
    STATUS_NOT_RUN,
    STATUS_PASS,
    STATUS_UNKNOWN,
    STATUS_WARNING,
    StepInput,
    StepResult,
    VALID_STATUSES,
    VERDICT_COUNTEREXAMPLE,
    VERDICT_DIMENSION_MISMATCH,
    VERDICT_INCONCLUSIVE,
    VERDICT_MISSING_ASSUMPTION,
    VERDICT_NUMERICALLY_CHECKED,
    VERDICT_PROVED,
    VERDICT_TO_STATUS,
    VERSION,
)
from engine.reporters import (
    render_html_receipt,
    render_json,
    render_markdown,
    render_terminal,
)
from engine.safe_math_parser import (
    MathSyntaxError,
    UnsafeExpressionError,
    extract_denominators,
    extract_domain_calls,
    extract_symbols,
    load_steps_from_target,
    parse_equation,
    parse_expression,
    parse_math,
)
from engine.symbolic_verifier import AssumptionSet, HAS_SYMPY, verify_step_symbolic
from engine.unit_bouncer import HAS_PINT, check_equation_units

HOST_TARGETS = {
    "claude": Path(".claude") / "skills" / "mathcheck",
    "antigravity": Path(".agents") / "skills" / "mathcheck",
    "codex": Path(".codex") / "skills" / "mathcheck",
    "cursor": Path(".cursor") / "skills" / "mathcheck",
}

QUIPS_BY_VERDICT = {
    VERDICT_PROVED: "IDs checked, domain clean. Step past the velvet rope.",
    VERDICT_COUNTEREXAMPLE: "Counterexample found at the door. Velvet rope stays clipped.",
    VERDICT_MISSING_ASSUMPTION: "Nice shortcut, except your denominator or sign ID is missing.",
    VERDICT_DIMENSION_MISMATCH: "Mixing newtons with momentum? Wrong club, pal.",
    VERDICT_NUMERICALLY_CHECKED: "Passed the spot-check, not a formal proof. Keep an eye on the corners.",
    VERDICT_INCONCLUSIVE: "Can't verify this ID tonight. Stamped INCONCLUSIVE, not approved.",
}


def _find_demo_file(clean: bool = False) -> Path | None:
    fname = "clean_derivation.json" if clean else "bad_derivation.json"
    candidates = [
        SCRIPT_DIR.parent.parent / "examples" / "paper-derivation" / fname,
        SCRIPT_DIR.parent / "examples" / "paper-derivation" / fname,
        SCRIPT_DIR.parent.parent.parent / "examples" / "paper-derivation" / fname,
    ]
    for cand in candidates:
        if cand.is_file():
            return cand
    return None


def _find_skill_source() -> Path:
    candidates = [
        Path.cwd() / "skills" / "mathcheck",
        SCRIPT_DIR.parent,
        SCRIPT_DIR.parent.parent / "skills" / "mathcheck",
    ]
    for parent in SCRIPT_DIR.parents:
        candidates.append(parent / "skills" / "mathcheck")
        candidates.append(parent / "skill")
    for cand in candidates:
        if (cand / "SKILL.md").is_file():
            return cand
    raise FileNotFoundError("Could not locate bundled SKILL.md directory.")


def _load_config(path_str: str | None) -> dict[str, Any]:
    if not path_str:
        return {}
    p = Path(path_str)
    if not p.is_file():
        raise FileNotFoundError(f"Config file not found: {p}")
    return json.loads(p.read_text(encoding="utf-8"))


def _parse_assumptions_arg(raw: str | list[str] | None) -> list[str]:
    if not raw:
        return []
    if isinstance(raw, list):
        return [str(x).strip() for x in raw if str(x).strip()]
    out: list[str] = []
    for chunk in str(raw).replace(",", ";").split(";"):
        if chunk.strip():
            out.append(chunk.strip())
    return out


def _parse_units_map_arg(raw: str | dict[str, str] | None) -> dict[str, str]:
    if not raw:
        return {}
    if isinstance(raw, dict):
        return {str(k): str(v) for k, v in raw.items()}
    p = Path(str(raw))
    if p.is_file():
        data = json.loads(p.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError(f"Units map file {p} must contain a JSON object.")
        return {str(k): str(v) for k, v in data.items()}
    data = json.loads(str(raw))
    if not isinstance(data, dict):
        raise ValueError("--units-map must be a JSON object or path to a JSON file.")
    return {str(k): str(v) for k, v in data.items()}


def _write_or_print(text: str, output_path: str | None, *, dry_run: bool = False) -> None:
    if output_path:
        if dry_run:
            print(f"[dry-run] Would write {len(text)} bytes to {output_path}")
            return
        out = Path(output_path)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(text, encoding="utf-8")
        print(f"Wrote report to {out}")
    else:
        sys.stdout.write(text)


def _summarize_steps(
    steps: list[StepResult], code_check: CodeCheckResult | None = None
) -> tuple[dict[str, int], str, str, str]:
    counts = {s: 0 for s in VALID_STATUSES}
    for st in steps:
        counts[st.status] = counts.get(st.status, 0) + 1
    if code_check is not None:
        counts[code_check.status] = counts.get(code_check.status, 0) + 1

    if counts[STATUS_FAIL] > 0:
        overall_status = STATUS_FAIL
        # Choose most descriptive failing verdict
        fail_verdicts = [s.verdict for s in steps if s.status == STATUS_FAIL]
        if code_check and code_check.status == STATUS_FAIL:
            fail_verdicts.append(code_check.verdict)
        overall_verdict = fail_verdicts[0] if fail_verdicts else VERDICT_COUNTEREXAMPLE
        note = "Velvet rope stays clipped. Fix the flagged equations, missing assumptions, or unit clashes."
    elif counts[STATUS_UNKNOWN] > 0:
        overall_status = STATUS_UNKNOWN
        overall_verdict = VERDICT_INCONCLUSIVE
        note = "Some steps could not be proved or falsified; manual inspection required."
    elif counts[STATUS_WARNING] > 0:
        overall_status = STATUS_WARNING
        overall_verdict = VERDICT_NUMERICALLY_CHECKED
        note = "Spot-checked numerically with no counterexamples, but at least one step lacks formal symbolic proof."
    elif counts[STATUS_PASS] > 0:
        overall_status = STATUS_PASS
        overall_verdict = VERDICT_PROVED
        note = "All equation IDs, domain bounds, and SI units check out. Welcome inside."
    else:
        overall_status = STATUS_NOT_RUN
        overall_verdict = VERDICT_INCONCLUSIVE
        note = "No verification checks ran."

    return counts, overall_status, overall_verdict, note


def _build_symbol_table(
    steps: list[StepInput], global_assump: list[str], units_map: dict[str, str]
) -> list[dict[str, Any]]:
    syms_info: dict[str, dict[str, Any]] = {}
    all_assumps = list(global_assump)
    for st in steps:
        all_assumps.extend(st.assumptions)
        u_merged = {**units_map, **st.units}
        for side in (st.lhs, st.rhs):
            try:
                ast_node = parse_expression(side)
                for s in extract_symbols(ast_node):
                    entry = syms_info.setdefault(
                        s,
                        {"symbol": s, "unit": u_merged.get(s, "unmapped"), "assumptions": []},
                    )
                    if entry["unit"] == "unmapped" and s in u_merged:
                        entry["unit"] = u_merged[s]
            except ValueError:
                pass
    aset = AssumptionSet(all_assumps)
    for item in aset.parsed:
        for s in item.symbols:
            if s in syms_info and item.raw not in syms_info[s]["assumptions"]:
                syms_info[s]["assumptions"].append(item.raw)
    return [syms_info[k] for k in sorted(syms_info)]


def _evaluate_derivation(
    target: str,
    steps: list[StepInput],
    global_assump: list[str],
    global_units: dict[str, str],
    *,
    mode: str,
    seed: int,
    samples: int,
    rtol: float,
    atol: float,
    symbolic_only: bool = False,
    numeric_only: bool = False,
    units_only: bool = False,
) -> AuditReport:
    results: list[StepResult] = []
    prev_step: StepInput | None = None

    for step in steps:
        merged_assump_raw = list(global_assump) + list(step.assumptions)
        assump = AssumptionSet(merged_assump_raw)
        merged_units = {**global_units, **step.units}
        lhs_ast = parse_expression(step.lhs)
        rhs_ast = parse_expression(step.rhs)
        step_syms = sorted(set(extract_symbols(lhs_ast) + extract_symbols(rhs_ast)))

        unit_res = check_equation_units(step.lhs, step.rhs, merged_units)

        if units_only:
            verdict = unit_res.verdict if unit_res.status != STATUS_NOT_RUN else VERDICT_INCONCLUSIVE
            status = unit_res.status
            results.append(
                StepResult(
                    step_id=step.step_id,
                    title=step.title,
                    lhs=step.lhs,
                    rhs=step.rhs,
                    verdict=verdict,
                    status=status,
                    symbols=step_syms,
                    assumptions_used=assump.raw_items,
                    unit_check=unit_res,
                    message=unit_res.message,
                    bouncer_quip=QUIPS_BY_VERDICT.get(verdict, ""),
                    fix="Ensure both sides share identical SI base dimensions and transcendental inputs are dimensionless.",
                )
            )
            prev_step = step
            continue

        if step.kind == "definition":
            # Definitions establish physical/model relations rather than algebraic tautologies
            if unit_res.status == STATUS_FAIL:
                verdict = VERDICT_DIMENSION_MISMATCH
                status = STATUS_FAIL
                msg = unit_res.message
                fix = "Correct the formula factors so LHS and RHS carry identical SI dimensions."
            elif unit_res.status == STATUS_PASS:
                verdict = VERDICT_PROVED
                status = STATUS_PASS
                msg = f"Definition parsed safely and SI dimensions balance ({unit_res.lhs_dim})."
                fix = ""
            else:
                verdict = VERDICT_PROVED
                status = STATUS_PASS
                msg = "Definition parsed safely (no conflicting unit map supplied)."
                fix = ""
            results.append(
                StepResult(
                    step_id=step.step_id,
                    title=step.title,
                    lhs=step.lhs,
                    rhs=step.rhs,
                    verdict=verdict,
                    status=status,
                    symbols=step_syms,
                    assumptions_used=assump.raw_items,
                    unit_check=unit_res,
                    message=msg,
                    bouncer_quip=QUIPS_BY_VERDICT[verdict],
                    fix=fix,
                )
            )
            prev_step = step
            continue

        if numeric_only:
            cx_verdict, witness, tested, cx_note = find_counterexample(
                step.lhs, step.rhs, assump, seed=seed, samples=samples, rtol=rtol, atol=atol
            )
            status = VERDICT_TO_STATUS[cx_verdict]
            results.append(
                StepResult(
                    step_id=step.step_id,
                    title=step.title,
                    lhs=step.lhs,
                    rhs=step.rhs,
                    verdict=cx_verdict,
                    status=status,
                    symbols=step_syms,
                    assumptions_used=assump.raw_items,
                    counterexample=witness,
                    unit_check=unit_res,
                    numeric_summary=cx_note,
                    message=cx_note,
                    bouncer_quip=QUIPS_BY_VERDICT[cx_verdict],
                    fix="Repair the equation or add missing domain bounds." if status == STATUS_FAIL else "",
                )
            )
            prev_step = step
            continue

        # Full symbolic -> counterexample -> unit check pipeline
        sym_out = verify_step_symbolic(step, assump, prev_step=prev_step)
        verdict = sym_out.verdict
        missing = list(sym_out.missing_assumptions)
        witness: CounterexampleWitness | None = None
        num_note = ""
        msg = sym_out.message
        fix = sym_out.fix

        if verdict == VERDICT_MISSING_ASSUMPTION and not symbolic_only:
            # Probe unconstrained domain to surface concrete witness for the missing guard
            _, witness, _, num_note = find_counterexample(
                step.lhs, step.rhs, AssumptionSet([]), seed=seed, samples=24, rtol=rtol, atol=atol
            )
        elif verdict == VERDICT_INCONCLUSIVE and not symbolic_only:
            cx_verdict, witness, tested, num_note = find_counterexample(
                step.lhs, step.rhs, assump, seed=seed, samples=samples, rtol=rtol, atol=atol
            )
            verdict = cx_verdict
            msg = num_note
            if verdict == VERDICT_COUNTEREXAMPLE:
                fix = "Equation fails at the witness assignment; revise the derivation step."

        # Dimensional mismatch overrides pass/warning
        if unit_res.status == STATUS_FAIL and verdict in (VERDICT_PROVED, VERDICT_NUMERICALLY_CHECKED, VERDICT_INCONCLUSIVE):
            verdict = VERDICT_DIMENSION_MISMATCH
            msg = unit_res.message
            fix = "Align SI dimensions across LHS and RHS."

        status = VERDICT_TO_STATUS[verdict]
        results.append(
            StepResult(
                step_id=step.step_id,
                title=step.title,
                lhs=step.lhs,
                rhs=step.rhs,
                verdict=verdict,
                status=status,
                symbols=step_syms,
                assumptions_used=assump.raw_items,
                missing_assumptions=missing,
                counterexample=witness,
                unit_check=unit_res,
                numeric_summary=num_note,
                message=msg,
                bouncer_quip=QUIPS_BY_VERDICT[verdict],
                fix=fix,
                sympy_used=sym_out.sympy_used,
            )
        )
        prev_step = step

    counts, ov_status, ov_verdict, b_note = _summarize_steps(results)
    sym_table = _build_symbol_table(steps, global_assump, global_units)
    return AuditReport(
        target=target,
        mode=mode,
        overall_status=ov_status,
        overall_verdict=ov_verdict,
        bouncer_note=b_note,
        summary_counts=counts,
        assumptions=global_assump,
        units_map=global_units,
        symbol_table=sym_table,
        steps=results,
        rtol=rtol,
        atol=atol,
        seed=seed,
        samples=samples,
        timestamp=datetime.now(timezone.utc).isoformat(timespec="seconds"),
    )


def _add_common_flags(p: argparse.ArgumentParser, *, is_subparser: bool = False) -> None:
    sup = argparse.SUPPRESS
    p.add_argument("--assumptions", default=sup if is_subparser else None, help="Semicolon-separated assumptions (e.g. 'x != 1; a > 0').")
    p.add_argument("--units-map", default=sup if is_subparser else None, help="JSON string or path mapping symbols to SI units.")
    p.add_argument("--rtol", type=float, default=sup if is_subparser else None, help="Relative numeric tolerance (default: 1e-6).")
    p.add_argument("--atol", type=float, default=sup if is_subparser else None, help="Absolute numeric tolerance (default: 1e-9).")
    p.add_argument("--seed", type=int, default=sup if is_subparser else None, help="Deterministic RNG seed for counterexample sampling (default: 42).")
    p.add_argument("--samples", type=int, default=sup if is_subparser else None, help="Number of numeric samples per step (default: 64).")
    p.add_argument("--fail-on-error", action="store_true", default=sup if is_subparser else False, help="Exit with status 1 if any FAIL verdict occurs.")
    p.add_argument("--config", metavar="FILE", default=sup if is_subparser else None, help="Load JSON configuration defaults.")
    p.add_argument("--output", "-o", metavar="FILE", default=sup if is_subparser else None, help="Write report output to FILE.")
    p.add_argument(
        "--format",
        "-f",
        choices=["terminal", "json", "markdown", "html"],
        default=sup if is_subparser else None,
        help="Output format (default: terminal).",
    )
    p.add_argument("--verbose", "-v", action="store_true", default=sup if is_subparser else False, help="Show symbol table, detailed evidence, and quips.")
    p.add_argument("--quiet", "-q", action="store_true", default=sup if is_subparser else False, help="Print one-line summary verdict only.")
    p.add_argument("--dry-run", action="store_true", default=sup if is_subparser else False, help="Preview planned writes without creating files.")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog=ALIAS,
        description=(
            f"{PROJECT_NAME} v{VERSION} — Velvet-rope Sigma nightclub doorman checking equation IDs, "
            "domain assumptions, SI dimensions, boundary limits, and Python reference code."
        ),
    )
    parser.add_argument("--version", action="version", version=f"{PROJECT_NAME} ({ALIAS}) {VERSION}")
    _add_common_flags(parser, is_subparser=False)

    sub_common = argparse.ArgumentParser(add_help=False)
    _add_common_flags(sub_common, is_subparser=True)

    sub = parser.add_subparsers(dest="command", required=True)

    p_sym = sub.add_parser("symbols", parents=[sub_common], help="Extract symbols, denominators, and domain obligations.")
    p_sym.add_argument("target", help="Equation string, .json derivation, or .tex manuscript.")

    p_der = sub.add_parser("derive", parents=[sub_common], help="Verify derivation steps symbolically, numerically, and dimensionally.")
    p_der.add_argument("target", help="Equation string ('lhs = rhs'), .json derivation, or .tex manuscript.")
    p_der.add_argument("--symbolic-only", action="store_true", help="Skip numeric counterexample fallback when symbolic prover is inconclusive.")

    p_cx = sub.add_parser("counterexample", parents=[sub_common], help="Probe boundary points and seeded samples for counterexamples.")
    p_cx.add_argument("target", help="Equation string ('lhs = rhs'), .json derivation, or .tex manuscript.")

    p_unit = sub.add_parser("units", parents=[sub_common], help="Check SI base-dimension consistency across equations.")
    p_unit.add_argument("target", help="Equation string ('lhs = rhs'), .json derivation, or .tex manuscript.")

    p_lim = sub.add_parser("limits", parents=[sub_common], help="Probe poles, domain walls, and asymptotic behavior.")
    p_lim.add_argument("target", help="Expression, equation, .json derivation, or .tex manuscript.")
    p_lim.add_argument("--var", default=None, help="Variable name to probe.")
    p_lim.add_argument("--to", type=float, default=None, help="Specific numeric point to approach from left/right.")

    p_code = sub.add_parser("code", parents=[sub_common], help="Check a Python function (via safe AST) against a mathematical formula.")
    p_code.add_argument("target", help="Path to Python .py file.")
    p_code.add_argument("--formula", required=True, help="Mathematical formula to match (e.g. '(x^2 - 1)/(x - 1)').")
    p_code.add_argument("--func", default=None, help="Python function name in the target file.")

    p_rep = sub.add_parser("report", parents=[sub_common], help="Generate a full combined Proof Receipt (derive + units + limits + optional code).")
    p_rep.add_argument("target", help="Equation string, .json derivation, or .tex manuscript.")
    p_rep.add_argument("--code", dest="code_file", default=None, help="Optional Python reference file to verify alongside the derivation.")
    p_rep.add_argument("--formula", default=None, help="Formula for --code check (defaults to last step's RHS if omitted).")
    p_rep.add_argument("--func", default=None, help="Function name for --code check.")

    p_demo = sub.add_parser("demo", parents=[sub_common], help="Run the bundled offline manuscript derivation demo.")
    p_demo.add_argument("--clean", action="store_true", help="Run the clean conditional derivation fixture instead of bad_derivation.json.")

    sub.add_parser("doctor", parents=[sub_common], help="Verify Python runtime, optional SymPy/Pint adapters, and fixtures.")

    p_host = sub.add_parser("install-host", parents=[sub_common], help="Install portable /mathcheck skill into a host workspace.")
    p_host.add_argument("host", choices=sorted(HOST_TARGETS), help="Target AI host (claude, antigravity, codex, cursor).")
    p_host.add_argument("--workspace", default=".", help="Workspace directory path (default: .).")

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    try:
        cfg = _load_config(args.config)
    except (FileNotFoundError, json.JSONDecodeError) as err:
        sys.stderr.write(f"Configuration error: {err}\n")
        return 2

    cli_assump = _parse_assumptions_arg(args.assumptions)
    cfg_assump = _parse_assumptions_arg(cfg.get("assumptions"))
    try:
        cli_units = _parse_units_map_arg(args.units_map)
        cfg_units = _parse_units_map_arg(cfg.get("units_map"))
    except (ValueError, json.JSONDecodeError) as err:
        sys.stderr.write(f"Units map error: {err}\n")
        return 2

    rtol = float(args.rtol if args.rtol is not None else cfg.get("rtol", 1e-6))
    atol = float(args.atol if args.atol is not None else cfg.get("atol", 1e-9))
    seed = int(args.seed if args.seed is not None else cfg.get("seed", 42))
    samples = int(args.samples if args.samples is not None else cfg.get("samples", 64))
    fail_on_error = bool(args.fail_on_error or cfg.get("fail_on_error", False))
    fmt = (args.format or cfg.get("format") or "terminal").lower()
    output_path = args.output or cfg.get("output")
    verbose = bool(args.verbose or cfg.get("verbose", False))
    quiet = bool(args.quiet or cfg.get("quiet", False))
    dry_run = bool(args.dry_run)
    cmd = args.command

    if cmd == "doctor":
        bad_demo = _find_demo_file(clean=False)
        clean_demo = _find_demo_file(clean=True)
        info = {
            "tool": PROJECT_NAME,
            "alias": ALIAS,
            "version": VERSION,
            "python": platform.python_version(),
            "platform": platform.platform(),
            "zero_dependency_core": True,
            "safe_parser_no_eval": True,
            "optional_sympy": HAS_SYMPY,
            "optional_pint": HAS_PINT,
            "bad_demo_fixture": str(bad_demo) if bad_demo else "missing",
            "clean_demo_fixture": str(clean_demo) if clean_demo else "missing",
        }
        if fmt == "json":
            _write_or_print(json.dumps(info, indent=2) + "\n", output_path, dry_run=dry_run)
        else:
            lines = [
                f"{PROJECT_NAME} ({ALIAS} v{VERSION}) Doctor",
                f"  Python         : {info['python']} ({platform.system()})",
                "  Zero-Dep Core  : OK (safe recursive-descent parser, rational normalizer, SI unit algebra)",
                f"  SymPy Adapter  : {'installed (extended symbolic checks active)' if HAS_SYMPY else 'not installed (pure-Python core active)'}",
                f"  Pint Adapter   : {'installed (SI unit cross-check active)' if HAS_PINT else 'not installed (pure-Python SI algebra active)'}",
                f"  Demo Fixtures  : bad={info['bad_demo_fixture']} | clean={info['clean_demo_fixture']}",
            ]
            _write_or_print("\n".join(lines) + "\n", output_path, dry_run=dry_run)
        return 0

    if cmd == "install-host":
        src = _find_skill_source()
        dest = Path(args.workspace).resolve() / HOST_TARGETS[args.host]
        if dry_run:
            print(f"[dry-run] Would copy {src} -> {dest}")
            return 0
        if dest.exists():
            shutil.rmtree(dest)
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(src, dest, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        print(f"Installed /{ALIAS} skill for {args.host} at {dest}")
        return 0

    if cmd == "code":
        assump = AssumptionSet(cfg_assump + cli_assump)
        try:
            cc = check_python_code(
                args.target,
                args.formula,
                assump,
                func_name=args.func,
                seed=seed,
                samples=samples,
                rtol=rtol,
                atol=atol,
            )
        except (UnsafeExpressionError, MathSyntaxError) as err:
            sys.stderr.write(f"Rejected unsafe or invalid formula: {err}\n")
            return 2

        counts, ov_status, ov_verdict, b_note = _summarize_steps([], code_check=cc)
        report = AuditReport(
            target=args.target,
            mode="code",
            overall_status=ov_status,
            overall_verdict=ov_verdict,
            bouncer_note=b_note,
            summary_counts=counts,
            assumptions=assump.raw_items,
            units_map={**cfg_units, **cli_units},
            code_check=cc,
            rtol=rtol,
            atol=atol,
            seed=seed,
            samples=samples,
            timestamp=datetime.now(timezone.utc).isoformat(timespec="seconds"),
        )
        _emit_report(report, fmt=fmt, output_path=output_path, verbose=verbose, quiet=quiet, dry_run=dry_run)
        return 1 if (fail_on_error and report.overall_status == STATUS_FAIL) else 0

    if cmd == "limits":
        assump = AssumptionSet(cfg_assump + cli_assump)
        try:
            p = Path(args.target)
            exprs: list[str] = []
            if p.is_file():
                steps, file_a, _, _ = load_steps_from_target(p)
                assump = AssumptionSet(cfg_assump + file_a + cli_assump)
                exprs = [s.lhs for s in steps]
            else:
                parsed = parse_math(args.target)
                exprs = [parsed.lhs.to_str()] if hasattr(parsed, "lhs") else [parsed.to_str()]
        except (UnsafeExpressionError, MathSyntaxError, ValueError) as err:
            sys.stderr.write(f"Parse error: {err}\n")
            return 2

        probes = []
        for ex in exprs:
            probes.extend(probe_limits(ex, assump, var_name=args.var, target_point=args.to))
        counts = {s: 0 for s in VALID_STATUSES}
        for pr in probes:
            counts[pr.status] = counts.get(pr.status, 0) + 1
        ov_status = STATUS_WARNING if counts[STATUS_WARNING] else (STATUS_PASS if probes else STATUS_NOT_RUN)
        report = AuditReport(
            target=args.target,
            mode="limits",
            overall_status=ov_status,
            overall_verdict=VERDICT_NUMERICALLY_CHECKED if probes else VERDICT_INCONCLUSIVE,
            bouncer_note="Probed poles, domain walls, and asymptotic behavior.",
            summary_counts=counts,
            assumptions=assump.raw_items,
            limits=probes,
            rtol=rtol,
            atol=atol,
            seed=seed,
            samples=samples,
            timestamp=datetime.now(timezone.utc).isoformat(timespec="seconds"),
        )
        _emit_report(report, fmt=fmt, output_path=output_path, verbose=verbose, quiet=quiet, dry_run=dry_run)
        return 0

    if cmd == "symbols":
        try:
            p = Path(args.target)
            if p.is_file():
                steps, file_a, file_u, _ = load_steps_from_target(p)
            else:
                node = parse_math(args.target)
                if hasattr(node, "lhs"):
                    steps = [StepInput(step_id="S01", title="Expression", lhs=node.lhs.to_str(), rhs=node.rhs.to_str())]
                else:
                    steps = [StepInput(step_id="S01", title="Expression", lhs=node.to_str(), rhs="0")]
                file_a, file_u = [], {}
        except (UnsafeExpressionError, MathSyntaxError, ValueError) as err:
            sys.stderr.write(f"Rejected input: {err}\n")
            return 2

        merged_a = cfg_assump + file_a + cli_assump
        merged_u = {**cfg_units, **file_u, **cli_units}
        sym_table = _build_symbol_table(steps, merged_a, merged_u)
        obligations: list[str] = []
        for st in steps:
            for side in (st.lhs, st.rhs):
                ast_n = parse_expression(side)
                for den in extract_denominators(ast_n):
                    obligations.append(f"{den.to_str()} != 0")
                for dc in extract_domain_calls(ast_n):
                    if dc.func == "sqrt":
                        obligations.append(f"{dc.arg.to_str()} >= 0")
                    elif dc.func in ("log", "ln"):
                        obligations.append(f"{dc.arg.to_str()} > 0")
        payload = {
            "target": args.target,
            "symbols": sym_table,
            "domain_obligations": sorted(set(obligations)),
            "assumptions": merged_a,
        }
        if fmt == "json":
            _write_or_print(json.dumps(payload, indent=2) + "\n", output_path, dry_run=dry_run)
        else:
            lines = [f"{PROJECT_NAME} ({ALIAS}) — Symbol & Domain Registry", f"Target: {args.target}", ""]
            for s in sym_table:
                lines.append(f"  {s['symbol']:<12} unit={s['unit']:<12} assumptions={', '.join(s['assumptions']) or 'none'}")
            lines.append("")
            lines.append("Detected Domain Obligations:")
            for ob in payload["domain_obligations"] or ["(none)"]:
                lines.append(f"  - {ob}")
            _write_or_print("\n".join(lines) + "\n", output_path, dry_run=dry_run)
        return 0

    # derive, counterexample, units, report, demo
    if cmd == "demo":
        demo_path = _find_demo_file(clean=bool(args.clean))
        if demo_path is None:
            sys.stderr.write("Bundled demo fixture not found under examples/paper-derivation/.\n")
            return 2
        target_str = str(demo_path)
    else:
        target_str = args.target

    try:
        steps, file_assump, file_units, raw_meta = load_steps_from_target(target_str)
    except (UnsafeExpressionError, MathSyntaxError, ValueError, json.JSONDecodeError) as err:
        sys.stderr.write(f"Input rejected: {err}\n")
        return 2

    merged_assump = cfg_assump + file_assump + cli_assump
    merged_units = {**cfg_units, **file_units, **cli_units}

    try:
        report = _evaluate_derivation(
            target_str,
            steps,
            merged_assump,
            merged_units,
            mode=cmd,
            seed=seed,
            samples=samples,
            rtol=rtol,
            atol=atol,
            symbolic_only=bool(getattr(args, "symbolic_only", False)),
            numeric_only=(cmd == "counterexample"),
            units_only=(cmd == "units"),
        )
    except (UnsafeExpressionError, MathSyntaxError, ValueError) as err:
        sys.stderr.write(f"Verification error: {err}\n")
        return 2

    if cmd == "report":
        # Add limit probes on any steps with denominators/domain calls
        for st in steps:
            report.limits.extend(probe_limits(st.lhs, AssumptionSet(merged_assump + st.assumptions)))
        code_file = getattr(args, "code_file", None) or raw_meta.get("reference_impl")
        if code_file:
            cpath = Path(code_file)
            if not cpath.is_file() and Path(target_str).is_file():
                cpath = Path(target_str).parent / code_file
            formula = getattr(args, "formula", None) or raw_meta.get("reference_formula") or steps[-1].rhs
            cc = check_python_code(
                cpath,
                formula,
                AssumptionSet(merged_assump),
                func_name=getattr(args, "func", None) or raw_meta.get("reference_func"),
                seed=seed,
                samples=samples,
                rtol=rtol,
                atol=atol,
            )
            report.code_check = cc
            report.summary_counts, report.overall_status, report.overall_verdict, report.bouncer_note = _summarize_steps(
                report.steps, code_check=cc
            )

    _emit_report(report, fmt=fmt, output_path=output_path, verbose=verbose, quiet=quiet, dry_run=dry_run)
    if fail_on_error and report.overall_status == STATUS_FAIL:
        return 1
    return 0


def _emit_report(
    report: AuditReport,
    *,
    fmt: str,
    output_path: str | None,
    verbose: bool,
    quiet: bool,
    dry_run: bool,
) -> None:
    if fmt == "json":
        rendered = render_json(report)
    elif fmt == "markdown":
        rendered = render_markdown(report)
    elif fmt == "html":
        rendered = render_html_receipt(report)
    else:
        rendered = render_terminal(report, verbose=verbose, quiet=quiet)
    _write_or_print(rendered, output_path, dry_run=dry_run)


if __name__ == "__main__":
    raise SystemExit(main())
