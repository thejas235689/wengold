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


@dataclass(frozen=True)
class DensityComparison:
    matches: bool
    trace_distance: float
    max_entry_error: float
    max_probability_error: float


def compare_density_result(
    result: SimulationResult, expected: Sequence[Sequence[complex]], *, atol: float = 1e-8,
) -> DensityComparison:
    """Compare a bounded exact ensemble with an independent density matrix.

    Reject malformed/nonphysical matrices and inconsistent basis probabilities
    rather than treating a sampled trajectory as the ensemble. Trace distance
    is half the trace norm of the difference between the two physical states.
    """
    import numpy as np

    if not math.isfinite(atol) or not 0 < atol < 1:
        raise ValueError("atol must be finite and between zero and one")

    def physical(matrix, label):
        if not np.all(np.isfinite(matrix)):
            raise ValueError(f"{label} density must contain finite entries")
        if (not np.allclose(matrix, matrix.conj().T, rtol=0, atol=atol)
                or not np.isclose(np.trace(matrix), 1, rtol=0, atol=atol)
                or np.linalg.eigvalsh((matrix + matrix.conj().T) / 2).min() < -atol):
            raise ValueError(f"{label} density must be Hermitian, trace-one and positive semidefinite")

    reference = np.asarray(expected, dtype=np.complex128)
    if (reference.ndim != 2 or reference.shape[0] != reference.shape[1]
            or not 2 <= reference.shape[0] <= 256
            or reference.shape[0] & (reference.shape[0] - 1)):
        raise ValueError("expected density must be a square 2^n matrix for 1..8 qubits")
    physical(reference, "expected")
    n = reference.shape[0]
    if (result.status != "COMPLETED" or result.density_matrix is None
            or result.statevector is not None or result.shots is not None or result.counts):
        raise ValueError("completed exact density-only result required")
    entries = np.asarray(result.density_matrix)
    if entries.shape != (n, n, 2) or entries.dtype.kind not in "iuf":
        raise ValueError("density must encode [row][column][real, imaginary] pairs")
    observed = entries[:, :, 0].astype(float) + 1j * entries[:, :, 1].astype(float)
    physical(observed, "backend")
    width = int(n).bit_length() - 1
    probabilities = {format(i, f"0{width}b"): float(p)
                     for i, p in enumerate(np.diag(observed).real)}
    if not result.probabilities or result.probabilities.keys() - probabilities.keys():
        raise ValueError("backend probabilities use invalid canonical basis labels")
    _check_probabilities(result.probabilities, atol)
    probability_error = max(abs(p - result.probabilities.get(key, 0))
                            for key, p in probabilities.items())
    delta = observed - reference
    trace_distance = float(np.abs(np.linalg.eigvalsh((delta + delta.conj().T) / 2)).sum() / 2)
    entry_error = float(np.abs(delta).max())
    return DensityComparison(trace_distance <= atol and probability_error <= atol,
                             trace_distance, entry_error, probability_error)
