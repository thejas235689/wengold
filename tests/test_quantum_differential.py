"""Analytic differential fixtures for optional real simulator adapters."""
from dataclasses import replace
import math
import os

import pytest

from quantum.backends import BackendUnavailable, SimulationResult, create_backend
from quantum.core.circuit_ir import Circuit, Operation
from quantum.verification.differential import compare_measured_result, compare_statevector_result
from quantum.verification.math_checks import (
    compare_measurements, is_normalized, pure_state_fidelity, unitaries_equivalent,
    unitary_residual,
)


def test_global_phase_and_invalid_number_checks():
    assert unitaries_equivalent([[0, 1], [1, 0]], [[0, 1j], [1j, 0]])
    assert not unitaries_equivalent([[1, 0], [0, 1]], [[1, 0], [0, -1]])
    with pytest.raises(ValueError, match="unitary"):
        unitaries_equivalent([[2, 0], [0, 2]], [[1, 0], [0, 1]])
    with pytest.raises(ValueError, match="finite"):
        pure_state_fidelity([complex(math.nan)], [1])
    with pytest.raises(ValueError, match="finite"):
        unitary_residual([[complex(math.inf)]])
    with pytest.raises(ValueError, match="tolerance"):
        is_normalized([1], atol=math.nan)


def test_measurement_comparison_accepts_sampling_noise_but_not_bias_or_hidden_outcomes():
    reference = {"00": 0.5, "11": 0.5}
    assert compare_measurements({"00": 501, "11": 499}, reference).compatible
    assert not compare_measurements({"00": 960, "11": 40}, reference).compatible
    result = compare_measurements({"00": 500, "11": 499, "10": 1}, reference)
    assert not result.compatible
    assert result.unexpected_outcomes == ("10",)
    with pytest.raises(ValueError, match="sum"):
        compare_measurements({"00": 1}, {"00": 0.5})
    with pytest.raises(ValueError, match="non-negative integer"):
        compare_measurements({"00": True}, reference)
    with pytest.raises(ValueError, match="binary"):
        compare_measurements({"0": 1}, reference)


def test_result_checks_detect_inconsistent_metadata_and_noncanonical_amplitudes():
    state = SimulationResult("id", "test", "COMPLETED", statevector=[[0, 0], [0, 1]],
                             probabilities={"1": 1})
    assert compare_statevector_result(state, [0, 1]).matches  # global phase only
    wrong = replace(state, probabilities={"0": 1})
    assert not compare_statevector_result(wrong, [0, 1]).matches
    assert not compare_statevector_result(state, [1, 0]).matches
    sampled = SimulationResult("id", "test", "COMPLETED", 3, counts={"1": 2},
                               probabilities={"1": 1})
    with pytest.raises(ValueError, match="shot count"):
        compare_measured_result(sampled, {"1": 1})
    with pytest.raises(ValueError, match="disagree"):
        compare_measured_result(replace(sampled, shots=2, probabilities={"0": 1}), {"1": 1})


