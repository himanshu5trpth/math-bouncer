"""Comprehensive unit tests for Math Bouncer (`mathcheck`), zero-dependency core."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

TESTS_DIR = Path(__file__).resolve().parent
ROOT_DIR = TESTS_DIR.parent

if (ROOT_DIR / "math-bouncer" / "scripts" / "mathcheck.py").is_file():
    SCRIPTS_DIR = ROOT_DIR / "math-bouncer" / "scripts"
elif (ROOT_DIR / "src" / "mathcheck.py").is_file():
    SCRIPTS_DIR = ROOT_DIR / "src"
else:
    SCRIPTS_DIR = ROOT_DIR / "skills" / "mathcheck" / "scripts"

if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import mathcheck  # noqa: E402
from engine.counterexample_and_code import check_python_code, find_counterexample, probe_limits  # noqa: E402
from engine.models import (  # noqa: E402
    STATUS_FAIL,
    STATUS_NOT_RUN,
    STATUS_PASS,
    STATUS_UNKNOWN,
    STATUS_WARNING,
    StepInput,
    VERDICT_COUNTEREXAMPLE,
    VERDICT_DIMENSION_MISMATCH,
    VERDICT_INCONCLUSIVE,
    VERDICT_MISSING_ASSUMPTION,
    VERDICT_NUMERICALLY_CHECKED,
    VERDICT_PROVED,
)
from engine.safe_math_parser import (  # noqa: E402
    UnsafeExpressionError,
    evaluate_ast,
    extract_symbols,
    parse_equation,
    parse_expression,
)
from engine.symbolic_verifier import AssumptionSet, verify_step_symbolic  # noqa: E402
from engine.unit_bouncer import check_equation_units  # noqa: E402

EXAMPLES_DIR = ROOT_DIR / "examples" / "paper-derivation"
BAD_JSON = EXAMPLES_DIR / "bad_derivation.json"
CLEAN_JSON = EXAMPLES_DIR / "clean_derivation.json"
TEX_FILE = EXAMPLES_DIR / "manuscript_steps.tex"
REF_PY = EXAMPLES_DIR / "reference_impl.py"


class SafeParserTests(unittest.TestCase):
    def test_rejects_code_injection_strings(self) -> None:
        payloads = [
            "__import__('os').system('echo pwned')",
            "eval('1+1')",
            "exec('import os')",
            "open('/etc/passwd')",
            "lambda x: x + 1",
            "os.system('dir')",
            "x; import sys",
            "__builtins__",
            "foo(x) + 1",
            "x[0] + 1",
        ]
        for bad in payloads:
            with self.subTest(payload=bad):
                with self.assertRaises((UnsafeExpressionError, ValueError)):
                    parse_expression(bad)

    def test_parses_latex_and_ascii(self) -> None:
        eq = parse_equation(r"\frac{x^2 - 1}{x - 1} = x + 1")
        self.assertEqual(extract_symbols(eq), ["x"])
        self.assertAlmostEqual(evaluate_ast(eq.lhs, {"x": 3.0}), 4.0)

        trig = parse_equation(r"\sin^2(\theta) + \cos^2(\theta) = 1")
        self.assertEqual(extract_symbols(trig), ["theta"])
        self.assertAlmostEqual(evaluate_ast(trig.lhs, {"theta": 0.7}), 1.0)


class SymbolicAndCounterexampleTests(unittest.TestCase):
    def test_missing_assumption_division_by_zero_and_conditional_pass(self) -> None:
        step = StepInput(step_id="S1", title="Cancel", lhs="(x^2 - 1)/(x - 1)", rhs="x + 1")
        res_bad = verify_step_symbolic(step, AssumptionSet([]))
        self.assertEqual(res_bad.verdict, VERDICT_MISSING_ASSUMPTION)
        self.assertTrue(any("x - 1" in m for m in res_bad.missing_assumptions))

        res_ok = verify_step_symbolic(step, AssumptionSet(["x != 1"]))
        self.assertEqual(res_ok.verdict, VERDICT_PROVED)

    def test_sequential_transition_cancellation_requires_nonzero_factor(self) -> None:
        prev = StepInput(step_id="S1", title="Start", lhs="a * (x - 1)", rhs="b * (x - 1)")
        curr = StepInput(step_id="S2", title="Cancel", lhs="a", rhs="b", kind="transition")
        res_bad = verify_step_symbolic(curr, AssumptionSet([]), prev_step=prev)
        self.assertEqual(res_bad.verdict, VERDICT_MISSING_ASSUMPTION)

        res_ok = verify_step_symbolic(curr, AssumptionSet(["x != 1"]), prev_step=prev)
        self.assertEqual(res_ok.verdict, VERDICT_PROVED)

    def test_sqrt_square_branch_detection_and_conditional_pass(self) -> None:
        step = StepInput(step_id="S2", title="Root", lhs="sqrt(x^2)", rhs="x")
        res_bad = verify_step_symbolic(step, AssumptionSet([]))
        self.assertEqual(res_bad.verdict, VERDICT_MISSING_ASSUMPTION)

        res_pos = verify_step_symbolic(step, AssumptionSet(["x >= 0"]))
        self.assertEqual(res_pos.verdict, VERDICT_PROVED)

        step_neg = StepInput(step_id="S2n", title="Neg root", lhs="sqrt(x^2)", rhs="-x")
        res_neg = verify_step_symbolic(step_neg, AssumptionSet(["x <= 0"]))
        self.assertEqual(res_neg.verdict, VERDICT_PROVED)

    def test_log_product_conditional_and_log_sum_counterexample(self) -> None:
        good_log = StepInput(step_id="L1", title="Log prod", lhs="log(a * b)", rhs="log(a) + log(b)")
        self.assertEqual(verify_step_symbolic(good_log, AssumptionSet([])).verdict, VERDICT_MISSING_ASSUMPTION)
        self.assertEqual(verify_step_symbolic(good_log, AssumptionSet(["a > 0", "b > 0"])).verdict, VERDICT_PROVED)

        verdict, witness, _, _ = find_counterexample("log(a + b)", "log(a) + log(b)", AssumptionSet(["a > 0", "b > 0"]))
        self.assertEqual(verdict, VERDICT_COUNTEREXAMPLE)
        self.assertIsNotNone(witness)

    def test_unconditional_positive_denominator_passes_without_extra_assumptions(self) -> None:
        step = StepInput(step_id="S3", title="Always positive den", lhs="(x^2 + 1)/(x^2 + 1)", rhs="1")
        res = verify_step_symbolic(step, AssumptionSet([]))
        self.assertEqual(res.verdict, VERDICT_PROVED)

    def test_inconclusive_and_numerically_checked_handling(self) -> None:
        # sin(2*x) = 2*sin(x)*cos(x) is outside rational-only normalizer without sympy:
        # symbolic-only stays INCONCLUSIVE, full pipeline marks NUMERICALLY_CHECKED (WARNING, not formal proof).
        step = StepInput(step_id="T1", title="Double angle", lhs="sin(2*x)", rhs="2*sin(x)*cos(x)")
        sym_only = verify_step_symbolic(step, AssumptionSet([]))
        self.assertIn(sym_only.verdict, (VERDICT_INCONCLUSIVE, VERDICT_PROVED))

        verdict, witness, tested, note = find_counterexample("sin(2*x)", "2*sin(x)*cos(x)", AssumptionSet([]), samples=20)
        self.assertEqual(verdict, VERDICT_NUMERICALLY_CHECKED)
        self.assertIsNone(witness)
        self.assertGreater(tested, 10)
        self.assertIn("NOT a formal proof", note)

        # Contradictory assumptions leave 0 valid points -> INCONCLUSIVE
        v_inc, _, t_inc, _ = find_counterexample("sin(x)", "cos(x)", AssumptionSet(["x > 2", "x < 1"]))
        self.assertEqual(v_inc, VERDICT_INCONCLUSIVE)
        self.assertEqual(t_inc, 0)


class UnitBouncerTests(unittest.TestCase):
    def test_dimension_mismatch_and_valid_si_units(self) -> None:
        bad = check_equation_units("F", "m * v", {"F": "N", "m": "kg", "v": "m/s"})
        self.assertEqual(bad.status, STATUS_FAIL)
        self.assertEqual(bad.verdict, VERDICT_DIMENSION_MISMATCH)

        good = check_equation_units("F", "m * a", {"F": "N", "m": "kg", "a": "m/s^2"})
        self.assertEqual(good.status, STATUS_PASS)

        pendulum = check_equation_units("T_p", "2 * pi * sqrt(L / g)", {"T_p": "s", "L": "m", "g": "m/s^2"})
        self.assertEqual(pendulum.status, STATUS_PASS)

        bad_trig = check_equation_units("y", "sin(L)", {"y": "1", "L": "m"})
        self.assertEqual(bad_trig.status, STATUS_FAIL)
        self.assertEqual(bad_trig.verdict, VERDICT_DIMENSION_MISMATCH)

        skipped = check_equation_units("x + 1", "1 + x", {"F": "N"})
        self.assertEqual(skipped.status, STATUS_NOT_RUN)


class CodeAndLimitsTests(unittest.TestCase):
    def test_python_reference_code_pass_and_fail(self) -> None:
        ok = check_python_code(REF_PY, "0.5 * m * v^2", AssumptionSet([]), func_name="kinetic_energy")
        self.assertEqual(ok.status, STATUS_PASS)
        self.assertEqual(ok.verdict, VERDICT_NUMERICALLY_CHECKED)

        bad = check_python_code(REF_PY, "log(1 + exp(x))", AssumptionSet([]), func_name="buggy_softplus")
        self.assertEqual(bad.status, STATUS_FAIL)
        self.assertEqual(bad.verdict, VERDICT_COUNTEREXAMPLE)
        self.assertIsNotNone(bad.failing_input)

    def test_rejects_unsafe_python_reference_code(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "evil.py"
            p.write_text("import os\ndef f(x):\n    return os.system('echo hi')\n", encoding="utf-8")
            res = check_python_code(p, "x", AssumptionSet([]), func_name="f")
            self.assertEqual(res.status, STATUS_FAIL)
            self.assertIn("AST safety gate", res.message)

    def test_limits_detects_removable_singularity(self) -> None:
        probes = probe_limits("(x^2 - 1)/(x - 1)", AssumptionSet([]), var_name="x", target_point=1.0)
        self.assertEqual(len(probes), 1)
        self.assertIn("Removable singularity", probes[0].note)


class CliAndReportersTests(unittest.TestCase):
    def _run_cli(self, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, str(SCRIPTS_DIR / "mathcheck.py"), *args],
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )

    def test_cli_demo_bad_and_clean_with_fail_on_error(self) -> None:
        bad = self._run_cli("demo", "--fail-on-error", "--format", "json")
        self.assertEqual(bad.returncode, 1)
        payload = json.loads(bad.stdout)
        self.assertEqual(payload["overall_status"], STATUS_FAIL)
        verdicts = {s["step_id"]: s["verdict"] for s in payload["steps"]}
        self.assertEqual(verdicts["S01"], VERDICT_MISSING_ASSUMPTION)
        self.assertEqual(verdicts["S02"], VERDICT_MISSING_ASSUMPTION)
        self.assertEqual(verdicts["S03"], VERDICT_COUNTEREXAMPLE)
        self.assertEqual(verdicts["S04"], VERDICT_DIMENSION_MISMATCH)

        clean = self._run_cli("demo", "--clean", "--fail-on-error", "--format", "json")
        self.assertEqual(clean.returncode, 0)
        clean_payload = json.loads(clean.stdout)
        self.assertEqual(clean_payload["overall_status"], STATUS_PASS)

    def test_cli_dry_run_and_html_receipt(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out_html = Path(tmp) / "receipt.html"
            dry = self._run_cli("report", str(BAD_JSON), "--format", "html", "--output", str(out_html), "--dry-run")
            self.assertEqual(dry.returncode, 0)
            self.assertFalse(out_html.exists())
            self.assertIn("[dry-run]", dry.stdout)

            real = self._run_cli("report", str(CLEAN_JSON), "--format", "html", "--output", str(out_html))
            self.assertEqual(real.returncode, 0)
            self.assertTrue(out_html.is_file())
            html_text = out_html.read_text(encoding="utf-8")
            self.assertIn("Derivation Proof Receipt", html_text)
            self.assertIn("PROVED_IN_SCOPE", html_text)

    def test_cli_tex_symbols_doctor_and_install_host(self) -> None:
        tex_res = self._run_cli("derive", str(TEX_FILE), "--format", "json")
        self.assertEqual(tex_res.returncode, 0)
        tex_data = json.loads(tex_res.stdout)
        self.assertEqual(len(tex_data["steps"]), 3)
        self.assertEqual(tex_data["steps"][0]["verdict"], VERDICT_PROVED)
        self.assertEqual(tex_data["steps"][1]["verdict"], VERDICT_MISSING_ASSUMPTION)
        self.assertEqual(tex_data["steps"][2]["verdict"], VERDICT_PROVED)

        sym_res = self._run_cli("symbols", str(BAD_JSON), "--format", "json")
        self.assertEqual(sym_res.returncode, 0)
        self.assertIn("x - 1 != 0", sym_res.stdout)

        doc_res = self._run_cli("doctor", "--format", "json")
        self.assertEqual(doc_res.returncode, 0)
        doc_data = json.loads(doc_res.stdout)
        self.assertTrue(doc_data["zero_dependency_core"])
        self.assertTrue(doc_data["safe_parser_no_eval"])

        with tempfile.TemporaryDirectory() as tmp:
            inst = self._run_cli("install-host", "antigravity", "--workspace", tmp)
            self.assertEqual(inst.returncode, 0)
            self.assertTrue((Path(tmp) / ".agents" / "skills" / "mathcheck" / "SKILL.md").is_file())

    def test_cli_config_and_quiet_flags(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp) / "cfg.json"
            cfg.write_text(json.dumps({"assumptions": ["x != 1"], "quiet": True}), encoding="utf-8")
            res = self._run_cli("derive", "(x^2 - 1)/(x - 1) = x + 1", "--config", str(cfg))
            self.assertEqual(res.returncode, 0)
            self.assertIn("PASS (PROVED_IN_SCOPE)", res.stdout)


if __name__ == "__main__":
    unittest.main()
