# Grammar, Assumptions, Units, and Verdict Taxonomy

## 1. Safe Parser Grammar (No `eval` or `exec`)

Math Bouncer parses scalar ASCII and LaTeX expressions through a strict allowlisted recursive-descent parser:

- **Operators**: `+`, `-`, `*`, `/`, `^`, `**`, implicit multiplication (`2x`, `2(x+1)`), single `=` equations.
- **LaTeX macros**: `\frac{a}{b}`, `\sqrt{x}`, `\cdot`, `\times`, `\div`, `\left( ... \right)`, `\left| ... \right|`, `\pi`, Greek letters (`\alpha`, `\beta`, `\gamma`, `\theta`, `\sigma`, `\Delta`), subscripts (`v_0`, `x_{max}`).
- **Allowlisted functions**: `sqrt`, `log`, `ln`, `exp`, `sin`, `cos`, `tan`, `abs`, `arcsin`, `arccos`, `arctan`, `sinh`, `cosh`, `tanh`, `floor`, `ceil`.
- **Constants**: `pi`, `e`.
- **Rejected inputs**: dunders (`__`), quotes, brackets (`[...]`), semicolons inside expressions, attribute access (`obj.attr`), and unknown keywords (`import`, `lambda`, `eval`, `exec`, `open`).

## 2. Domain Assumptions (`--assumptions`)

Pass semicolon-separated or list-formatted assumptions:

- Inequalities: `x > 0`, `x >= 0`, `x < 0`, `x <= 0`, `a > b`
- Non-equality guards: `x != 1`, `a != b`, `x - 1 != 0`
- Set shorthands: `x in R_{>0}`, `r in R_{>=0}`, `x in R\{0}`, `n in Z+`

In `.tex` manuscripts, attach step-local assumptions directly above an equation with `% mathcheck: assume x != 1`.

## 3. Verdicts and 5-State Summary Taxonomy

| Step Verdict | Summary Status | Meaning |
| --- | --- | --- |
| `PROVED_IN_SCOPE` | `PASS` | Exact rational/symbolic equivalence or balanced definition proved under declared assumptions |
| `COUNTEREXAMPLE_FOUND` | `FAIL` | Concrete assignment falsifies equality (or breaks one side while the other stays finite) |
| `MISSING_ASSUMPTION` | `FAIL` | Identity requires unstated denominator non-zero, positive log, or principal-branch sign assumption |
| `DIMENSION_MISMATCH` | `FAIL` | SI base dimensions `[M, L, T, I, Theta, N, J]` clash across `+`, `-`, `=`, or transcendental args |
| `NUMERICALLY_CHECKED` | `WARNING` | Passed seeded/boundary samples without counterexample; explicitly **not** a formal symbolic proof |
| `INCONCLUSIVE` | `UNKNOWN` | Outside symbolic normalizer scope and no valid in-scope samples could decide |
| *(skipped)* | `NOT_RUN` | Optional check skipped (for example, units check when `--units-map` is absent) |
