"""Stable simulator adapter contract."""
from __future__ import annotations
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any
from quantum.core.circuit_ir import Circuit, validate_circuit

class BackendUnavailable(RuntimeError):
    pass

def validate_local_workload(circuit: Circuit, shots: int) -> None:
    """Check worst-case desktop work before constructing an SDK circuit."""
    if type(shots) is not int or not 1 <= shots <= 1_000_000:
        raise ValueError("shots must be an integer between 1 and 1,000,000")
    if circuit.num_qubits > 20 or circuit.num_clbits > 256:
        raise BackendUnavailable("local simulation is limited to 20 qubits and 256 classical bits")
    if len(circuit.operations) > 10_000:
        raise BackendUnavailable("local simulation is limited to 10,000 operations")
    validate_circuit(circuit)
    measured_bits = sum(len(op.targets) for op in circuit.operations if op.gate.upper() == "MEASURE")
    if measured_bits and shots * (measured_bits + circuit.num_clbits) > 20_000_000:
        raise BackendUnavailable("measurement workload exceeds the local shot/bit budget")


def encode_density_matrix(density):
    """Export bounded complex entries as [real, imaginary] in canonical basis."""
    if len(density) > 256:
        return None
    return [[[float(value.real), float(value.imag)] for value in row]
            for row in density]


@dataclass
class SimulationResult:
    job_id: str
    backend: str
    status: str
    shots: int | None = None
    statevector: list[list[float]] | None = None  # [real, imag] pairs; absent when unavailable
    probabilities: dict[str, float] = field(default_factory=dict)
    counts: dict[str, int] = field(default_factory=dict)
    execution_time_ms: float | None = None
    metadata: dict[str, Any] = field(default_factory=dict)
    density_matrix: list[list[list[float]]] | None = None  # [row][column][real, imag]

class Backend(ABC):
    name = "abstract"
    @abstractmethod
    def capabilities(self) -> dict[str, Any]: ...
    @abstractmethod
    def run(self, circuit: Circuit, *, shots: int = 1024, seed: int | None = None) -> SimulationResult: ...