R = 2 ** -0.5
CASES = (
    pytest.param(
        Circuit("bell", 2, (Operation("h", "H", (0,)), Operation("cx", "CNOT", (1,), (0,)))),
        [R, 0, 0, R], id="bell",
    ),
    pytest.param(
        Circuit("ghz", 3, (Operation("h", "H", (0,)),
                            Operation("cx1", "CNOT", (1,), (0,)),
                            Operation("cx2", "CNOT", (2,), (1,)))),
        [R, 0, 0, 0, 0, 0, 0, R], id="ghz",
    ),
    pytest.param(
        Circuit("asymmetric-relative-phase", 2, (
            Operation("h", "H", (0,)), Operation("s", "S", (0,)),
        )),
        [R, 1j * R, 0, 0], id="relative-phase-and-bit-order",
    ),
    pytest.param(
        Circuit("swapped-basis", 3, (Operation("x", "X", (0,)),
                                      Operation("swap", "SWAP", (0, 2)))),
        [0, 0, 0, 0, 1, 0, 0, 0], id="swap",
    ),
    pytest.param(
        # Coherent teleportation, with the two measurements and classical
        # feed-forward represented as equivalent controlled corrections.
        Circuit("teleport-plus-i", 3, (
            Operation("prepare-h", "H", (0,)), Operation("prepare-s", "S", (0,)),
            Operation("entangle-h", "H", (1,)), Operation("entangle-x", "CNOT", (2,), (1,)),
            Operation("bell-x", "CNOT", (1,), (0,)), Operation("bell-h", "H", (0,)),
            Operation("correct-x", "CNOT", (2,), (1,)), Operation("correct-z", "CZ", (0, 2)),
        )),
        [1 / math.sqrt(8)] * 4 + [1j / math.sqrt(8)] * 4, id="coherent-teleportation",
    ),
    pytest.param(
        # Two-qubit QFT of |01>. The RZ/CNOT decomposition implements the
        # controlled-phase up to one common global phase.
        Circuit("qft-two", 2, (
            Operation("basis", "X", (0,)), Operation("h1", "H", (1,)),
            Operation("a", "RZ", (0,), params=(math.pi / 4,)),
            Operation("b", "RZ", (1,), params=(math.pi / 4,)),
            Operation("c", "CNOT", (1,), (0,)),
            Operation("d", "RZ", (1,), params=(-math.pi / 4,)),
            Operation("e", "CNOT", (1,), (0,)),
            Operation("h0", "H", (0,)), Operation("reverse", "SWAP", (0, 1)),
        )),
        [0.5, 0.5j, -0.5, -0.5j], id="qft",
    ),
    pytest.param(
        Circuit("grover-mark-11", 2, (
            Operation("h0", "H", (0,)), Operation("h1", "H", (1,)),
            Operation("oracle", "CZ", (0, 1)),
            Operation("dh0", "H", (0,)), Operation("dh1", "H", (1,)),
            Operation("x0", "X", (0,)), Operation("x1", "X", (1,)),
            Operation("phase", "CZ", (0, 1)),
            Operation("dx0", "X", (0,)), Operation("dx1", "X", (1,)),
            Operation("uh0", "H", (0,)), Operation("uh1", "H", (1,)),
        )),
        [0, 0, 0, 1], id="grover",
    ),
)
REQUIRED = set(os.environ.get("WENGOLD_REQUIRED_QUANTUM_BACKENDS", "").split(","))


@pytest.fixture(params=("qiskit", "cirq", "quest"))
def quantum_backend(request):
    name = request.param
    try:
        return create_backend(name)
    except (BackendUnavailable, ImportError) as exc:
        if name in REQUIRED:
            pytest.fail(f"required quantum backend {name} cannot execute: {exc}")
        pytest.skip(f"optional quantum backend {name} cannot execute: {exc}")


@pytest.mark.parametrize("circuit, expected", CASES)
def test_real_backend_against_analytic_state_and_measurements(quantum_backend, circuit, expected):
    state = quantum_backend.run(circuit, seed=21)
    comparison = compare_statevector_result(state, expected, atol=1e-7)
    assert comparison.matches, (quantum_backend.name, circuit.circuit_id, comparison)

    # Reverse the classical mapping, forcing the test to notice an adapter
    # that accidentally returns the qubit order or overwrites shot counts.
    n = circuit.num_qubits
    measured = replace(circuit, num_clbits=n, operations=circuit.operations + (
        Operation("m", "MEASURE", tuple(range(n)), classical_bits=tuple(reversed(range(n)))),
    ))
    distribution = {format(index, f"0{n}b")[::-1]: abs(value) ** 2
                    for index, value in enumerate(expected) if value}
    samples = quantum_backend.run(measured, shots=1536, seed=21)
    sample_comparison = compare_measured_result(samples, distribution, alpha=0.001)
    assert sample_comparison.compatible, (quantum_backend.name, circuit.circuit_id,
                                         sample_comparison)
