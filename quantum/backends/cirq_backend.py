"""Cirq adapter with explicit classical-bit mapping and canonical bit ordering."""
from __future__ import annotations
import time
import uuid
import numpy as np

from .base import (Backend, BackendUnavailable, SimulationResult,
                   encode_density_matrix, noise_channels, validate_local_workload)
from quantum.core.circuit_ir import Circuit, NOISE_CHANNELS


class CirqBackend(Backend):
    name = "cirq"

    def __init__(self):
        try:
            import cirq
        except ImportError as exc:
            raise BackendUnavailable("Install optional simulator dependencies: pip install 'wengold[quantum]'") from exc
        self.cirq = cirq
        self.cache_identity = ("cirq-statevector-v3", cirq.__version__, "complex128")

    def capabilities(self):
        return {
            "statevector": True, "sampling": True, "noise": True, "hardware": False,
            "supported_gates": [
                "I", "H", "X", "Y", "Z", "S", "SDG", "T", "TDG", "RX", "RY", "RZ",
                "CNOT", "CX", "CZ", "SWAP", "CCX", "TOFFOLI", "CSWAP", "MEASURE", "RESET", "BARRIER", *sorted(NOISE_CHANNELS),
            ],
        }

    def run(self, circuit: Circuit, *, shots: int = 1024, seed: int | None = None):
        validate_local_workload(circuit, shots)
        if shots < 1:
            raise ValueError("shots must be positive")
        channels = noise_channels(circuit, shots)
        measured = any(op.gate.upper() == "MEASURE" for op in circuit.operations)
        exact_reset = not measured and any(op.gate.upper() == "RESET" for op in circuit.operations)
        exact_ensemble = not measured and (exact_reset or bool(channels))
        if exact_reset and circuit.num_qubits > 10:
            raise BackendUnavailable("Exact unmeasured RESET is limited to 10 qubits")
        c = self.cirq
        qubits = [c.LineQubit(i) for i in range(circuit.num_qubits)]
        operations = []
        measurement_keys: dict[str, tuple[int, ...]] = {}

        for op in circuit.operations:
            gate = op.gate.upper()
            targets = [qubits[i] for i in op.targets]
            controls = [qubits[i] for i in op.controls]
            params = op.params
            if gate == "MEASURE":
                key = f"m_{op.id}"
                operations.append(c.measure(*targets, key=key))
                measurement_keys[key] = tuple(op.classical_bits)
            elif gate in {"CNOT", "CX"}:
                operations.append(c.CNOT(controls[0], targets[0]))
            elif gate in {"CCX", "TOFFOLI"}:
                operations.append(c.TOFFOLI(controls[0], controls[1], targets[0]))
            elif gate == "CSWAP":
                operations.append(c.CSWAP(controls[0], targets[0], targets[1]))
            elif gate == "CZ":
                operations.append(c.CZ(*targets))
            elif gate == "SWAP":
                operations.append(c.SWAP(*targets))
            elif gate in {"I", "H", "X", "Y", "Z", "S", "SDG", "T", "TDG", "RX", "RY", "RZ"}:
                fixed = {"I": c.I, "H": c.H, "X": c.X, "Y": c.Y, "Z": c.Z, "S": c.S, "SDG": c.S**-1, "T": c.T, "TDG": c.T**-1}
                gate_obj = fixed[gate] if gate in fixed else {
                    "RX": c.rx, "RY": c.ry, "RZ": c.rz
                }[gate](float(params[0]))
                operations.append(gate_obj.on(targets[0]))
            elif gate in NOISE_CHANNELS:
                factory = {
                    "BIT_FLIP": c.bit_flip, "PHASE_FLIP": c.phase_flip,
                    "DEPOLARIZING": c.depolarize,
                    "AMPLITUDE_DAMPING": c.amplitude_damp,
                    "PHASE_DAMPING": c.phase_damp,
                }[gate]
                operations.append(factory(float(params[0])).on(targets[0]))
            elif gate == "RESET":
                operations.extend(c.reset(qubit) for qubit in targets)
            elif gate == "BARRIER":
                # Cirq moments preserve operation order; barriers have no state effect.
                continue
            else:
                raise BackendUnavailable(f"Cirq adapter does not support {gate}")

        circuit_obj = c.Circuit(operations)
        start = time.perf_counter()
        # Cirq treats the first qubit in qubit_order as the most significant.
        # Use this order for the state itself, not just for probability labels.
        canonical_order = list(reversed(qubits))
        if exact_ensemble:
            # Channels on entangled qubits require a full density ensemble.
            density = c.DensityMatrixSimulator(dtype=np.complex128, seed=seed).simulate(
                circuit_obj, qubit_order=canonical_order,
            ).final_density_matrix
            probabilities = {
                format(index, f"0{circuit.num_qubits}b"): float(probability)
                for index, probability in enumerate(np.diag(density).real)
            }
            return SimulationResult(
                uuid.uuid4().hex, self.name, "COMPLETED", None,
                probabilities=probabilities,
                execution_time_ms=(time.perf_counter() - start) * 1000,
                metadata={"method": "cirq_noise_ensemble" if channels else "cirq_reset_ensemble",
                          "bit_order": "q[n-1]..q[0]", "noise_channels": channels},
                density_matrix=encode_density_matrix(density),
            )

        simulator_type = c.DensityMatrixSimulator if channels else c.Simulator
        simulator = simulator_type(dtype=np.complex128, seed=seed)
        if measurement_keys:
            result = simulator.run(circuit_obj, repetitions=shots)
            counts: dict[str, int] = {}
            for row_index in range(shots):
                classical = [0] * circuit.num_clbits
                for key, bit_indices in measurement_keys.items():
                    row = result.measurements[key][row_index]
                    for column, classical_bit in enumerate(bit_indices):
                        classical[classical_bit] = int(row[column])
                bitstring = "".join(str(classical[index]) for index in reversed(range(circuit.num_clbits)))
                counts[bitstring] = counts.get(bitstring, 0) + 1
            total = sum(counts.values()) or 1
            elapsed = (time.perf_counter() - start) * 1000
            return SimulationResult(
                uuid.uuid4().hex, self.name, "COMPLETED", shots,
                probabilities={key: value / total for key, value in counts.items()},
                counts=counts, execution_time_ms=elapsed,
                metadata={"method": "cirq_noise_sampling" if channels else "cirq_sampling",
                          "bit_order": "c[n-1]..c[0]", "noise_channels": channels},
            )

        state = simulator.simulate(circuit_obj, qubit_order=canonical_order).final_state_vector
        encoded = [[float(a.real), float(a.imag)] for a in state]
        probabilities = {
            format(index, f"0{circuit.num_qubits}b"): float(abs(amplitude) ** 2)
            for index, amplitude in enumerate(state)
        }
        probability_sum = sum(probabilities.values())
        if probability_sum <= 0.0:
            raise RuntimeError("Cirq returned a zero-norm statevector")
        probabilities = {key: value / probability_sum for key, value in probabilities.items()}
        elapsed = (time.perf_counter() - start) * 1000
        return SimulationResult(
            uuid.uuid4().hex, self.name, "COMPLETED", None,
            statevector=encoded, probabilities=probabilities,
            execution_time_ms=elapsed,
            metadata={"method": "cirq_statevector", "bit_order": "q[n-1]..q[0]"},
        )
