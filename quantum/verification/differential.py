"""Checks for the canonical simulator result contract against independent data."""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
import math

from quantum.backends.base import SimulationResult
from .math_checks import (
    MeasurementComparison, compare_measurements, is_normalized, pure_state_fidelity,
)


@dataclass(frozen=True)
class StateComparison:
    matches: bool
    fidelity: float
    max_probability_error: float


def compare_statevector_result(
    result: SimulationResult, expected: Sequence[complex], *, atol: float = 1e-8,
) -> StateComparison:
    """Check canonical amplitudes (up to phase) and the advertised probabilities."""
    n = len(expected)
    if n < 2 or n & (n - 1):
        raise ValueError("expected state must contain 2^n amplitudes for n >= 1")
    if not is_normalized(expected, atol=atol):
        raise ValueError("expected state must be normalized")
    if result.status != "COMPLETED" or result.statevector is None or result.counts:
        raise ValueError("a completed statevector-only result is required")
    if len(result.statevector) != n:
        raise ValueError("unexpected statevector size")
    try:
        observed = [complex(real, imag) for real, imag in result.statevector]
    except (TypeError, ValueError) as exc:
        raise ValueError("statevector must encode [real, imaginary] pairs") from exc
    if not is_normalized(observed, atol=atol):
        raise ValueError("backend statevector must be normalized")
    width = n.bit_length() - 1
    probabilities = {format(index, f"0{width}b"): abs(value) ** 2
                     for index, value in enumerate(observed)}
    if not result.probabilities or result.probabilities.keys() - probabilities.keys():
        raise ValueError("backend probabilities use invalid canonical basis labels")
    _check_probabilities(result.probabilities, atol)
    probability_error = max(abs(p - result.probabilities.get(key, 0))
                            for key, p in probabilities.items())
    fidelity = pure_state_fidelity(observed, expected)
    return StateComparison(1 - fidelity <= atol and probability_error <= atol,
                           fidelity, probability_error)


def _check_probabilities(probabilities: Mapping[str, float], atol: float) -> None:
    if (any(isinstance(p, bool) or not math.isfinite(p) or not 0 <= p <= 1 + atol
            for p in probabilities.values())
            or not math.isclose(math.fsum(probabilities.values()), 1, rel_tol=0, abs_tol=atol)):
        raise ValueError("backend probabilities must be finite, non-negative and sum to one")


def compare_measured_result(
    result: SimulationResult, expected: Mapping[str, float], *, alpha: float = 0.01,
) -> MeasurementComparison:
    """Check counts against an ideal reference, then verify result bookkeeping."""
    if result.status != "COMPLETED" or type(result.shots) is not int:
        raise ValueError("a completed sampled result with an integer shot total is required")
    comparison = compare_measurements(result.counts, expected, alpha=alpha)
    if result.shots != comparison.shots:
        raise ValueError("backend counts do not add up to its requested shot count")
    _check_probabilities(result.probabilities, atol=1e-10)
    if any(not math.isclose(result.counts.get(key, 0) / result.shots,
                            result.probabilities.get(key, 0), rel_tol=0, abs_tol=1e-10)
           for key in result.counts.keys() | result.probabilities.keys()):
        raise ValueError("backend probabilities disagree with the shot counts")
    if result.probabilities.keys() - result.counts.keys() - expected.keys():
        raise ValueError("backend probabilities use invalid classical outcome labels")
    return comparison
