"""Positive and relative-phase negative controls on real local SDKs."""
import math
import os
import pytest

from quantum.backends import BackendUnavailable, create_backend
from quantum.core.circuit_ir import Circuit, Operation
from quantum.service.optimization import (compare_circuit_unitaries,
    estimate_unitary_resources, optimize_unitary)


@pytest.fixture(params=["qiskit", "cirq", "quest"])
def adapter(request):
    name = request.param
    try:
        return create_backend(name)
    except (BackendUnavailable, ImportError) as exc:
        if name in os.environ.get("WENGOLD_REQUIRED_QUANTUM_BACKENDS", "").split(","):
            pytest.fail(f"required backend {name} unavailable: {exc}")
        pytest.skip(f"optional backend {name} unavailable: {exc}")


def test_actual_optimization_and_evidence(adapter):
    source = Circuit("mixed", 2, (
        Operation("identity", "I", (0,)), Operation("h", "H", (0,)),
        Operation("cx1", "CNOT", (1,), (0,)), Operation("cx2", "CX", (1,), (0,)),
        Operation("s", "S", (1,)), Operation("sdg", "SDG", (1,)),
        Operation("h2", "H", (0,)), Operation("x", "X", (1,)),
        Operation("barrier", "BARRIER", (0, 1)), Operation("x2", "X", (1,)),
        Operation("marked", "I", (0,), metadata={"label": "retain me"}),
        Operation("phase", "RZ", (0,), params=(math.pi / 3,)),
    ))
    result = optimize_unitary(source, adapter)
    assert [op.id for op in result.circuit.operations] == ["x", "barrier", "x2", "marked", "phase"]
    assert result.removed_operation_ids == ("identity", "h", "cx1", "cx2", "s", "sdg", "h2")
    assert result.evidence.matches and result.evidence.basis_inputs == 4
    assert result.evidence.backend == adapter.name
    assert result.evidence.original_unitarity_error < result.evidence.tolerance
    assert result.evidence.candidate_unitarity_error < result.evidence.tolerance
    assert result.evidence.max_aligned_entry_error < result.evidence.tolerance
    assert len(source.operations) == 12
    assert (result.before.operation_count, result.after.operation_count) == (12, 5)
    assert (result.before.unitary_gate_count, result.after.unitary_gate_count) == (11, 4)
    assert (result.before.multi_qubit_gate_count, result.after.multi_qubit_gate_count) == (2, 0)
    assert result.before.logical_layers_including_barriers > result.after.logical_layers_including_barriers
    assert result.before.statevector_payload_bytes == result.after.statevector_payload_bytes == 64
    assert result.before.unitary_matrix_payload_bytes == result.after.unitary_matrix_payload_bytes == 256


def test_actual_relative_phase_bug_and_common_global_phase(adapter):
    ideal = Circuit("ideal", 1)
    z = Circuit("z", 1, (Operation("z", "Z", (0,)),))
    # On |0> alone Z and identity are indistinguishable, but not as matrices.
    difference = compare_circuit_unitaries(ideal, z, adapter)
    assert not difference.matches
    assert difference.max_aligned_entry_error > 1
    global_phase = Circuit("phase", 1, (Operation("rz", "RZ", (0,), params=(2 * math.pi,)),))
    result = compare_circuit_unitaries(ideal, global_phase, adapter)
    assert result.matches and result.max_aligned_entry_error < result.tolerance


def test_independent_analytic_inverse_phase_gates(adapter):
    from quantum.verification.differential import compare_statevector_result
    for gate, phase in [("SDG", -1j), ("TDG", complex(math.cos(-math.pi/4), math.sin(-math.pi/4)))]:
        circuit = Circuit("phase", 1, (Operation("h", "H", (0,)), Operation("inverse", gate, (0,))))
        expected = [2 ** -0.5, phase * 2 ** -0.5]
        assert compare_statevector_result(adapter.run(circuit, shots=1, seed=0), expected, atol=1e-7).matches


def test_bad_optimizer_rule_is_blocked_by_actual_provider(adapter, monkeypatch):
    from quantum.service import optimization
    monkeypatch.setattr(optimization, "_inverse", lambda a, b: True)
    circuit = Circuit("bad-rule", 1, (Operation("h", "H", (0,)), Operation("z", "Z", (0,))))
    with pytest.raises(ValueError, match="candidate failed full-unitary"):
        optimize_unitary(circuit, adapter)


def test_actual_local_adapters_do_not_claim_hardware_or_quest_acceleration(adapter):
    capabilities = adapter.capabilities()
    assert capabilities["hardware"] is False
    if adapter.name == "quest":
        assert capabilities["gpu"] is False
        assert capabilities["mpi"] is False


def test_before_backend_invocation_reject_nonunitary_and_budget():
    class Never:
        def capabilities(self):
            raise AssertionError("must reject before backend invocation")
        def run(self, *args, **kwargs):
            raise AssertionError("must reject before provider execution")
    for op in [Operation("m", "MEASURE", (0,), classical_bits=(0,)),
               Operation("r", "RESET", (0,)),
               Operation("n", "BIT_FLIP", (0,), params=(0.5,)),
               Operation("d", "DELAY", (0,)),
               Operation("nan", "RX", (0,), params=(float("nan"),))]:
        with pytest.raises(ValueError):
            optimize_unitary(Circuit("refuse", 1, (op,), 1), Never())
    with pytest.raises(ValueError, match="budget"):
        optimize_unitary(Circuit("large", 5), Never())
    with pytest.raises(ValueError, match="budget"):
        estimate_unitary_resources(Circuit("many", 1, tuple(
            Operation(str(i), "X", (0,)) for i in range(129))))


def test_resource_layers_respect_disjoint_qubits_and_barriers():
    circuit = Circuit("layers", 3, (
        Operation("h0", "H", (0,)), Operation("h2", "H", (2,)),
        Operation("cx", "CX", (1,), (0,)), Operation("barrier", "BARRIER", (0, 1, 2)),
        Operation("x2", "X", (2,)),
    ))
    estimate = estimate_unitary_resources(circuit)
    assert estimate.logical_layers_including_barriers == 4
    assert estimate.operation_count == 5 and estimate.unitary_gate_count == 4
    assert estimate.multi_qubit_gate_count == 1
    assert estimate.statevector_payload_bytes == 128
    assert estimate.unitary_matrix_payload_bytes == 1024


def test_wrong_backend_result_does_not_get_verified():
    from quantum.backends.base import SimulationResult
    class BadBackend:
        name = "bad"
        def capabilities(self):
            return {"statevector": True, "supported_gates": ["X"]}
        def run(self, circuit, **kwargs):
            return SimulationResult("fake", self.name, "COMPLETED", statevector=[[1.0, 0.0], [0.0, 0.0]],
                                    probabilities={"1": 1.0})
    with pytest.raises(ValueError, match="inconsistent"):
        compare_circuit_unitaries(Circuit("a", 1), Circuit("b", 1), BadBackend())
