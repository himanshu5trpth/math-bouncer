<div align="center">

<img src="assets/logo.png" alt="Math Bouncer logo" width="220" />

# Math Bouncer

*Bad equations don't get in.*

[![MIT license](https://img.shields.io/badge/license-MIT-287c65)](LICENSE) [![Version 0.1.0](https://img.shields.io/badge/version-0.1.0-4268b2)](#status) [![Platforms](https://img.shields.io/badge/platforms-ChatGPT%20%7C%20Codex%20%7C%20Claude%20%7C%20Antigravity-6957a0)](#platform-packages) [![CI workflow](https://img.shields.io/badge/CI-unittest-3b82f6)](.github/workflows/ci.yml)

</div>

Math Bouncer (`mathcheck` / `/mathcheck`) checks mathematical derivations, LaTeX manuscript steps, SI unit equations, and Python reference implementations against explicit domain bounds. It parses ASCII and LaTeX math with a safe recursive-descent parser that never calls `eval()` or `exec()`, blocks silent division by zero and principal-root branch slips, hunts for boundary counterexamples, and prints a single-file offline HTML Derivation Proof Receipt.

## Why it matters and who benefits

Manuscript drafts and scientific scripts fail silently when a shortcut drops a pole or flips a sign. Canceling `(x - 1)` without stating `x != 1`, writing `sqrt(x^2) = x` over negative reals, splitting `log(a + b)` linearly, or equating force `F` to momentum `m * v` all look plausible at a glance and break downstream proofs or simulations.

- **Researchers and paper authors** audit `.tex` derivations and JSON proof steps before submission, catching missing denominator assumptions (`MISSING_ASSUMPTION`), principal-branch errors, and dimensional mismatches (`DIMENSION_MISMATCH`).
- **Scientific programmers and ML engineers** test Python reference implementations (`mathcheck code`) against closed-form formulas over seeded boundary inputs inside an AST sandbox without executing arbitrary module code.
- **Students and instructors** probe singularities and asymptotic limits (`mathcheck limits`), inspect exact counterexample witnesses, and review color-coded step cards inside an offline HTML Proof Receipt.

## How it works

![Math Bouncer quick overview](assets/overview.png)

## See it run

![Math Bouncer terminal and Proof Receipt walkthrough](assets/demo.gif)

[Read the full recorded command transcript](assets/demo-transcript.txt)

## Platform packages

| Platform | Skill location | Invocation |
| --- | --- | --- |
| Claude | `skills/mathcheck/SKILL.md` with `.claude-plugin/plugin.json` | `/math-bouncer:mathcheck` where plugin skills are supported |
| Antigravity | `skills/mathcheck/SKILL.md` with `plugin.json` | `/mathcheck` where skill slash commands are supported |
| ChatGPT / Codex | `skills/math-bouncer/SKILL.md` with `plugin.json` | Mention `Math Bouncer` or `$mathcheck` with your equations or file |
| GitHub / CLI | `math-bouncer/SKILL.md` with runtime, launchers, and tests | Run `mathcheck --help` locally or load the skill in a compatible host |

The core runtime requires Python 3.10 or newer and zero third-party packages. Installing optional `sympy` extends symbolic simplification, and optional `pint` adds unit-registry cross-checks.

## Install from GitHub or direct download

One repository works for **Claude**, **Antigravity**, **ChatGPT / Codex**, and local CLI use.

```shell
# Claude (run inside Claude)
/plugin marketplace add himanshu5trpth/math-bouncer
/plugin install math-bouncer@math-bouncer-marketplace

# Antigravity (Windows PowerShell)
git clone https://github.com/himanshu5trpth/math-bouncer.git "$HOME\.gemini\config\plugins\math-bouncer"

# Antigravity (macOS / Linux)
git clone https://github.com/himanshu5trpth/math-bouncer.git ~/.gemini/config/plugins/math-bouncer

# ChatGPT / Codex (Windows PowerShell)
git clone https://github.com/himanshu5trpth/math-bouncer.git "$HOME\.codex\skills\math-bouncer"

# Local CLI install via pip (zero-dependency core, or add [symbolic,units])
git clone https://github.com/himanshu5trpth/math-bouncer.git
cd math-bouncer
python -m pip install .
python -m pip install ".[symbolic,units]"
mathcheck --help

# Direct ZIP download
curl -L -o math-bouncer.zip https://github.com/himanshu5trpth/math-bouncer/archive/refs/heads/main.zip
```

After extracting the ZIP archive, run `python math-bouncer/scripts/mathcheck.py --help` or add the folder to `PATH` to call `mathcheck.cmd` on Windows and `sh ./mathcheck` on macOS or Linux. You can also copy the portable skill into any project workspace with `mathcheck install-host antigravity --workspace /path/to/project` (or `claude`, `codex`, `cursor`).

## Quick start

Run the bundled offline manuscript fixtures in `examples/paper-derivation/`:

```shell
mathcheck --help
mathcheck --version
mathcheck demo --verbose
mathcheck demo --clean --fail-on-error
mathcheck derive "(x^2 - 1)/(x - 1) = x + 1" --assumptions "x != 1"
mathcheck units "F = m * v" --units-map '{"F":"N","m":"kg","v":"m/s"}'
mathcheck limits "(x^2 - 1)/(x - 1)"
mathcheck code examples/paper-derivation/reference_impl.py --formula "0.5 * m * v^2" --func kinetic_energy
mathcheck report examples/paper-derivation/bad_derivation.json --format html --output receipt.html
mathcheck doctor
```

## Detailed workflow

![Math Bouncer full component architecture](assets/architecture.png)

1. **Safe AST parsing and symbol extraction (`safe_math_parser.py`)**: Reads inline ASCII or LaTeX strings, `.json` derivation suites, and `.tex` manuscripts (including `% mathcheck: assume ...` annotations). Tokenizes through an allowlisted grammar and rejects code-injection payloads such as `__import__`, `eval`, `exec`, `open`, brackets, quotes, and attribute chains.
2. **Symbolic verification and assumption tracking (`symbolic_verifier.py`)**: Parses inequalities (`x > 0`, `x >= 0`), non-equality guards (`x != 1`, `a != b`), and set bounds (`x in R_{>0}`). Normalizes multivariate rational expressions over exact `Fraction` coefficients with polynomial division, applies targeted root/log/trig rewrites, flags missing denominator or sign obligations, and delegates unhandled identities to optional `sympy` without ever calling `sympify` on raw strings.
3. **SI dimensional analysis (`unit_bouncer.py`)**: Evaluates 7-axis SI base dimensions `[M, L, T, I, Theta, N, J]` across addition, equality, fractional powers (`sqrt`), and transcendental calls (`exp`, `log`, `sin`, `cos`). Flags incompatible unit equations such as `F = m * v` with `DIMENSION_MISMATCH` and runs an optional `pint` cross-check when installed.
4. **Counterexample probing, limits, and AST-safe code checks (`counterexample_and_code.py`)**: When symbolic proof is inconclusive, probes poles, boundary values (`0`, `1`, `-1`, `1e-6`, `1e6`), and seeded domain samples. Passing finite samples yields `NUMERICALLY_CHECKED` (`WARNING`) with an explicit notice that sampling is not formal proof. The `code` subcommand walks a pure numeric subset of Python AST without running `exec()`, and `reporters.py` writes terminal, JSON, Markdown, and offline dark-mode HTML **Derivation Proof Receipt** files.

## Five-state taxonomy and step verdicts

| Step Verdict | Summary Status | Meaning |
| --- | --- | --- |
| `PROVED_IN_SCOPE` | `PASS` | Exact rational/symbolic equivalence or balanced definition proved within declared bounds |
| `COUNTEREXAMPLE_FOUND` | `FAIL` | Concrete assignment falsifies the equation or breaks one side inside scope |
| `MISSING_ASSUMPTION` | `FAIL` | Identity holds only after adding an unstated denominator non-zero, positive log, or branch sign guard |
| `DIMENSION_MISMATCH` | `FAIL` | SI base dimensions clash across addition, equality, or transcendental arguments |
| `NUMERICALLY_CHECKED` | `WARNING` | Passed seeded/boundary checks without counterexample; explicitly not a formal proof |
| `INCONCLUSIVE` | `UNKNOWN` | Outside symbolic normalizer scope and no valid in-scope points could evaluate |
| *(skipped)* | `NOT_RUN` | Optional check skipped (for example, units check when no `--units-map` is supplied) |

## Commands and options

| Command | Purpose |
| --- | --- |
| `mathcheck symbols TARGET` | List free symbols, unit bindings, and detected domain obligations |
| `mathcheck derive TARGET` | Verify equations or `.json`/`.tex` derivation steps symbolically, numerically, and dimensionally |
| `mathcheck counterexample TARGET` | Probe boundary points and seeded domain samples for falsifying witnesses |
| `mathcheck units TARGET` | Enforce SI base-dimension consistency across equations |
| `mathcheck limits TARGET` | Probe removable singularities, vertical poles, domain walls, and asymptotics |
| `mathcheck code PY_FILE --formula EXPR` | Compare a Python function (via safe AST evaluation) against a formula |
| `mathcheck report TARGET` | Generate a combined Derivation Proof Receipt (steps, units, limits, optional `--code`) |
| `mathcheck demo` | Run the offline `bad_derivation.json` (or `--clean`) manuscript fixture |
| `mathcheck install-host HOST --workspace DIR` | Copy the portable `/mathcheck` skill into `claude`, `antigravity`, `codex`, or `cursor` |
| `mathcheck doctor` | Verify Python runtime, optional `sympy`/`pint` adapters, and bundled fixtures |

Supported options: `--assumptions`, `--units-map`, `--rtol`, `--atol`, `--seed`, `--samples`, `--fail-on-error`, `--config`, `--output`, `--format {terminal,json,markdown,html}`, `--verbose`, `--quiet`, `--dry-run`, `--help`, `--version`.

## Testing

Run the standard-library test suite from the repository root:

```shell
python -m unittest discover -s tests -v
```

## Status

Version 0.1.0 is verified with `unittest` on Python 3.11 in the `smk` Conda environment, covering the zero-dependency recursive-descent parser, exact rational verifier, SI unit algebra, seeded counterexample prober, AST-safe Python code checker, and HTML Proof Receipt generator. A GitHub Actions CI matrix for Python 3.10, 3.11, and 3.12 lives in `.github/workflows/ci.yml`.

## License

MIT. Copyright (c) 2026 Himanshu Tripathi.
