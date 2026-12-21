"""Backend-independent mathematical checks for finite state and gate data."""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
import math


def _finite(values: Sequence[complex]) -> None:
    if any(not (math.isfinite(value.real) and math.isfinite(value.imag)) for value in values):
        raise ValueError("quantum amplitudes must be finite")


def _tolerance(value: float) -> None:
    if not math.isfinite(value) or value < 0:
        raise ValueError("tolerance must be finite and non-negative")


def state_norm(amplitudes: Sequence[complex]) -> float:
    _finite(amplitudes)
    return math.fsum(value.real * value.real + value.imag * value.imag
                     for value in amplitudes)


def is_normalized(amplitudes: Sequence[complex], *, atol: float = 1e-10) -> bool:
    _tolerance(atol)
    return math.isclose(state_norm(amplitudes), 1.0, rel_tol=0.0, abs_tol=atol)


def pure_state_fidelity(a: Sequence[complex], b: Sequence[complex]) -> float:
    if len(a) != len(b) or len(a) == 0:
        raise ValueError("statevectors must have equal non-zero length")
    na, nb = state_norm(a), state_norm(b)
    if na == 0 or nb == 0 or not (math.isfinite(na) and math.isfinite(nb)):
        raise ValueError("a finite non-zero state norm is required")
    # Normalize before multiplication to avoid squaring a large raw overlap.
    sa, sb = math.sqrt(na), math.sqrt(nb)
    overlap = sum((x / sa).conjugate() * (y / sb) for x, y in zip(a, b))
    return min(1.0, abs(overlap) ** 2)


def _square(matrix: Sequence[Sequence[complex]]) -> int:
    n = len(matrix)
    if n == 0 or any(len(row) != n for row in matrix):
        raise ValueError("matrix must be non-empty and square")
    for row in matrix:
        _finite(row)
    return n


def unitary_residual(matrix: Sequence[Sequence[complex]]) -> float:
    """Maximum absolute entry of U†U − I, not a distance to another matrix."""
    n = _square(matrix)
    worst = 0.0
    for i in range(n):
        for j in range(n):
            value = sum(matrix[k][i].conjugate() * matrix[k][j] for k in range(n))
            expected = 1.0 if i == j else 0.0
            error = abs(value - expected)
            if not math.isfinite(error):
                raise ValueError("matrix arithmetic exceeded finite precision")
            worst = max(worst, error)
    return worst


def unitaries_equivalent(
    a: Sequence[Sequence[complex]], b: Sequence[Sequence[complex]], *, atol: float = 1e-9,
) -> bool:
    """Compare unitary matrices up to a single common global phase."""
    _tolerance(atol)
    n = _square(a)
    if _square(b) != n:
        raise ValueError("unitary matrices must have equal dimensions")
    if unitary_residual(a) > atol or unitary_residual(b) > atol:
        raise ValueError("both matrices must be unitary within tolerance")
    # A unitary must have a nonzero entry. The largest entry avoids deriving
    # the phase from a near-zero reference.
    i, j = max(((r, c) for r in range(n) for c in range(n)), key=lambda rc: abs(a[rc[0]][rc[1]]))
    if a[i][j] == 0 or b[i][j] == 0:
        return False
    ratio = b[i][j] / a[i][j]
    phase = ratio / abs(ratio)
    return all(abs(v - phase * u) <= atol for ar, br in zip(a, b) for u, v in zip(ar, br))


@dataclass(frozen=True)
class MeasurementComparison:
    """A rejection or non-rejection of a specified ideal distribution."""

    compatible: bool
    shots: int
    alpha: float
    bound: float
    largest_deviation: float
    unexpected_outcomes: tuple[str, ...]


def compare_measurements(
    counts: Mapping[str, int], expected: Mapping[str, float], *, alpha: float = 0.01,
) -> MeasurementComparison:
    """Two-sided simultaneous Hoeffding bound for independent samples.

    The per-bin error threshold is sqrt(log(2*k/alpha)/(2*N)), by a union
    bound over k positive-probability bins. A positive count on a zero-mass
    outcome is always incompatible with the exact reference. A compatible
    sample does not establish distribution equality or a backend proof.
    """
    if not math.isfinite(alpha) or not 0 < alpha < 1:
        raise ValueError("alpha must be strictly between zero and one")
    keys = tuple(expected) + tuple(counts)
    if not keys or any(not isinstance(key, str) or not key or
                       len(key) != len(keys[0]) or set(key) - {"0", "1"} for key in keys):
        raise ValueError("outcome keys must be non-empty binary strings of equal width")
    if any(type(count) is not int or count < 0 for count in counts.values()):
        raise ValueError("shot counts must be non-negative integers")
    if any(isinstance(p, bool) or not math.isfinite(p) or not 0 <= p <= 1
           for p in expected.values()):
        raise ValueError("expected probabilities must be finite and between zero and one")
    if not math.isclose(math.fsum(expected.values()), 1.0, rel_tol=0.0, abs_tol=1e-12):
        raise ValueError("expected probabilities must sum to one")
    shots = sum(counts.values())
    if shots == 0:
        raise ValueError("at least one measurement shot is required")
    support = {key: p for key, p in expected.items() if p > 0}
    unexpected = tuple(sorted(key for key, count in counts.items() if count and key not in support))
    bound = min(1.0, math.sqrt((math.log(2 * len(support)) - math.log(alpha)) / (2 * shots)))
    deviation = max(abs(counts.get(key, 0) / shots - expected.get(key, 0))
                    for key in set(keys))
    return MeasurementComparison(not unexpected and deviation <= bound,
                                 shots, alpha, bound, deviation, unexpected)
