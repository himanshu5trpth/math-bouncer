---
name: mathcheck
description: "Verify mathematical derivations, algebraic identities, domain assumptions, SI dimensional consistency, singularity limits, and Python reference code using a zero-dependency recursive-descent parser (no eval) and seeded counterexample probing. Use when checking equations in papers, LaTeX manuscripts, or numeric code, or running /mathcheck."
---

# Math Bouncer (`/mathcheck`)

*Bad equations don't get in.*

Math Bouncer acts as a velvet-rope Sigma nightclub doorman for scientific equations and derivations. It parses ASCII and LaTeX math with a safe allowlisted recursive-descent parser (zero `eval()` or `exec()`), checks algebraic equivalence under explicit domain assumptions, enforces SI dimensional balance, hunts for boundary counterexamples, and compares Python reference implementations against formulas.

## Short Command and Host Syntax

- **Terminal CLI**: `mathcheck --help` (or `python <skill-dir>/scripts/mathcheck.py --help`)
- **Antigravity**: `/mathcheck`
- **Claude**: `/math-bouncer:mathcheck`
- **ChatGPT / Codex**: Mention `Math Bouncer` or `$mathcheck` with the target derivation or equation

## Verification Workflow

### 1. Inspect Symbols and Domain Obligations (`symbols`)
Extract free symbols, denominators, and domain-restricted calls (`sqrt`, `log`, `ln`, `tan`) before verifying:

```shell
python <skill-dir>/scripts/mathcheck.py symbols examples/paper-derivation/bad_derivation.json
```

### 2. Audit Derivations (`derive`)
Verify every step symbolically, flag missing domain guards (`MISSING_ASSUMPTION`), detect counterexamples (`COUNTEREXAMPLE_FOUND`), and cross-check SI units (`DIMENSION_MISMATCH`):

```shell
python <skill-dir>/scripts/mathcheck.py derive examples/paper-derivation/bad_derivation.json --verbose
python <skill-dir>/scripts/mathcheck.py derive "(x^2 - 1)/(x - 1) = x + 1" --assumptions "x != 1"
```

Consult `references/grammar-and-assumptions.md` for supported ASCII/LaTeX syntax, assumption forms, and the 5-state summary taxonomy (`PASS`, `FAIL`, `WARNING`, `NOT_RUN`, `UNKNOWN`).

### 3. Check Units, Limits, and Reference Code (`units`, `limits`, `code`)
Run dedicated dimensional checks, pole/boundary probes, or AST-safe Python reference function checks:

```shell
python <skill-dir>/scripts/mathcheck.py units "F = m * v" --units-map '{"F":"N","m":"kg","v":"m/s"}'
python <skill-dir>/scripts/mathcheck.py limits "(x^2 - 1)/(x - 1)"
python <skill-dir>/scripts/mathcheck.py code examples/paper-derivation/reference_impl.py --formula "0.5 * m * v^2" --func kinetic_energy
```

### 4. Generate a Derivation Proof Receipt (`report`)
Emit a single-file offline dark-mode HTML **Derivation Proof Receipt** or JSON/Markdown summary for CI gates (`--fail-on-error`):

```shell
python <skill-dir>/scripts/mathcheck.py report examples/paper-derivation/bad_derivation.json --format html --output receipt.html
python <skill-dir>/scripts/mathcheck.py derive examples/paper-derivation/clean_derivation.json --fail-on-error
```

Consult `references/worked-example.md` for a step-by-step walkthrough of catching and fixing every bug in the bundled fixture.

## Offline Demo

Run the bundled derivation crime-scene fixture anytime with zero setup:

```shell
python <skill-dir>/scripts/mathcheck.py demo --verbose
```
