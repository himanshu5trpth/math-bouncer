"""Reference Python implementations for Math Bouncer `code` verification."""

import math


def normalized_ratio(x: float) -> float:
    """Matches (x^2 - 1) / (x - 1) away from x = 1."""
    return (x * x - 1.0) / (x - 1.0)


def kinetic_energy(m: float, v: float) -> float:
    """Matches 0.5 * m * v^2."""
    return 0.5 * m * (v ** 2)


def buggy_softplus(x: float) -> float:
    """Intentional bug: omits +1 inside log(1 + exp(x))."""
    return math.log(math.exp(x))
