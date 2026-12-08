# Worked Example: Bouncing `bad_derivation.json` and Passing `clean_derivation.json`

## 1. Run the Offline Demo

```shell
mathcheck demo --verbose
```

Math Bouncer flags all four errors in `examples/paper-derivation/bad_derivation.json`:

1. **`S01` (`MISSING_ASSUMPTION` / `FAIL`)**: `(x^2 - 1)/(x - 1) = x + 1` simplifies algebraically away from the pole, but `x - 1 != 0` is missing. At `x = 1`, LHS is `0/0` undefined while RHS is `2`.
2. **`S02` (`MISSING_ASSUMPTION` / `FAIL`)**: `sqrt(x^2) = x` requires `x >= 0`. At `x = -2`, LHS is `2` while RHS is `-2`.
3. **`S03` (`COUNTEREXAMPLE_FOUND` / `FAIL`)**: `log(a + b) = log(a) + log(b)` fails almost everywhere even for `a > 0, b > 0` (for example, `a = 1, b = 1` gives `log(2) = 0.693147` vs `0`).
4. **`S04` (`DIMENSION_MISMATCH` / `FAIL`)**: `F = m * v` compares force `[M L T^-2]` against momentum `[M L T^-1]`.

## 2. Generate the HTML Proof Receipt

```shell
mathcheck report examples/paper-derivation/bad_derivation.json --format html --output receipt.html
```

Open `receipt.html` in any browser for an offline dark-mode card breakdown showing missing IDs, SI dimension checks, and red counterexample witness boxes.

## 3. Fix Assumptions & Units, Then Re-Verify

```shell
mathcheck demo --clean --fail-on-error
```

In `examples/paper-derivation/clean_derivation.json`:
- `S01` passes (`PROVED_IN_SCOPE`) with `x != 1`.
- `S02` passes (`PROVED_IN_SCOPE`) with `r >= 0`.
- `S03` passes (`PROVED_IN_SCOPE`) for `log(a * b) = log(a) + log(b)` with `a > 0; b > 0`.
- `S04` passes (`PROVED_IN_SCOPE`) for `F = m * a_acc` with matching `[M L T^-2]`.

Result: `PASS [PROVED_IN_SCOPE]` with exit code `0`.
