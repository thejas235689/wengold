"""Bounded deterministic circuit optimization with actual full-unitary evidence."""
from __future__ import annotations

from dataclasses import dataclass, replace
from math import isfinite
from quantum.core.circuit_ir import Circuit, Operation, NON_UNITARY, validate_circuit
from quantum.verification.differential import compare_statevector_result
from quantum.verification.math_checks import unitary_residual, unitaries_equivalent

_MAX_QUBITS = 4
_MAX_OPS = 128
_ATOL = 1e-7
_ALIASES = {"CX": "CNOT", "TOFFOLI": "CCX"}
_SELF_INVERSE = {"H", "X", "Y", "Z", "CNOT", "CZ", "SWAP", "CCX", "CSWAP"}
_INVERSES = {("S", "SDG"), ("SDG", "S"), ("T", "TDG"), ("TDG", "T")}


@dataclass(frozen=True)
class ResourceEstimate:
    """Logical IR metrics and raw complex128 array payloads, not provider peak memory."""
    num_qubits: int
    operation_count: int
    unitary_gate_count: int
    multi_qubit_gate_count: int
    logical_layers_including_barriers: int
    statevector_payload_bytes: int
    unitary_matrix_payload_bytes: int


@dataclass(frozen=True)
class UnitComparison:
    matches: bool
    backend: str
    basis_inputs: int
    tolerance: float
    original_unitarity_error: float
    candidate_unitarity_error: float
    max_aligned_entry_error: float | None


@dataclass(frozen=True)
class OptimizationResult:
    circuit: Circuit
    removed_operation_ids: tuple[str, ...]
    evidence: UnitComparison
    before: ResourceEstimate
    after: ResourceEstimate


def _validate_unitary(circuit: Circuit) -> None:
    if not 1 <= circuit.num_qubits <= _MAX_QUBITS or len(circuit.operations) > _MAX_OPS:
        raise ValueError("optimization unitary-check budget: 1..4 qubits and at most 128 gates per circuit")
    validate_circuit(circuit)
    if any(op.gate.upper() in NON_UNITARY - {"BARRIER"} for op in circuit.operations):
        raise ValueError("optimization supports only unitary gates and barriers; measurement, reset, noise and delay are refused")
    for op in circuit.operations:
        for param in op.params:
            try:
                finite = isfinite(param)
            except (TypeError, OverflowError):
                finite = False
            if not finite:
                raise ValueError("unitary-check gate parameters must be finite")


def estimate_unitary_resources(circuit: Circuit) -> ResourceEstimate:
    """Bounded ideal-IR logical layers and array bytes, not physical resources."""
    _validate_unitary(circuit)
    layers = [0] * circuit.num_qubits
    gates = multi = 0
    for op in circuit.operations:
        qubits = op.targets + op.controls
        layer = max(layers[q] for q in qubits) + 1
        for q in qubits:
            layers[q] = layer
        if op.gate.upper() != "BARRIER":
            gates += 1
            multi += len(qubits) > 1
    n = 1 << circuit.num_qubits
    return ResourceEstimate(circuit.num_qubits, len(circuit.operations), gates, multi,
                            max(layers), n*16, n*n*16)


def _check_backend(circuit: Circuit, backend) -> None:
    capabilities = backend.capabilities()
    if capabilities.get("statevector") is not True:
        raise ValueError("optimization requires a statevector-capable backend")
    allowed = set(capabilities.get("supported_gates", ()))
    required = {op.gate.upper() for op in circuit.operations} | {"X"}
    if not required <= allowed:
        raise ValueError("optimization backend does not support: " + ", ".join(sorted(required-allowed)))


