"""Core data models, status taxonomy, and step verdicts for Math Bouncer (`mathcheck`)."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any

PROJECT_NAME = "Math Bouncer"
ALIAS = "mathcheck"
VERSION = "0.1.0"

# 5-state summary taxonomy
STATUS_PASS = "PASS"
STATUS_FAIL = "FAIL"
STATUS_WARNING = "WARNING"
STATUS_NOT_RUN = "NOT_RUN"
STATUS_UNKNOWN = "UNKNOWN"

VALID_STATUSES = {
    STATUS_PASS,
    STATUS_FAIL,
    STATUS_WARNING,
    STATUS_NOT_RUN,
    STATUS_UNKNOWN,
}

# Exact step verdicts
VERDICT_PROVED = "PROVED_IN_SCOPE"
VERDICT_COUNTEREXAMPLE = "COUNTEREXAMPLE_FOUND"
VERDICT_MISSING_ASSUMPTION = "MISSING_ASSUMPTION"
VERDICT_DIMENSION_MISMATCH = "DIMENSION_MISMATCH"
VERDICT_NUMERICALLY_CHECKED = "NUMERICALLY_CHECKED"
VERDICT_INCONCLUSIVE = "INCONCLUSIVE"

VALID_VERDICTS = {
    VERDICT_PROVED,
    VERDICT_COUNTEREXAMPLE,
    VERDICT_MISSING_ASSUMPTION,
    VERDICT_DIMENSION_MISMATCH,
    VERDICT_NUMERICALLY_CHECKED,
    VERDICT_INCONCLUSIVE,
}

VERDICT_TO_STATUS = {
    VERDICT_PROVED: STATUS_PASS,
    VERDICT_COUNTEREXAMPLE: STATUS_FAIL,
    VERDICT_MISSING_ASSUMPTION: STATUS_FAIL,
    VERDICT_DIMENSION_MISMATCH: STATUS_FAIL,
    VERDICT_NUMERICALLY_CHECKED: STATUS_WARNING,
    VERDICT_INCONCLUSIVE: STATUS_UNKNOWN,
}


@dataclass
class Assumption:
    """Parsed domain constraint such as `x != 1` or `a > 0`."""

    raw: str
    lhs: str
    op: str
    rhs: str
    symbols: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class StepInput:
    """Single mathematical claim or derivation transition."""

    step_id: str
    title: str
    lhs: str
    rhs: str
    assumptions: list[str] = field(default_factory=list)
    units: dict[str, str] = field(default_factory=dict)
    kind: str = "identity"  # identity | transition | definition
    line: int | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class CounterexampleWitness:
    """Concrete numeric assignment demonstrating a failure or domain clash."""

    assignment: dict[str, float]
    lhs_value: float | str | None
    rhs_value: float | str | None
    abs_diff: float | None = None
    note: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class UnitCheckResult:
    """Dimensional analysis verdict for an expression or equation."""

    status: str
    verdict: str
    lhs_dim: str = "unmapped"
    rhs_dim: str = "unmapped"
    message: str = ""
    evidence: str = ""
    pint_checked: bool = False

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class StepResult:
    """Complete verification output for one derivation step."""

    step_id: str
    title: str
    lhs: str
    rhs: str
    verdict: str
    status: str
    symbols: list[str] = field(default_factory=list)
    assumptions_used: list[str] = field(default_factory=list)
    missing_assumptions: list[str] = field(default_factory=list)
    counterexample: CounterexampleWitness | None = None
    unit_check: UnitCheckResult | None = None
    numeric_summary: str = ""
    message: str = ""
    bouncer_quip: str = ""
    fix: str = ""
    sympy_used: bool = False

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        return data


@dataclass
class CodeCheckResult:
    """Comparison of a Python function AST against a symbolic formula."""

    target: str
    function_name: str
    formula: str
    status: str
    verdict: str
    samples_tested: int = 0
    max_abs_err: float = 0.0
    max_rel_err: float = 0.0
    failing_input: dict[str, float] | None = None
    expected_value: float | str | None = None
    actual_value: float | str | None = None
    message: str = ""
    evidence: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class LimitProbe:
    """Boundary, singularity, or asymptotic probe result."""

    expression: str
    variable: str
    target_point: str
    kind: str  # pole | boundary | infinity
    left_value: str
    right_value: str
    status: str
    note: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class AuditReport:
    """Top-level report emitted across terminal, JSON, Markdown, and HTML Proof Receipt."""

    target: str
    mode: str
    overall_status: str
    overall_verdict: str
    bouncer_note: str
    summary_counts: dict[str, int]
    assumptions: list[str] = field(default_factory=list)
    units_map: dict[str, str] = field(default_factory=dict)
    symbol_table: list[dict[str, Any]] = field(default_factory=list)
    steps: list[StepResult] = field(default_factory=list)
    code_check: CodeCheckResult | None = None
    limits: list[LimitProbe] = field(default_factory=list)
    rtol: float = 1e-6
    atol: float = 1e-9
    seed: int = 42
    samples: int = 64
    timestamp: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "tool": PROJECT_NAME,
            "alias": ALIAS,
            "version": VERSION,
            "target": self.target,
            "mode": self.mode,
            "overall_status": self.overall_status,
            "overall_verdict": self.overall_verdict,
            "bouncer_note": self.bouncer_note,
            "summary_counts": self.summary_counts,
            "assumptions": self.assumptions,
            "units_map": self.units_map,
            "symbol_table": self.symbol_table,
            "steps": [s.to_dict() for s in self.steps],
            "code_check": self.code_check.to_dict() if self.code_check else None,
            "limits": [p.to_dict() for p in self.limits],
            "config": {
                "rtol": self.rtol,
                "atol": self.atol,
                "seed": self.seed,
                "samples": self.samples,
            },
            "timestamp": self.timestamp,
        }
