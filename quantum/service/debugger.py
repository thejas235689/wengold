"""Gate-by-gate statevector replay for the Quantum Studio debugger.

The first debugger milestone intentionally supports unitary-only circuits. It
replays each prefix through the selected backend, producing state snapshots
without pretending to support mid-circuit measurement or reset.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from quantum.core.circuit_ir import Circuit, NON_UNITARY, Operation, validate_circuit


class QuantumDebugError(ValueError):
    """Raised when a circuit cannot be represented safely as a statevector trace."""


@dataclass(frozen=True)
class DebugSnapshot:
    """State after one circuit boundary; index zero is the initial state."""

    step: int
    operation_id: str | None
    gate: str
    statevector: tuple[tuple[float, float], ...]
    probabilities: dict[str, float]
    execution_time_ms: float | None = None


@dataclass(frozen=True)
class QuantumDebugTrace:
    circuit_id: str
    backend: str
    snapshots: tuple[DebugSnapshot, ...]

    @property
    def num_steps(self) -> int:
        return max(0, len(self.snapshots) - 1)

    def snapshot(self, step: int) -> DebugSnapshot:
        if step < 0 or step >= len(self.snapshots):
            raise IndexError(f"debug step {step} outside 0..{len(self.snapshots) - 1}")
        return self.snapshots[step]


def build_debug_trace(
    circuit: Circuit,
    backend: Any,
    *,
    seed: int | None = 7,
) -> QuantumDebugTrace:
    """Replay each unitary prefix and capture its statevector.

    The backend is called once for the initial state and once after every gate.
    Measurement, reset, barrier and delay are rejected because a single
    pure-state snapshot is not a faithful representation of those operations.
    """
    validate_circuit(circuit)
    # Python complex-pair objects and per-basis probability dictionaries use
    # substantially more memory than a packed complex array. Reject before
    # invoking a backend; a prefix replay also performs quadratic gate work.
    operations = len(circuit.operations)
    if (circuit.num_qubits > 20 or operations > 256 or
            ((operations + 1) << circuit.num_qubits) * 320 > 192 * 1024 * 1024):
        raise QuantumDebugError(
            "debug trace exceeds the snapshot/work budget; reduce qubits or gates"
        )
    for operation in circuit.operations:
        if operation.gate.upper() in NON_UNITARY:
            raise QuantumDebugError(
                f"{operation.gate.upper()} at operation {operation.id!r} "
                "is not supported by the statevector debugger"
            )

    snapshots: list[DebugSnapshot] = []
    prefixes: list[Operation] = []
    boundaries = [(None, "INITIAL")]
    boundaries.extend((op.id, op.gate.upper()) for op in circuit.operations)

    for step, (operation_id, gate) in enumerate(boundaries):
        if step:
            prefixes.append(circuit.operations[step - 1])
        prefix = Circuit(
            circuit_id=f"{circuit.circuit_id}:debug:{step}",
            num_qubits=circuit.num_qubits,
            operations=tuple(prefixes),
            num_clbits=circuit.num_clbits,
            schema_version=circuit.schema_version,
            metadata=dict(circuit.metadata),
        )
        result = backend.run(prefix, shots=1, seed=seed)
        if result.statevector is None:
            raise QuantumDebugError(
                f"backend {result.backend!r} did not return a statevector at step {step}"
            )
        vector = tuple((float(pair[0]), float(pair[1])) for pair in result.statevector)
        snapshots.append(DebugSnapshot(
            step=step,
            operation_id=operation_id,
            gate=gate,
            statevector=vector,
            probabilities=dict(result.probabilities),
            execution_time_ms=result.execution_time_ms,
        ))

    return QuantumDebugTrace(
        circuit_id=circuit.circuit_id,
        backend=getattr(backend, "name", "unknown"),
        snapshots=tuple(snapshots),
    )


@dataclass(frozen=True)
class AmplitudeRow:
    basis_state: str
    real: float
    imag: float
    magnitude: float
    phase_radians: float | None
    probability: float


@dataclass(frozen=True)
class StatevectorComparison:
    fidelity: float
    global_phase_radians: float | None
    reference_norm: float
    candidate_norm: float
    dimension: int


def _complex_amplitude(value: Any) -> complex:
    """Accept complex amplitudes or backend [real, imag] pairs."""
    from math import isfinite
    try:
        if isinstance(value, (tuple, list)):
            if len(value) != 2:
                raise ValueError("expected a [real, imaginary] pair")
            result = complex(float(value[0]), float(value[1]))
        else:
            result = complex(value)
    except (TypeError, ValueError, OverflowError) as exc:
        raise QuantumDebugError("invalid statevector amplitude") from exc
    if not (isfinite(result.real) and isfinite(result.imag)):
        raise QuantumDebugError("statevector contains a non-finite amplitude")
    return result


def _normalized_vector(statevector):
    from math import fsum, isfinite, sqrt
    values = tuple(_complex_amplitude(value) for value in statevector)
    n = len(values)
    if n < 2 or n & (n - 1) or n > 1 << 20:
        raise QuantumDebugError("statevector dimension must be 2^n for 1..20 qubits")
    # Scale first so normalizing very small or very large finite amplitudes
    # cannot overflow or divide by a squared norm that underflowed to zero.
    scale = max(max(abs(v.real), abs(v.imag)) for v in values)
    if scale == 0:
        raise QuantumDebugError("statevector has zero or invalid norm")
    unit_scale = sqrt(fsum((v.real/scale)**2 + (v.imag/scale)**2 for v in values))
    norm = scale * unit_scale
    if not isfinite(norm) or norm <= 0:
        raise QuantumDebugError("statevector has zero or invalid norm")
    normalized = tuple(complex((v.real/scale)/unit_scale, (v.imag/scale)/unit_scale)
                       for v in values)
    return values, normalized, norm


def inspect_amplitudes(statevector, *, threshold: float = 0.0,
                       limit: int | None = None) -> tuple[tuple[AmplitudeRow, ...], float]:
    """Return rows and true input norm, with optional top-probability row budget.

    Probability is normalized; magnitude is the original amplitude magnitude.
    A zero amplitude has undefined phase. With a limit, rows are ranked by
    decreasing probability and stable basis-index order on ties.
    """
    from heapq import nlargest
    from math import atan2, isfinite
    if not isfinite(threshold) or not 0 <= threshold <= 1:
        raise ValueError("threshold must be a finite probability in [0, 1]")
    if limit is not None and (type(limit) is not int or limit < 1):
        raise ValueError("limit must be a positive integer")
    values, normalized, norm = _normalized_vector(statevector)
    width = (len(values) - 1).bit_length()
    entries = ((i, abs(v)**2) for i, v in enumerate(normalized))
    entries = ((i, p) for i, p in entries if p >= threshold)
    selected = entries if limit is None else nlargest(limit, entries, key=lambda item: (item[1], -item[0]))
    return tuple(AmplitudeRow(
        basis_state=format(i, f"0{width}b"), real=values[i].real, imag=values[i].imag,
        magnitude=abs(values[i]), phase_radians=atan2(values[i].imag, values[i].real) if values[i] else None,
        probability=p,
    ) for i, p in selected), norm


def amplitude_rows(statevector, *, threshold: float = 0.0,
                   limit: int | None = None) -> tuple[AmplitudeRow, ...]:
    """Return basis-indexed amplitude details; q0 is least significant."""
    return inspect_amplitudes(statevector, threshold=threshold, limit=limit)[0]


def compare_statevectors(reference, candidate) -> StatevectorComparison:
    """Squared normalized overlap, independent of common global phase.

    The phase of <reference|candidate> is meaningful as a relative global
    phase only for phase-equivalent states; it is undefined for zero overlap.
    """
    from math import atan2, fsum
    reference, candidate = tuple(reference), tuple(candidate)
    if len(reference) != len(candidate):
        raise QuantumDebugError(f"statevector dimensions differ: {len(reference)} != {len(candidate)}")
    _, ref, ref_norm = _normalized_vector(reference)
    _, cand, cand_norm = _normalized_vector(candidate)
    overlaps = tuple(a.conjugate() * b for a, b in zip(ref, cand))
    overlap = complex(fsum(v.real for v in overlaps), fsum(v.imag for v in overlaps))
    fidelity = min(1.0, max(0.0, abs(overlap) ** 2))
    return StatevectorComparison(
        fidelity=fidelity,
        global_phase_radians=atan2(overlap.imag, overlap.real) if abs(overlap) > 1e-15 else None,
        reference_norm=ref_norm, candidate_norm=cand_norm, dimension=len(ref),
    )
