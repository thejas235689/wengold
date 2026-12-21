import pytest

from quantum.core.circuit_ir import Circuit, Operation
from quantum.backends.base import BackendUnavailable


def bell_circuit(measure=False):
    operations = [
        Operation("h0", "H", (0,)),
        Operation("cx01", "CNOT", (1,), (0,)),
    ]
    if measure:
        operations.append(Operation("measure", "MEASURE", (0, 1), classical_bits=(0, 1)))
    return Circuit("bell", 2, tuple(operations), num_clbits=2 if measure else 0)


def assert_bell_distribution(probabilities):
    assert probabilities.get("00", 0.0) == pytest.approx(0.5, abs=0.08)
    assert probabilities.get("11", 0.0) == pytest.approx(0.5, abs=0.08)
    assert sum(probabilities.values()) == pytest.approx(1.0, abs=1e-8)


def test_qiskit_bell_statevector_and_measurement():
    pytest.importorskip("qiskit")
    pytest.importorskip("qiskit_aer")
    from quantum.backends.qiskit_backend import QiskitBackend
    backend = QiskitBackend()
    state = backend.run(bell_circuit(), shots=256, seed=7)
    assert state.status == "COMPLETED"
    assert state.statevector is not None
    assert_bell_distribution(state.probabilities)
    measured = backend.run(bell_circuit(measure=True), shots=1024, seed=7)
    assert set(measured.counts).issubset({"00", "11"})
    assert sum(measured.counts.values()) == 1024


def test_cirq_bell_statevector_and_measurement():
    pytest.importorskip("cirq")
    from quantum.backends.cirq_backend import CirqBackend
    backend = CirqBackend()
    state = backend.run(bell_circuit(), shots=256, seed=7)
    assert state.status == "COMPLETED"
    assert state.statevector is not None
    assert_bell_distribution(state.probabilities)
    measured = backend.run(bell_circuit(measure=True), shots=1024, seed=7)
    assert set(measured.counts).issubset({"00", "11"})
    assert sum(measured.counts.values()) == 1024

def test_statevector_qubit_zero_uses_rightmost_bit_in_both_backends():
    circuit = Circuit("qubit-zero", 2, (Operation("x0", "X", (0,)),))
    pytest.importorskip("qiskit")
    pytest.importorskip("qiskit_aer")
    from quantum.backends.qiskit_backend import QiskitBackend
    qiskit_result = QiskitBackend().run(circuit, seed=3)
    assert qiskit_result.probabilities["01"] == pytest.approx(1.0, abs=1e-8)
    assert qiskit_result.metadata["bit_order"] == "q[n-1]..q[0]"
    assert [complex(*amplitude) for amplitude in qiskit_result.statevector] == pytest.approx([0, 1, 0, 0])

    pytest.importorskip("cirq")
    from quantum.backends.cirq_backend import CirqBackend
    cirq_result = CirqBackend().run(circuit, seed=3)
    assert cirq_result.probabilities["01"] == pytest.approx(1.0, abs=1e-8)
    assert [complex(*amplitude) for amplitude in cirq_result.statevector] == pytest.approx([0, 1, 0, 0])

def test_asymmetric_complex_vector_agrees_across_backends():
    pytest.importorskip("qiskit")
    pytest.importorskip("qiskit_aer")
    pytest.importorskip("cirq")
    from quantum.backends import create_backend
    from quantum.verification.math_checks import pure_state_fidelity
    circuit = Circuit("asymmetric-phase", 3, (
        Operation("x2", "X", (2,)), Operation("h0", "H", (0,)), Operation("s0", "S", (0,)),
    ))
    vectors = [
        [complex(*amplitude) for amplitude in create_backend(name).run(circuit, seed=5).statevector]
        for name in ("qiskit", "cirq")
    ]
    assert pure_state_fidelity(*vectors) == pytest.approx(1.0, abs=1e-10)

@pytest.mark.parametrize("name", ["qiskit", "cirq"])
def test_entangled_reset_reports_exact_ensemble_not_one_trajectory(name):
    pytest.importorskip(name)
    if name == "qiskit":
        pytest.importorskip("qiskit_aer")
    from quantum.backends import create_backend
    bell = bell_circuit()
    circuit = Circuit("entangled-reset", 2, bell.operations + (Operation("r0", "RESET", (0,)),))
    backend = create_backend(name)
    for seed in (1, 2):
        result = backend.run(circuit, seed=seed)
        assert result.statevector is None and result.shots is None
        assert result.probabilities == pytest.approx({"00": 0.5, "01": 0, "10": 0.5, "11": 0})
        import numpy as np
        entries = np.asarray(result.density_matrix)
        assert entries.shape == (4, 4, 2)
        assert entries[:, :, 0] == pytest.approx(np.diag([0.5, 0, 0.5, 0]))
        assert entries[:, :, 1] == pytest.approx(np.zeros((4, 4)))

@pytest.mark.parametrize("name", ["qiskit", "cirq"])
def test_unmeasured_reset_rejects_oversized_density_matrix(name):
    pytest.importorskip(name)
    if name == "qiskit":
        pytest.importorskip("qiskit_aer")
    from quantum.backends import create_backend
    circuit = Circuit("oversized-reset", 11, (Operation("r0", "RESET", (0,)),))
    with pytest.raises(BackendUnavailable, match="limited to 10 qubits"):
        create_backend(name).run(circuit)

def test_quest_is_never_reported_available_before_native_bridge_exists(monkeypatch):
    from quantum.backends import registry
    monkeypatch.setattr(registry, "_installed", lambda module: False)
    status = registry.available_backends()["quest"]
    assert status["installed"] is False
    assert status["status"] == "not_built"


def test_reset_gate_is_supported_by_both_simulators():
    circuit = Circuit("reset", 1, (
        Operation("x0", "X", (0,)),
        Operation("reset0", "RESET", (0,)),
    ))
    pytest.importorskip("qiskit")
    pytest.importorskip("qiskit_aer")
    from quantum.backends.qiskit_backend import QiskitBackend
    qiskit_result = QiskitBackend().run(circuit, seed=5)
    assert qiskit_result.probabilities["0"] == pytest.approx(1.0, abs=1e-8)

    pytest.importorskip("cirq")
    from quantum.backends.cirq_backend import CirqBackend
    cirq_result = CirqBackend().run(circuit, seed=5)
    assert cirq_result.probabilities["0"] == pytest.approx(1.0, abs=1e-8)


def test_bounds_reject_work_before_backend_allocation():
    from quantum.backends.base import BackendUnavailable, validate_local_workload
    from quantum.core.circuit_ir import Circuit, Operation

    with pytest.raises(BackendUnavailable, match="20 qubits"):
        validate_local_workload(Circuit("too-wide", 21), 1)
    measured = Circuit("shots", 1, (Operation("m", "MEASURE", (0,), classical_bits=(0,)),),
                       num_clbits=256)
    with pytest.raises(BackendUnavailable, match="shot/bit budget"):
        validate_local_workload(measured, 1_000_000)
    with pytest.raises(ValueError, match="shots"):
        validate_local_workload(Circuit("zero-shots", 1), 0)