def _full_matrix(circuit: Circuit, backend) -> list[list[complex]]:
    n = 1 << circuit.num_qubits
    ids = {op.id for op in circuit.operations}
    prefix = "__wengold_unitary_basis_"
    while any(f"{prefix}{q}" in ids for q in range(circuit.num_qubits)):
        prefix = "_" + prefix
    columns = []
    for basis in range(n):
        # Each actual adapter gets an explicit X preparation for that basis.
        prep = tuple(Operation(f"{prefix}{q}", "X", (q,))
                     for q in range(circuit.num_qubits) if basis & (1 << q))
        trial = replace(circuit, circuit_id=f"{circuit.circuit_id}:basis:{basis}",
                        operations=prep + circuit.operations)
        result = backend.run(trial, shots=1, seed=0)
        if (result.backend != backend.name or result.statevector is None or
                result.density_matrix is not None or result.shots is not None):
            raise ValueError("actual pure statevector backend result is required")
        try:
            vector = [complex(real, imag) for real, imag in result.statevector]
        except (TypeError, ValueError) as exc:
            raise ValueError("backend statevector has malformed complex pairs") from exc
        # Validate normalization, canonical basis labels, probabilities and status.
        if len(vector) != n or not compare_statevector_result(result, vector, atol=_ATOL).matches:
            raise ValueError("backend statevector/probability evidence is inconsistent")
        columns.append(vector)
    return [list(row) for row in zip(*columns)]


def _aligned_error(a, b):
    n = len(a)
    i, j = max(((i, j) for i in range(n) for j in range(n)), key=lambda rc: abs(a[rc[0]][rc[1]]))
    if a[i][j] == 0 or b[i][j] == 0:
        return None
    ratio = b[i][j] / a[i][j]
    phase = ratio / abs(ratio)
    return max(abs(y-phase*x) for ar, br in zip(a, b) for x, y in zip(ar, br))


def compare_circuit_unitaries(original: Circuit, candidate: Circuit, backend) -> UnitComparison:
    """Compare actual full ideal matrices up to one common global phase.

    Independently matching each basis output's phase would miss a relative
    phase bug. No calibrated noise, timing, hardware or symbolic proof claim.
    """
    _validate_unitary(original)
    _validate_unitary(candidate)
    if (original.num_qubits, original.num_clbits) != (candidate.num_qubits, candidate.num_clbits):
        raise ValueError("unitary comparison requires identical circuit dimensions")
    _check_backend(original, backend)
    _check_backend(candidate, backend)
    a, b = _full_matrix(original, backend), _full_matrix(candidate, backend)
    matches = unitaries_equivalent(a, b, atol=_ATOL)
    return UnitComparison(matches, backend.name,
                          1 << original.num_qubits, _ATOL,
                          unitary_residual(a), unitary_residual(b),
                          _aligned_error(a, b))


def _inverse(first: Operation, second: Operation) -> bool:
    if (first.metadata or second.metadata or first.params or second.params
            or first.targets != second.targets or first.controls != second.controls):
        return False
    a, b = (_ALIASES.get(op.gate.upper(), op.gate.upper()) for op in (first, second))
    return (a == b and a in _SELF_INVERSE) or (a, b) in _INVERSES


def optimize_unitary(circuit: Circuit, backend) -> OptimizationResult:
    """Remove unannotated identities / adjacent inverse pairs, then verify.

    Preserve barriers, annotated operations and retained gate IDs/order.
    Fail rather than return an unverified candidate. Source is not modified.
    """
    _validate_unitary(circuit)
    stack: list[Operation] = []
    removed: set[str] = set()
    for op in circuit.operations:
        if op.gate.upper() == "I" and not op.metadata:
            removed.add(op.id)
        elif stack and _inverse(stack[-1], op):
            removed.update((stack.pop().id, op.id))
        else:
            stack.append(op)
    candidate = replace(circuit, operations=tuple(stack))
    evidence = compare_circuit_unitaries(circuit, candidate, backend)
    if not evidence.matches:
        raise ValueError("optimization blocked: candidate failed full-unitary comparison")
    return OptimizationResult(candidate,
                              tuple(op.id for op in circuit.operations if op.id in removed),
                              evidence, estimate_unitary_resources(circuit),
                              estimate_unitary_resources(candidate))
