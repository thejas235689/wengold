"""Qiskit Aer adapter with canonical classical-bit ordering and statevector output."""
from __future__ import annotations
from importlib.metadata import version
import time
import uuid
import numpy as np

from .base import (Backend, BackendUnavailable, SimulationResult,
                   encode_density_matrix, noise_channels, validate_local_workload)
from quantum.core.circuit_ir import Circuit, NOISE_CHANNELS, NON_UNITARY


class QiskitBackend(Backend):
    name = "qiskit"

    def __init__(self):
        try:
            from qiskit import QuantumCircuit, transpile
            from qiskit_aer import AerSimulator
        except ImportError as exc:
            raise BackendUnavailable(
                "Install optional simulator dependencies: pip install 'wengold[quantum]'"
            ) from exc
        self._qc_type = QuantumCircuit
        self._sim_type = AerSimulator
        self._transpile = transpile
        self.cache_identity = ("aer-statevector-v2", version("qiskit"), version("qiskit-aer"), "cpu", "opt0")

    def capabilities(self):
        return {
            "statevector": True, "sampling": True, "noise": True, "hardware": False,
            "incremental_statevector": True, "provider_shot_trajectory": True,
            "supported_gates": [
                "I", "H", "X", "Y", "Z", "S", "SDG", "T", "TDG", "SX",
                "RX", "RY", "RZ", "CNOT", "CX", "CZ", "SWAP", "CCX", "TOFFOLI", "CSWAP",
                "MEASURE", "RESET", "BARRIER", *sorted(NOISE_CHANNELS),
            ],
        }

    def _append_operation(self, qc, op):
        gate = op.gate.upper()
        targets = list(op.targets)
        controls = list(op.controls)
        params = op.params
        if gate in {"CNOT", "CX"}:
            qc.cx(controls[0], targets[0])
        elif gate in {"CCX", "TOFFOLI"}:
            qc.ccx(controls[0], controls[1], targets[0])
        elif gate == "CSWAP":
            qc.cswap(controls[0], targets[0], targets[1])
        elif gate == "MEASURE":
            for qubit, cbit in zip(targets, op.classical_bits):
                qc.measure(qubit, cbit)
        elif gate == "BARRIER":
            qc.barrier(*targets)
        elif gate == "RESET":
            for qubit in targets:
                qc.reset(qubit)
        elif gate in NOISE_CHANNELS:
            # Pauli error explicitly matches Cirq's total-nonidentity
            # probability, not Aer's differently parameterized depolarizing_error.
            from qiskit_aer.noise import pauli_error, amplitude_damping_error, phase_damping_error
            p = float(params[0])
            if gate == "BIT_FLIP":
                error = pauli_error([("I", 1-p), ("X", p)])
            elif gate == "PHASE_FLIP":
                error = pauli_error([("I", 1-p), ("Z", p)])
            elif gate == "DEPOLARIZING":
                error = pauli_error([("I", 1-p), ("X", p/3), ("Y", p/3), ("Z", p/3)])
            elif gate == "AMPLITUDE_DAMPING":
                error = amplitude_damping_error(p)
            else:
                error = phase_damping_error(p)
            qc.append(error.to_instruction(), targets)
        elif gate in {"I", "H", "X", "Y", "Z", "S", "SDG", "T", "TDG", "SX",
                      "RX", "RY", "RZ", "CZ", "SWAP"}:
            method = {"I": "id", "SDG": "sdg", "TDG": "tdg"}.get(gate, gate.lower())
            fn = getattr(qc, method)
            if gate in {"RX", "RY", "RZ"}:
                fn(float(params[0]), targets[0])
            elif gate in {"CZ", "SWAP"}:
                fn(*targets)
            else:
                fn(targets[0])
        else:
            raise BackendUnavailable(f"Qiskit adapter does not support {gate}")

    def run(self, circuit: Circuit, *, shots: int = 1024, seed: int | None = None):
        validate_local_workload(circuit, shots)
        if shots < 1:
            raise ValueError("shots must be positive")
        channels = noise_channels(circuit, shots)
        start = time.perf_counter()
        measured = any(op.gate.upper() == "MEASURE" for op in circuit.operations)
        exact_reset = not measured and any(op.gate.upper() == "RESET" for op in circuit.operations)
        exact_ensemble = not measured and (exact_reset or bool(channels))
        if exact_reset and circuit.num_qubits > 10:
            raise BackendUnavailable("Exact unmeasured RESET is limited to 10 qubits")
        nclbits = circuit.num_clbits if measured else 0
        qc = self._qc_type(circuit.num_qubits, nclbits)

        for op in circuit.operations:
            self._append_operation(qc, op)

        if exact_ensemble:
            # Density-matrix execution applies channels exactly;
            # sampling a statevector would return one arbitrary branch.
            simulator = self._sim_type(method="density_matrix", seed_simulator=seed)
            qc.save_density_matrix()
            compiled = self._transpile(qc, simulator, optimization_level=0)
            result = simulator.run(compiled, shots=1).result()
            density = np.asarray(result.data(compiled)["density_matrix"], dtype=np.complex128)
            probabilities = {
                format(index, f"0{circuit.num_qubits}b"): float(probability)
                for index, probability in enumerate(np.diag(density).real)
            }
            return SimulationResult(
                uuid.uuid4().hex, self.name, "COMPLETED", None,
                probabilities=probabilities,
                execution_time_ms=(time.perf_counter() - start) * 1000,
                metadata={"method": "aer_noise_ensemble" if channels else "aer_reset_ensemble",
                          "bit_order": "q[n-1]..q[0]", "noise_channels": channels},
                density_matrix=encode_density_matrix(density),
            )

        # Aer returns bare arrays in its physical wire order. Higher-level
        # transpilation can elide SWAPs into a final layout not applied to the
        # saved array. Use the fully-connected simulator without that pass.
        simulator = self._sim_type(method="density_matrix", seed_simulator=seed) if channels else self._sim_type(seed_simulator=seed)
        if not measured:
            qc.save_statevector()
            compiled = self._transpile(qc, simulator, optimization_level=0)
            result = simulator.run(compiled, shots=1).result()
            state = np.asarray(result.get_statevector(compiled), dtype=np.complex128)
            encoded = [[float(a.real), float(a.imag)] for a in state]
            probabilities = {
                format(index, f"0{circuit.num_qubits}b"): float(abs(amplitude) ** 2)
                for index, amplitude in enumerate(state)
            }
            elapsed = (time.perf_counter() - start) * 1000
            return SimulationResult(
                uuid.uuid4().hex, self.name, "COMPLETED", None,
                statevector=encoded, probabilities=probabilities,
                execution_time_ms=elapsed,
                metadata={"method": "aer_statevector", "bit_order": "q[n-1]..q[0]"},
            )

        compiled = self._transpile(qc, simulator, optimization_level=0)
        counts = simulator.run(compiled, shots=shots).result().get_counts()
        normalized = {}
        for raw_key, value in counts.items():
            bits = str(raw_key).replace(" ", "")
            canonical = bits.zfill(circuit.num_clbits)[-circuit.num_clbits:]
            normalized[canonical] = normalized.get(canonical, 0) + int(value)
        total = sum(normalized.values()) or 1
        elapsed = (time.perf_counter() - start) * 1000
        return SimulationResult(
            uuid.uuid4().hex, self.name, "COMPLETED", shots,
            probabilities={key: value / total for key, value in normalized.items()},
            counts=normalized, execution_time_ms=elapsed,
            metadata={"method": "aer_noise_sampling" if channels else "aer_sampling",
                      "bit_order": "c[n-1]..c[0]", "noise_channels": channels},
        )


    @staticmethod
    def _trace_preflight(circuit, *, measured):
        validate_local_workload(circuit, 1)
        if (len(circuit.operations) > 256 or
                ((len(circuit.operations) + 1) << circuit.num_qubits) * 320 > 192 * 1024 * 1024):
            raise BackendUnavailable("provider trace exceeds the snapshot/work budget")
        gates = {op.gate.upper() for op in circuit.operations}
        if measured:
            if "MEASURE" not in gates or not circuit.num_clbits:
                raise BackendUnavailable("provider trajectory requires measurement and classical bits")
            if gates & (NOISE_CHANNELS | {"DELAY"}):
                raise BackendUnavailable("provider trajectory does not support noise or DELAY")
        elif gates & NON_UNITARY:
            raise BackendUnavailable("incremental statevector trace requires a unitary-only circuit")

    def _saved_statevectors(self, circuit, seed, *, measured):
        self._trace_preflight(circuit, measured=measured)
        start = time.perf_counter()
        qc = self._qc_type(circuit.num_qubits, circuit.num_clbits if measured else 0)
        labels = ["wengold_step_0"]
        qc.save_statevector(label=labels[0])
        for index, op in enumerate(circuit.operations, start=1):
            self._append_operation(qc, op)
            labels.append(f"wengold_step_{index}")
            qc.save_statevector(label=labels[-1])
        # Opt level zero preserves canonical physical wires and snapshot order.
        simulator = self._sim_type(method="statevector", device="CPU", seed_simulator=seed)
        compiled = self._transpile(qc, simulator, optimization_level=0)
        result = simulator.run(compiled, shots=1).result()
        if not result.success:
            raise BackendUnavailable(f"Aer trace failed: {result.status}")
        data = result.data(0)
        vectors = []
        for label in labels:
            state = np.asarray(data[label], dtype=np.complex128)
            if state.shape != (1 << circuit.num_qubits,):
                raise BackendUnavailable("Aer returned unexpected saved-state shape")
            vectors.append(state)
        elapsed = (time.perf_counter() - start) * 1000
        return result, labels, vectors, elapsed

    def run_incremental(self, circuit: Circuit, *, seed: int | None = 7):
        """Capture all unitary gate boundaries in a single actual Aer execution."""
        _, labels, vectors, elapsed = self._saved_statevectors(circuit, seed, measured=False)
        job_id = uuid.uuid4().hex
        return [SimulationResult(
            f"{job_id}:{index}", self.name, "COMPLETED", None,
            statevector=[[float(a.real), float(a.imag)] for a in state],
            probabilities={format(i, f"0{circuit.num_qubits}b"): float(abs(a)**2)
                           for i, a in enumerate(state)},
            execution_time_ms=elapsed if index == len(labels)-1 else None,
            metadata={"method": "aer_incremental_statevector", "step": index,
                      "snapshot_label": labels[index], "single_execution": True,
                      "bit_order": "q[n-1]..q[0]"},
        ) for index, state in enumerate(vectors)]

    def run_trajectory(self, circuit: Circuit, *, seed: int | None = None):
        """Run exactly one seeded Aer shot with collapsed quantum snapshots.

        Only final classical bits are available; no inferred per-boundary
        classical history or noisy mixed-state trajectory is claimed.
        """
        result, _, vectors, elapsed = self._saved_statevectors(circuit, seed, measured=True)
        counts = result.get_counts()
        if len(counts) != 1 or sum(counts.values()) != 1:
            raise BackendUnavailable("Aer did not return exactly one sampled shot")
        raw_key = str(next(iter(counts))).replace(" ", "")
        classical = raw_key.zfill(circuit.num_clbits)[-circuit.num_clbits:]
        boundaries = [(None, "INITIAL")] + [(op.id, op.gate.upper()) for op in circuit.operations]
        return {
            "classical_bits": classical,
            "snapshots": [{"step": i, "operation_id": boundary[0], "gate": boundary[1],
                           "statevector": tuple((float(a.real), float(a.imag)) for a in state)}
                          for i, (boundary, state) in enumerate(zip(boundaries, vectors))],
            "execution_time_ms": elapsed,
            "metadata": {"method": "aer_single_shot_trajectory", "seed": seed,
                         "bit_order": "q[n-1]..q[0]", "classical_mode": "final"},
        }
